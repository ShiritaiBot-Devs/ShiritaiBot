"""Pure expression interpreter. A disposable stdlib-only worker provides a hard deadline
even inside a native operation such as a regular expression search."""

import ast
import asyncio
import builtins
import json
import operator
import re
import sys
from pathlib import Path
from typing import Any

WORKER = str(Path(__file__).resolve())
LIMIT = 262144
FUNCTIONS = {
    name: getattr(builtins, name)
    for name in "len int float str bool list dict set tuple min max sum abs round any all sorted enumerate zip range".split()
}
METHODS = {
    str: {
        "lower",
        "upper",
        "strip",
        "lstrip",
        "rstrip",
        "join",
        "replace",
        "startswith",
        "endswith",
        "split",
        "splitlines",
        "count",
        "find",
    },
    re.Match: {"group", "start", "end"},
    dict: {"get", "keys", "values", "items", "setdefault"},
    list: {"count", "index", "append"},
    set: {"issubset", "issuperset"},
}
MODULE_METHODS = {"re": {"search", "findall", "sub", "split"}, "json": {"loads", "dumps"}}
FORMAT_SPECS = {"", ".0f", ".1f", ".2f", "d", "s"}
OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.Gt: operator.gt,
    ast.LtE: operator.le,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
}
NODES = (
    ast.Module,
    ast.FunctionDef,
    ast.arguments,
    ast.arg,
    ast.Return,
    ast.If,
    ast.For,
    ast.While,
    ast.Break,
    ast.Continue,
    ast.Expr,
    ast.AugAssign,
    ast.Assign,
    ast.Name,
    ast.Load,
    ast.Store,
    ast.Constant,
    ast.List,
    ast.Tuple,
    ast.Dict,
    ast.Set,
    ast.Subscript,
    ast.Slice,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Not,
    ast.USub,
    ast.UAdd,
    ast.And,
    ast.Or,
    ast.Compare,
    ast.IfExp,
    ast.Call,
    ast.Attribute,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.comprehension,
    ast.JoinedStr,
    ast.FormattedValue,
    *OPS,
)


class ScriptError(ValueError):
    def __init__(self, diagnostics):
        self.diagnostics = diagnostics
        super().__init__("\n".join(diagnostics))


