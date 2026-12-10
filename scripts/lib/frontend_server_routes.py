"""Read the route conditions owned by DashboardHandler's API dispatchers."""

import ast
import json
import sys


DISPATCHERS = {"GET": "_dispatch_workspace_GET", "POST": "_dispatch_POST"}


def handler_nodes(node):
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        yield child
        yield from handler_nodes(child)


def is_route(node):
    return isinstance(node, ast.Name) and node.id == "route"


def string_literal(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return ""


def defined_api_path(node):
    value = string_literal(node)
    return value if value.startswith("/api/") and value != "/api/" else ""


def route_method_argument(node, method):
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and is_route(node.func.value)
        and node.func.attr == method
        and len(node.args) == 1
        and not node.keywords
    ):
        return node.args[0]
    return None


def read_condition(test, exact, dynamic, suffix=""):
    if isinstance(test, ast.BoolOp):
        if isinstance(test.op, ast.And):
            suffix = next((
                value for part in test.values
                if (value := string_literal(route_method_argument(part, "endswith")))
            ), suffix)
        for part in test.values:
            read_condition(part, exact, dynamic, suffix)
    elif isinstance(test, ast.Compare) and len(test.ops) == 1:
        left, right = test.left, test.comparators[0]
        if isinstance(test.ops[0], ast.Eq):
            literal = right if is_route(left) else left if is_route(right) else None
            if value := defined_api_path(literal):
                exact[value] = None
        elif isinstance(test.ops[0], ast.In) and is_route(left) and isinstance(right, (ast.List, ast.Tuple, ast.Set)):
            for element in right.elts:
                if value := defined_api_path(element):
                    exact[value] = None
    elif prefix := defined_api_path(route_method_argument(test, "startswith")):
        dynamic[prefix, suffix] = None


def segment_count(test, parts):
    match test:
        case ast.Compare(
            left=ast.Call(func=ast.Name(id="len"), args=[ast.Name(id=name)], keywords=[]),
            ops=[ast.Eq()], comparators=[ast.Constant(value=count)],
        ) if name == parts:
            return count
    return None


def read_split_routes(body, prefix):
    # The current closed families split the remainder before selecting named actions.
    match body:
        case [
            ast.Assign(targets=[ast.Name(id=relative)], value=remainder),
            ast.Assign(targets=[ast.Name(id=parts)], value=ast.ListComp(generators=[ast.comprehension(
                iter=ast.Call(func=ast.Attribute(value=ast.Name(id=source), attr="split"),
                              args=[ast.Constant(value="/")], keywords=[]),
            )])),
            *branches,
            ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id="self"), attr="send_json"),
                                   keywords=[ast.keyword(arg="status", value=ast.Constant(value=404))])),
            ast.Return(),
        ] if source == relative and string_literal(route_method_argument(remainder, "removeprefix")) == prefix:
            routes = []
            for branch in branches:
                if not isinstance(branch, ast.If):
                    continue
                if segment_count(branch.test, parts) == 1:
                    routes.append(("", 1))
                match branch.test:
                    case ast.BoolOp(op=ast.And(), values=[count, ast.Compare(
                        left=ast.Subscript(value=ast.Name(id=name), slice=ast.Constant(value=1)),
                        ops=[ast.Eq()], comparators=[literal],
                    )]) if name == parts and segment_count(count, parts) == 2:
                        if action := string_literal(literal):
                            routes.append(("/" + action, 2))
            return routes
    return None


def read_server_routes(source):
    handler = next(
        node for node in ast.parse(source).body
        if isinstance(node, ast.ClassDef) and node.name == "DashboardHandler"
    )
    methods = {node.name: node for node in handler.body if isinstance(node, ast.FunctionDef)}
    routes = {}
    for method, dispatcher in DISPATCHERS.items():
        entry = methods.get(f"do_{method}")
        entry_nodes = list(handler_nodes(entry)) if entry else []
        delegated = dispatcher in methods and any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "self"
            and node.func.attr == dispatcher
            for node in entry_nodes
        )
        # GET handles some routes directly. POST's entry checks only prepare and guard dispatch.
        owners = entry_nodes if method == "GET" else []
        if delegated:
            owners = [*owners, *handler_nodes(methods[dispatcher])]
        exact, dynamic = {}, {}
        closed_prefixes = set()
        for node in owners:
            if not isinstance(node, ast.If):
                continue
            prefix = defined_api_path(route_method_argument(node.test, "startswith"))
            if prefix:
                if prefix in closed_prefixes:
                    continue
                if (split_routes := read_split_routes(node.body, prefix)) is not None:
                    closed_prefixes.add(prefix)
                    for suffix, count in split_routes:
                        dynamic[prefix, suffix] = count
                    continue
            read_condition(node.test, exact, dynamic)
        routes[method] = {
            "exact": list(exact),
            "dynamic": [
                {"prefix": prefix, "suffix": suffix, **({"pathSegments": count} if count else {})}
                for (prefix, suffix), count in dynamic.items()
            ],
        }
    return routes


if __name__ == "__main__":
    json.dump([read_server_routes(source) for source in json.load(sys.stdin)], sys.stdout)
