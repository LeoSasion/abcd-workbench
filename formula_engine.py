import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from sqlite_helpers import stripped_text_sql


class FormulaError(ValueError):
    pass


ROW_FUNCTIONS = {"IF", "ABS", "ROUND", "COALESCE", "CONCAT", "SAFE_DIVIDE"}
AGGREGATE_FUNCTIONS = {"SUM", "AVG", "MIN", "MAX", "COUNT", "COUNT_DISTINCT"}
VALID_FORMULA_FUNCTIONS = ROW_FUNCTIONS | AGGREGATE_FUNCTIONS
MAX_FORMULA_LENGTH = 4000
MAX_FORMULA_TOKENS = 800


@dataclass(frozen=True)
class Token:
    type: str
    value: str
    position: int


FieldResolver = Callable[[str], str]


def sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _number_text_sql(expression: str) -> str:
    return f"REPLACE(NULLIF({stripped_text_sql(expression)}, ''), ',', '')"


def numeric_sql(expression: str) -> str:
    # Missing numbers stay NULL. Invalid non-empty text must still fail the
    # strict cast, and an explicit COALESCE in the formula controls any fill.
    return f"CAST({_number_text_sql(expression)} AS DOUBLE)"


def _literal_equality_sql(field: str, literal: dict[str, Any]) -> str:
    # A VARCHAR compared to an integer is rounded by DuckDB. DOUBLE alone
    # also collapses adjacent integers above 2**53. Match ordinary decimal
    # text by its digits, ignoring only insignificant zeros and an optional +.
    negative = literal["type"] == "unary"
    digits = str((literal["value"] if negative else literal)["value"])
    whole, _, fraction = digits.partition(".")
    whole = whole.lstrip("0")
    fraction = fraction.rstrip("0")
    sign = ("-" if negative else "[+]?") if whole or fraction else "[+-]?"
    pattern = sign + "0*" + whole + ("[.]" + fraction + "0*" if fraction else "([.]0*)?")
    text = _number_text_sql(field)

    # Scientific notation follows the engine's numeric conversion. Invalid
    # nonempty inputs must still reach the strict cast instead of matching false.
    number = ("-" if negative else "") + (whole or "0") + ("." + fraction if fraction else "")
    fallback = f"CAST({text} AS DOUBLE) = {number}"
    scale = 38 - max(len(whole), 1)
    if scale >= len(fraction) and (whole or fraction):
        decimal_type = f"DECIMAL(38,{scale})"
        fallback = (f"COALESCE(TRY_CAST({text} AS {decimal_type}) = CAST({sql_string(number)} AS {decimal_type}), "
                    f"{fallback})")
    return (f"(CASE WHEN regexp_full_match({text}, '[+-]?([0-9]+[.]?[0-9]*|[.][0-9]+)') "
            f"THEN regexp_full_match({text}, {sql_string(pattern)}) ELSE {fallback} END)")


def text_sql(expression: str) -> str:
    return f"COALESCE(CAST({expression} AS TEXT), '')"


def tokenize_formula(text: str) -> list[Token]:
    if len(text) > MAX_FORMULA_LENGTH:
        raise FormulaError(f"公式过长，请控制在 {MAX_FORMULA_LENGTH} 个字符以内")
    tokens: list[Token] = []

    def append_token(token: Token) -> None:
        tokens.append(token)
        if len(tokens) > MAX_FORMULA_TOKENS:
            raise FormulaError(f"公式过于复杂，请控制在 {MAX_FORMULA_TOKENS} 个 token 以内")

    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
            continue
        if char == "[":
            end = text.find("]", index + 1)
            if end < 0:
                raise FormulaError("字段引用缺少右方括号 ]")
            field = text[index + 1 : end].strip()
            if not field:
                raise FormulaError("字段引用不能为空")
            append_token(Token("FIELD", field, index))
            index = end + 1
            continue
        if char in {"'", '"'}:
            quote = char
            start = index
            index += 1
            value = []
            while index < len(text):
                current = text[index]
                if current == "\\" and index + 1 < len(text):
                    value.append(text[index + 1])
                    index += 2
                    continue
                if current == quote:
                    index += 1
                    append_token(Token("STRING", "".join(value), start))
                    break
                value.append(current)
                index += 1
            else:
                raise FormulaError("字符串缺少结束引号")
            continue
        if char.isdigit() or (char == "." and index + 1 < len(text) and text[index + 1].isdigit()):
            start = index
            index += 1
            while index < len(text) and (text[index].isdigit() or text[index] == "."):
                index += 1
            number = text[start:index]
            if number.count(".") > 1:
                raise FormulaError(f"数字格式错误：{number}")
            append_token(Token("NUMBER", number, start))
            continue
        if char.isalpha() or char == "_":
            start = index
            index += 1
            while index < len(text) and (text[index].isalnum() or text[index] == "_"):
                index += 1
            append_token(Token("IDENT", text[start:index].upper(), start))
            continue
        two = text[index : index + 2]
        if two in {">=", "<=", "!=", "<>"}:
            append_token(Token("OP", "!=" if two == "<>" else two, index))
            index += 2
            continue
        if char in "+-*/(),=<>":
            append_token(Token("OP", char, index))
            index += 1
            continue
        raise FormulaError(f"不支持的公式字符：{char}")
    append_token(Token("EOF", "", len(text)))
    return tokens