def parse(source):
    if not source.strip():
        return None
    if len(source) > 4000:
        raise ScriptError(["line 1, column 1: script exceeds 4000 characters"])
    first_line = next(
        (
            line.lstrip()
            for line in source.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ),
        "",
    )
    shorthand = not first_line.startswith(("def ", "@"))
    prefix = "    return ("
    original = source
    if shorthand:
        source = "def check(data, state):\n" + prefix + source + "\n), state, data"

    def location(line, col):
        if shorthand:
            col -= len(prefix) if line == 2 else 0
            line = min(max(1, line - 1), original.count("\n") + 1)
        return f"line {line}, column {max(1, col)}"

    errors = []
    lines = source.split("\n")
    while True:
        try:
            tree = ast.parse("\n".join(lines))
            break
        except SyntaxError as exc:
            line = exc.lineno or 1
            errors.append(f"{location(line, exc.offset or 1)}: {exc.msg}")
            # Recover independent malformed statements for diagnostics only. A
            # recovered tree is never returned to the interpreter.
            if shorthand or not 1 <= line <= len(lines):
                raise ScriptError(errors) from exc
            bad = lines[line - 1]
            if bad.strip() == "0" or not bad.strip():
                raise ScriptError(errors) from exc
            lines[line - 1] = bad[: len(bad) - len(bad.lstrip())] + "0"
        except (ValueError, RecursionError) as exc:
            raise ScriptError([*errors, f"line 1, column 1: {exc}"]) from exc
    if not tree.body:
        raise ScriptError(["line 1, column 1: expected def check(data, state)"])
    fn = tree.body[0]
    if (
        len(tree.body) != 1
        or not isinstance(fn, ast.FunctionDef)
        or fn.name != "check"
        or [p.arg for p in fn.args.args] != ["data", "state"]
        or fn.args.defaults
        or fn.args.vararg
        or fn.args.kwarg
        or fn.args.kwonlyargs
        or fn.args.posonlyargs
        or fn.decorator_list
        or fn.returns
        or any(p.annotation for p in fn.args.args)
    ):
        errors.append("line 1, column 1: expected def check(data, state)")
    if isinstance(fn, ast.FunctionDef) and ast.get_docstring(fn, clean=False) is not None:
        fn.body.pop(0)
    methods = set().union(*METHODS.values())

    def visit(node, parent=None, pos="line 1, column 1", loop=False):
        if hasattr(node, "lineno"):
            # AST columns count UTF-8 bytes, while SyntaxError reports characters.
            col = len(lines[node.lineno - 1].encode()[: node.col_offset].decode()) + 1
            pos = location(node.lineno, col)
            node.watch_location = pos
        message = None
        if not isinstance(node, NODES) or isinstance(node, ast.FunctionDef) and node is not fn:
            message = f"unsupported syntax: {type(node).__name__}"
        elif isinstance(node, (ast.Break, ast.Continue)) and not loop:
            message = f"{type(node).__name__.lower()} outside loop"
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id not in FUNCTIONS:
                message = f"unsupported function: {f.id}"
            elif not isinstance(f, (ast.Name, ast.Attribute)):
                message = "call requires a whitelisted function or method"
        elif isinstance(node, ast.Attribute):
            allowed = methods
            if isinstance(node.value, ast.Name):
                allowed = MODULE_METHODS.get(node.value.id, methods)
            elif isinstance(node.value, ast.Constant):
                allowed = METHODS.get(type(node.value.value), set())
            if node.attr.startswith("_"):
                message = "private attributes are forbidden"
            elif (
                not isinstance(parent, ast.Call)
                or parent.func is not node
                or node.attr not in allowed
            ):
                message = f"unsupported attribute: {node.attr}"
        elif isinstance(node, ast.FormattedValue) and node.format_spec:
            parts = (
                node.format_spec.values
                if isinstance(node.format_spec, ast.JoinedStr)
                else [node.format_spec]
            )
            if parts and not (
                len(parts) == 1
                and isinstance(parts[0], ast.Constant)
                and parts[0].value in FORMAT_SPECS
            ):
                message = "unsupported f-string format specifier"
        elif isinstance(node, ast.Constant) and type(node.value) not in (
            str,
            int,
            float,
            bool,
            type(None),
        ):
            message = "unsupported constant"
        elif isinstance(node, ast.Dict) and None in node.keys:
            message = "dictionary unpacking is unsupported"
        elif isinstance(node, ast.comprehension) and node.is_async:
            message = "async comprehensions are unsupported"
        elif (
            isinstance(node, ast.Subscript)
            and isinstance(node.ctx, ast.Store)
            and isinstance(node.slice, ast.Slice)
        ):
            message = "slice assignment is not supported"
        if message:
            errors.append(f"{pos}: {message}")
        for child in ast.iter_child_nodes(node):
            in_body = isinstance(node, (ast.For, ast.While)) and child in node.body
            visit(child, node, pos, loop or in_body)

    try:
        visit(tree)
    except RecursionError:
        errors.append("line 1, column 1: script nesting too deep")
    if errors:
        raise ScriptError(errors)
    assert isinstance(fn, ast.FunctionDef)
    return fn


