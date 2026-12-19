"""Portable, declarative field-equivalence rules. Workspace bindings are stored separately."""
import json
import re
from functools import cache
from pathlib import Path

PACK = "field-equivalence-template"
RESOURCES = Path(__file__).resolve().parent / ".agents/skills/web-agent/templates/domain-pack"
LABEL = re.compile(r"[\w\u3400-\u9fff（）() ·/＋+.-]{1,80}\Z")


def validate_rules(value):
    if not isinstance(value, list) or len(value) > 256:
        raise ValueError("模板最多包含 256 条字段等价规则")
    result = []
    for rule in value:
        keys = {"platform", "meaning", "grain", "kind", "roles", "aliases"}
        if not isinstance(rule, dict) or set(rule) != keys:
            raise ValueError("模板条目只能包含平台、语义、粒度、类型、报表角色和字段别名")
        if not all(isinstance(rule[k], list) and len(rule[k]) == 2 for k in ("roles", "aliases")):
            raise ValueError("每条规则需要两侧的报表角色和字段别名")
        labels = [rule[k] for k in ("platform", "meaning", "grain", "kind")] + rule["roles"] + rule["aliases"]
        if not all(isinstance(s, str) and s == s.strip() and LABEL.fullmatch(s) for s in labels):
            raise ValueError("请填写简短的平台、报表角色、业务粒度和逻辑字段名")
        if rule["kind"] not in ("标识", "文本", "数值", "时间"):
            raise ValueError("模板字段类型无效")
        if rule not in result:
            result.append(rule)
    return result


@cache
def skeleton():
    expected = {"manifest.json", "vocabulary.json", "guidance.md", "entities.json", "metrics.json", "relationship_recipes.json", "analysis_recipes.json"}
    if {p.name for p in RESOURCES.iterdir()} != expected:
        raise ValueError("字段等价行业模板缺少七文件基线")
    return {p.name: json.loads(p.read_text(encoding="utf-8")) if p.suffix == ".json" else p.read_text(encoding="utf-8")
            for p in RESOURCES.iterdir() if p.is_file()}


def bundle(rules, revision):
    base = skeleton()
    return {**base, "manifest.json": {**base["manifest.json"], "packKey": PACK, "name": "字段等价行业模板",
                                      "description": "人工确认的平台报表角色、粒度与字段别名。", "version": f"1.0.{revision}"},
            "guidance.md": "按平台、报表角色和业务粒度绑定本地字段。以当前沙盒的人工纠错为准。",
            "vocabulary.json": {**base["vocabulary.json"], "fieldEquivalences": validate_rules(rules)}}


def import_rules(files):
    if not isinstance(files, dict) or set(files) != set(skeleton()) or not isinstance(files.get("manifest.json"), dict):
        raise ValueError("请导入含完整七文件的字段等价行业模板")
    version = files["manifest.json"].get("version")
    if not isinstance(version, str) or not re.fullmatch(r"1\.0\.(0|[1-9][0-9]{0,8})", version):
        raise ValueError("字段等价行业模板版本无效")
    vocabulary = files.get("vocabulary.json")
    rules = validate_rules(vocabulary.get("fieldEquivalences") if isinstance(vocabulary, dict) else None)
    if files != bundle(rules, int(version.split(".")[-1])):
        raise ValueError("模板内容与字段等价包的声明式七文件格式不符")
    return rules