class FormulaParser:
    def __init__(self, text: str):
        self.tokens = tokenize_formula(text)
        self.index = 0

    def current(self) -> Token:
        return self.tokens[self.index]

    def consume(self) -> Token:
        token = self.current()
        self.index += 1
        return token

    def match(self, value: str) -> bool:
        token = self.current()
        if token.type == "OP" and token.value == value:
            self.consume()
            return True
        return False

    def expect(self, value: str) -> None:
        if not self.match(value):
            raise FormulaError(f"公式缺少 {value}")

    def parse(self) -> dict[str, Any]:
        ast = self.parse_comparison()
        if self.current().type != "EOF":
            raise FormulaError(f"公式中有无法识别的内容：{self.current().value}")
        return ast

    def parse_comparison(self) -> dict[str, Any]:
        left = self.parse_additive()
        while self.current().type == "OP" and self.current().value in {"=", "!=", ">", ">=", "<", "<="}:
            operator = self.consume().value
            right = self.parse_additive()
            left = {"type": "binary", "op": operator, "left": left, "right": right}
        return left

    def parse_additive(self) -> dict[str, Any]:
        left = self.parse_multiplicative()
        while self.current().type == "OP" and self.current().value in {"+", "-"}:
            operator = self.consume().value
            right = self.parse_multiplicative()
            left = {"type": "binary", "op": operator, "left": left, "right": right}
        return left

    def parse_multiplicative(self) -> dict[str, Any]:
        left = self.parse_unary()
        while self.current().type == "OP" and self.current().value in {"*", "/"}:
            operator = self.consume().value
            right = self.parse_unary()
            left = {"type": "binary", "op": operator, "left": left, "right": right}
        return left

    def parse_unary(self) -> dict[str, Any]:
        if self.match("-"):
            return {"type": "unary", "op": "-", "value": self.parse_unary()}
        if self.match("+"):
            return self.parse_unary()
        return self.parse_primary()

    def parse_primary(self) -> dict[str, Any]:
        token = self.current()
        if token.type == "NUMBER":
            self.consume()
            return {"type": "number", "value": token.value}
        if token.type == "STRING":
            self.consume()
            return {"type": "string", "value": token.value}
        if token.type == "FIELD":
            self.consume()
            return {"type": "field", "name": token.value}
        if token.type == "IDENT":
            name = self.consume().value
            if not self.match("("):
                raise FormulaError(f"函数 {name} 缺少左括号")
            args = []
            if not self.match(")"):
                while True:
                    args.append(self.parse_comparison())
                    if self.match(")"):
                        break
                    self.expect(",")
            return {"type": "call", "name": name, "args": args}
        if self.match("("):
            expr = self.parse_comparison()
            self.expect(")")
            return expr
        raise FormulaError(f"公式在位置 {token.position} 附近不完整")


def parse_formula(text: str) -> dict[str, Any]:
    normalized = str(text or "").strip()
    if not normalized:
        raise FormulaError("公式不能为空")
    return FormulaParser(normalized).parse()


def ast_dependencies(ast: dict[str, Any]) -> list[str]:
    fields: list[str] = []

    def visit(node: dict[str, Any]) -> None:
        node_type = node.get("type")
        if node_type == "field":
            name = str(node.get("name") or "")
            if name and name not in fields:
                fields.append(name)
        elif node_type == "binary":
            visit(node["left"])
            visit(node["right"])
        elif node_type == "unary":
            visit(node["value"])
        elif node_type == "call":
            for arg in node.get("args", []):
                visit(arg)

    visit(ast)
    return fields