def weight(value, remaining=LIMIT, ancestors=None):
    """Count expanded values, including aliases, before permitting another allocation."""
    if isinstance(value, (dict, list, tuple, set)):
        ancestors = ancestors if ancestors is not None else set()
        if id(value) in ancestors:
            raise ValueError("cyclic value")
        ancestors.add(id(value))
        size = 1
        for item in value.items() if isinstance(value, dict) else value:
            size += weight(item, remaining - size, ancestors)
            if size > remaining:
                raise ValueError("value too large")
        ancestors.remove(id(value))
        return size
    if isinstance(value, int) and value.bit_length() > 2048:
        raise ValueError("integer too large")
    size = len(value) if isinstance(value, (str, range)) else 1
    if size > remaining:
        raise ValueError("value too large")
    return max(1, size)


def regex_call(method, args):
    pattern = re.compile(args[0])
    text = args[-1][:16384]
    if method == "search":
        return pattern.search(text)
    result = []
    size = 0
    offset = 0

    def append(value):
        nonlocal size
        size += weight(value, LIMIT - size)
        result.append(value)

    for match in pattern.finditer(text):
        if method == "findall":
            groups = match.groups("")
            append(match.group() if not groups else groups[0] if len(groups) == 1 else groups)
        else:
            append(text[offset : match.start()])
            offset = match.end()
            if method == "split":
                for capture in match.groups():
                    append(capture)
            else:
                if len(args[1]) > 256:
                    raise ValueError("regex replacement too long")
                append(match.expand(args[1]))
    if method != "findall":
        append(text[offset:])
    return "".join(result) if method == "sub" else result