def validate_formula_functions(ast: dict[str, Any], mode: str) -> None:
    allowed = ROW_FUNCTIONS if mode == "row" else VALID_FORMULA_FUNCTIONS

    def visit(node: dict[str, Any]) -> None:
        node_type = node.get("type")
        if node_type == "call":
            name = str(node.get("name") or "").upper()
            if name not in allowed:
                if name in AGGREGATE_FUNCTIONS and mode == "row":
                    raise FormulaError(f"附加字段不能使用聚合函数：{name}")
                raise FormulaError(f"不支持的函数：{name}")
            for arg in node.get("args", []):
                visit(arg)
        elif node_type == "binary":
            visit(node["left"])
            visit(node["right"])
        elif node_type == "unary":
            visit(node["value"])

    visit(ast)


def ast_has_function(ast: dict[str, Any], names: set[str]) -> bool:
    node_type = ast.get("type")
    if node_type == "call":
        name = str(ast.get("name") or "").upper()
        if name in names:
            return True
        return any(ast_has_function(arg, names) for arg in ast.get("args", []))
    if node_type == "binary":
        return ast_has_function(ast["left"], names) or ast_has_function(ast["right"], names)
    if node_type == "unary":
        return ast_has_function(ast["value"], names)
    return False


def validate_formula_fields(ast: dict[str, Any], available_fields: set[str]) -> None:
    for field in ast_dependencies(ast):
        if field not in available_fields:
            raise FormulaError(f"字段不存在：{field}")


def parse_and_validate_formula(text: str, *, mode: str, available_fields: set[str]) -> dict[str, Any]:
    if mode not in {"row", "aggregate"}:
        raise FormulaError("公式模式只支持 row 或 aggregate")
    ast = parse_formula(text)
    validate_formula_functions(ast, mode)
    if mode == "aggregate" and not ast_has_function(ast, AGGREGATE_FUNCTIONS):
        raise FormulaError("公式计算至少需要包含 SUM、AVG、COUNT 等聚合函数")
    validate_formula_fields(ast, available_fields)
    return ast


def ast_to_sql(ast: dict[str, Any], *, mode: str, resolve_field: FieldResolver) -> str:
    validate_formula_functions(ast, mode)

    def numeric_literal(node: dict[str, Any]) -> bool:
        return node["type"] == "number" or (node["type"] == "unary" and node["value"]["type"] == "number")

    def direct_field(node: dict[str, Any], expression: str) -> bool:
        # Aliases inline a quoted column wrapped in parentheses per dependency.
        # Keep compound expressions out of CASE to avoid repeating a dependency tree.
        return node["type"] == "field" and re.fullmatch(r'\(*"(?:[^"]|"")*"\)*', expression) is not None

    def value_kind(node: dict[str, Any]) -> str:
        node_type = node.get("type")
        if node_type == "number":
            return "number"
        if node_type == "string":
            return "string"
        if node_type == "unary":
            return "number"
        if node_type == "binary":
            return "number" if str(node.get("op") or "") in {"+", "-", "*", "/"} else "boolean"
        if node_type != "call":
            return "unknown"
        name = str(node.get("name") or "").upper()
        arguments = [item for item in node.get("args", []) if isinstance(item, dict)]
        if name in {"ABS", "ROUND", "SAFE_DIVIDE", *AGGREGATE_FUNCTIONS}:
            return "number"
        if name == "CONCAT":
            return "string"
        if name == "IF" and len(arguments) == 3:
            branch_kinds = {value_kind(arguments[1]), value_kind(arguments[2])}
            if "string" in branch_kinds:
                return "string"
            if "number" in branch_kinds:
                return "number"
        if name == "COALESCE":
            argument_kinds = {value_kind(item) for item in arguments}
            if "string" in argument_kinds:
                return "string"
            if "number" in argument_kinds:
                return "number"
        return "unknown"

    def compile_node(node: dict[str, Any]) -> str:
        node_type = node.get("type")
        if node_type == "number":
            return str(node.get("value") or "0")
        if node_type == "string":
            return sql_string(str(node.get("value") or ""))
        if node_type == "field":
            return resolve_field(str(node.get("name") or ""))
        if node_type == "unary":
            return f"(-{numeric_sql(compile_node(node['value']))})"
        if node_type == "binary":
            op = str(node.get("op") or "")
            left = compile_node(node["left"])
            right = compile_node(node["right"])
            if op in {"+", "-", "*"}:
                return f"({numeric_sql(left)} {op} {numeric_sql(right)})"
            if op == "/":
                return f"(CASE WHEN {numeric_sql(right)} = 0 THEN NULL ELSE {numeric_sql(left)} / {numeric_sql(right)} END)"
            if op in {"=", "!="}:
                comparator = "<>" if op == "!=" else "="
                comparison = f"({left} {comparator} {right})"
                if direct_field(node["left"], left) and numeric_literal(node["right"]):
                    field, literal = left, node["right"]
                elif direct_field(node["right"], right) and numeric_literal(node["left"]):
                    field, literal = right, node["left"]
                else:
                    return comparison
                equality = _literal_equality_sql(field, literal)
                if op == "!=":
                    equality = f"NOT ({equality})"
                return f"(CASE WHEN TYPEOF({field}) = 'VARCHAR' THEN {equality} ELSE {comparison} END)"
            if op in {">", ">=", "<", "<="}:
                return f"({numeric_sql(left)} {op} {numeric_sql(right)})"
            raise FormulaError(f"不支持的运算符：{op}")
        if node_type == "call":
            name = str(node.get("name") or "").upper()
            argument_nodes = list(node.get("args", []))
            args = [compile_node(arg) for arg in argument_nodes]
            if name == "IF":
                if len(args) != 3:
                    raise FormulaError("IF 需要 3 个参数：条件、成立值、不成立值")
                branch_kind = value_kind(node)
                if branch_kind == "number":
                    args[1], args[2] = numeric_sql(args[1]), numeric_sql(args[2])
                elif branch_kind == "string":
                    args[1], args[2] = text_sql(args[1]), text_sql(args[2])
                return f"(CASE WHEN {args[0]} THEN {args[1]} ELSE {args[2]} END)"
            if name == "ABS":
                _require_arg_count(name, args, 1)
                return f"ABS({numeric_sql(args[0])})"
            if name == "ROUND":
                if len(args) not in {1, 2}:
                    raise FormulaError("ROUND 需要 1 或 2 个参数")
                digits = args[1] if len(args) == 2 else "0"
                return f"ROUND({numeric_sql(args[0])}, CAST({digits} AS INTEGER))"
            if name == "COALESCE":
                if not args:
                    raise FormulaError("COALESCE 至少需要 1 个参数")
                # DuckDB resolves COALESCE arguments to one concrete type and
                # correctly rejects VARCHAR + numeric literals.  Existing
                # imported business fields are deliberately stored as text,
                # so make the formula's declared fallback type explicit.
                if any(numeric_literal(arg) for arg in argument_nodes):
                    args = [numeric_sql(arg) for arg in args]
                elif any(arg.get("type") == "string" for arg in argument_nodes):
                    args = [f"CAST({arg} AS TEXT)" for arg in args]
                return f"COALESCE({', '.join(args)})"
            if name == "CONCAT":
                if not args:
                    raise FormulaError("CONCAT 至少需要 1 个参数")
                return "(" + " || ".join(text_sql(arg) for arg in args) + ")"
            if name == "SAFE_DIVIDE":
                _require_arg_count(name, args, 2)
                denominator = numeric_sql(args[1])
                return f"(CASE WHEN {denominator} IS NULL OR {denominator} = 0 THEN NULL ELSE {numeric_sql(args[0])} / {denominator} END)"
            if name in AGGREGATE_FUNCTIONS:
                if mode != "aggregate":
                    raise FormulaError(f"附加字段不能使用聚合函数：{name}")
                if name == "COUNT":
                    if not args:
                        return "COUNT(*)"
                    _require_arg_count(name, args, 1)
                    return f"COUNT({args[0]})"
                _require_arg_count(name, args, 1)
                if name == "COUNT_DISTINCT":
                    return f"COUNT(DISTINCT {args[0]})"
                return f"{name}({numeric_sql(args[0])})"
            raise FormulaError(f"不支持的函数：{name}")
        raise FormulaError("公式节点格式错误")

    return compile_node(ast)


def _require_arg_count(name: str, args: list[str], count: int) -> None:
    if len(args) != count:
        raise FormulaError(f"{name} 需要 {count} 个参数")


def dump_ast(ast: dict[str, Any]) -> str:
    return json.dumps(ast, ensure_ascii=False, separators=(",", ":"))


def load_ast(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(str(value or ""))
    except json.JSONDecodeError as error:
        raise FormulaError("公式 AST 格式错误") from error
    if not isinstance(parsed, dict):
        raise FormulaError("公式 AST 格式错误")
    return parsed


def formula_preview_text(text: str, max_length: int = 120) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip())[:max_length]