class Interpreter:
    def __init__(self, steps):
        self.steps = steps

    def step(self):
        self.steps -= 1
        if self.steps < 0:
            raise ValueError("script step limit")

    def target_slot(self, target, env) -> tuple[dict | list, Any]:
        if isinstance(target, ast.Name):
            return env, target.id
        if not isinstance(target, ast.Subscript):
            raise ValueError("expected a variable or subscript")
        obj = self.expr(target.value, env)
        key = self.expr(target.slice, env)
        if not isinstance(obj, (list, dict)) or isinstance(key, slice):
            raise ValueError("expected a list index or dict key")
        return obj, key

    def bind(self, target, value, env):
        if isinstance(target, ast.Name):
            env[target.id] = value
        elif isinstance(target, (ast.List, ast.Tuple)):
            for name, item in zip(target.elts, value, strict=True):
                self.bind(name, item, env)
        elif isinstance(target, ast.Subscript):
            obj, key = self.target_slot(target, env)
            obj[key] = value
            weight(obj)
        else:
            raise ValueError("assignment requires local variable names")

    def block(self, nodes, env):
        for n in nodes:
            self.step()
            if isinstance(n, ast.Return):
                return (self.expr(n.value, env),)
            if isinstance(n, (ast.Break, ast.Continue)):
                return n
            if isinstance(n, ast.Assign):
                value = self.expr(n.value, env)
                for target in n.targets:
                    self.bind(target, value, env)
            elif isinstance(n, ast.Expr):
                self.expr(n.value, env)
            elif isinstance(n, ast.AugAssign):
                obj, key = self.target_slot(n.target, env)
                left = obj[key]
                right = self.expr(n.value, env)
                if isinstance(left, list) and isinstance(n.op, ast.Add):
                    value = left + list(right)
                else:
                    value = self.binary(n.op, left, right)
                weight(value)
                if isinstance(left, list) and isinstance(value, list):
                    left[:] = value
                    weight(left)
                else:
                    obj[key] = value
            elif isinstance(n, ast.If):
                if result := self.block(n.body if self.expr(n.test, env) else n.orelse, env):
                    return result
            elif isinstance(n, (ast.For, ast.While)):
                values = (
                    self.expr(n.iter, env)
                    if isinstance(n, ast.For)
                    else iter(lambda: bool(self.expr(n.test, env)), False)
                )
                for value in values:
                    self.step()
                    if isinstance(n, ast.For):
                        self.bind(n.target, value, env)
                    result = self.block(n.body, env)
                    if isinstance(result, ast.Break):
                        break
                    if result and not isinstance(result, ast.Continue):
                        return result
                else:
                    if result := self.block(n.orelse, env):
                        return result
            else:
                raise ValueError("unsupported statement")

    def expr(self, node, env):
        try:
            self.step()
            value = self.value(node, env)
            if not isinstance(node, ast.Name):
                weight(value)
            return value
        except ScriptError:
            raise
        except Exception as exc:
            pos = getattr(node, "watch_location", "line 1, column 1")
            raise ScriptError([f"{pos}: {exc}"]) from exc

    @staticmethod
    def binary(op, a, b):
        if isinstance(op, ast.Pow) and (type(b) is not int or abs(b) > 128):
            raise ValueError("exponent out of bounds")
        if isinstance(op, ast.Mult):
            for seq, count in ((a, b), (b, a)):
                if isinstance(seq, (str, tuple, list)) and weight(seq) * max(count, 0) > LIMIT:
                    raise ValueError("repetition too large")
        if isinstance(op, ast.Mod) and isinstance(a, str):
            raise ValueError("format strings are unsupported")
        return OPS[type(op)](a, b)

    def value(self, n, env):
        def ev(node):
            return self.expr(node, env)

        if isinstance(n, ast.Name):
            return env[n.id]
        if isinstance(n, ast.Constant) and type(n.value) in (str, int, float, bool, type(None)):
            return n.value
        if isinstance(n, (ast.List, ast.Tuple, ast.Set)):
            return {ast.List: list, ast.Set: set, ast.Tuple: tuple}[type(n)](ev(x) for x in n.elts)
        if isinstance(n, ast.Dict):
            return {ev(k): ev(v) for k, v in zip(n.keys, n.values)}
        if isinstance(n, ast.Subscript):
            return ev(n.value)[ev(n.slice)]
        if isinstance(n, ast.Slice):
            return slice(*(ev(x) if x else None for x in (n.lower, n.upper, n.step)))
        if isinstance(n, ast.UnaryOp):
            return {ast.Not: operator.not_, ast.USub: operator.neg, ast.UAdd: operator.pos}[
                type(n.op)
            ](ev(n.operand))
        if isinstance(n, ast.BinOp):
            return self.binary(n.op, ev(n.left), ev(n.right))
        if isinstance(n, ast.Compare):
            a = ev(n.left)
            for op, x in zip(n.ops, n.comparators):
                b = ev(x)
                if not OPS[type(op)](a, b):
                    return False
                a = b
            return True
        if isinstance(n, ast.BoolOp):
            for x in n.values:
                value = ev(x)
                if bool(value) == isinstance(n.op, ast.Or):
                    break
            return value
        if isinstance(n, ast.IfExp):
            return ev(n.body if ev(n.test) else n.orelse)
        if isinstance(n, ast.JoinedStr):
            return "".join(ev(x) for x in n.values)
        if isinstance(n, ast.FormattedValue):
            value = ev(n.value)
            weight(value)
            convert = {115: str, 114: repr, 97: ascii}.get(n.conversion)
            if convert:
                value = convert(value)
            return format(value, ev(n.format_spec) if n.format_spec else "")
        if isinstance(n, (ast.ListComp, ast.DictComp, ast.SetComp)):
            values = []
            size = 0

            def collect(i, scope):
                nonlocal size
                if i == len(n.generators):
                    item = (
                        (self.expr(n.key, scope), self.expr(n.value, scope))
                        if isinstance(n, ast.DictComp)
                        else self.expr(n.elt, scope)
                    )
                    size += weight(item, LIMIT - size)
                    values.append(item)
                    return
                gen = n.generators[i]
                for item in self.expr(gen.iter, scope):
                    self.step()
                    self.bind(gen.target, item, scope)
                    if all(self.expr(x, scope) for x in gen.ifs):
                        collect(i + 1, scope.copy())

            collect(0, env.copy())
            return {ast.DictComp: dict, ast.SetComp: set, ast.ListComp: list}[type(n)](values)
        if isinstance(n, ast.Call):
            args = [ev(x) for x in n.args]
            f = n.func
            if isinstance(f, ast.Name) and f.id in FUNCTIONS:
                if f.id == "str" and args:
                    weight(args[0])
                if f.id in {"list", "tuple", "set", "dict"} and args and isinstance(args[0], int):
                    raise ValueError("expected collection")
                if f.id == "int" and args and isinstance(args[0], str) and len(args[0]) > 1024:
                    raise ValueError("integer too large")
                result = FUNCTIONS[f.id](*args)
                return list(result) if f.id in {"enumerate", "zip"} else result
            if isinstance(f, ast.Attribute):
                if isinstance(f.value, ast.Name) and f.value.id == "re":
                    count = 3 if f.attr == "sub" else 2
                    if len(args) != count or not all(isinstance(x, str) for x in args):
                        raise ValueError("expected regex string arguments")
                    if len(args[0]) > 256:
                        raise ValueError("unsupported regex")
                    return regex_call(f.attr, args)
                if (
                    isinstance(f.value, ast.Name)
                    and f.value.id == "json"
                    and f.attr in MODULE_METHODS["json"]
                ):
                    if f.attr == "dumps" and args:
                        weight(args[0])
                    return getattr(json, f.attr)(*args)
                obj = ev(f.value)
                if f.attr in METHODS.get(type(obj), set()):
                    if f.attr == "join" and len(args) == 1:
                        weight(args[0])
                        if max(0, len(args[0]) - 1) * len(obj) > LIMIT:
                            raise ValueError("joined string too large")
                    if f.attr == "replace" and len(args) in (2, 3):
                        old, new = args[:2]
                        count = obj.count(old)
                        if len(args) == 3 and args[2] >= 0:
                            count = min(count, args[2])
                        if len(obj) + count * (len(new) - len(old)) > LIMIT:
                            raise ValueError("replacement too large")
                    result = getattr(obj, f.attr)(*args)
                    if f.attr in {"append", "setdefault"}:
                        weight(obj)
                    return list(result) if f.attr in {"keys", "items", "values"} else result
        raise ValueError(f"unsupported expression: {type(n).__name__}")


async def evaluate(script, data, state, default, config):
    if not script.strip():
        if (
            len(json.dumps(state, ensure_ascii=False, allow_nan=False).encode())
            > config.max_state_bytes
        ):
            raise ValueError("state exceeds byte limit")
        return default, state, data if default else None
    payload = json.dumps(
        [script, data, state, default, config.script_max_steps, config.max_state_bytes],
        allow_nan=False,
    ).encode()
    if len(payload) > 4 * 1024 * 1024:
        raise ValueError("observation too large")
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-IS",
        WORKER,
        env={},
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(config.script_timeout_ms / 1000):
            output, _ = await proc.communicate(payload)
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
    result = json.loads(output)
    if "error" in result:
        raise ValueError(result["error"])
    return result["result"]


if __name__ == "__main__":
    try:
        script, data, state, default, steps, limit = json.load(sys.stdin.buffer)
        fn = parse(script)
        result = (default, state, data if default else None)
        if fn:
            returned = Interpreter(steps).block(fn.body, {"data": data, "state": state})
            if not isinstance(returned, tuple):
                raise ValueError("check must return a result")
            result = returned[0]
        hit, state, evidence = result
        if (
            not isinstance(result, (list, tuple))
            or type(hit) is not bool
            or type(state) is not dict
        ):
            raise ValueError("check must return (bool, dict, evidence)")
        if len(json.dumps(state, ensure_ascii=False, allow_nan=False).encode()) > limit:
            raise ValueError("state exceeds byte limit")
        print(json.dumps({"result": result}, allow_nan=False))
    except Exception as exc:
        print(json.dumps({"error": str(exc)[:500] or type(exc).__name__}))
