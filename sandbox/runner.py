"""One calculation job. Started by server.py in a fresh, resource-limited process for every request.

Reads {"code": str, "tables": {name: {"columns": [{key, type}], "rows": [{...}]}}} as JSON on stdin and
writes {"ok": true, "result": ..., "stdout": "..."} or {"ok": false, "error": "..."} as JSON on stdout.

The container is the real wall (no network, read-only filesystem, no database, non-root, no
capabilities). The checks in this file are a second layer so that ordinary mistakes and simple
escape attempts fail with a clear message instead of reaching the container's limits:
  * only a short list of modules can be imported (pandas, numpy, math, statistics, ...);
  * no open(), eval(), exec(), compile(), input(), globals(), getattr() and friends;
  * no names or attributes starting with "_" and no text containing "__" (the usual way out of a
    Python sandbox);
  * no str.format / format() (they can read attributes from inside a string);
  * no pandas/numpy file or network readers and writers (read_csv, to_csv, np.load, ...);
  * every attribute read is checked while running, and reaching a module outside a short list
    (for example the "sys" another module imported) is refused;
  * sockets are switched off inside the process.
"""

from __future__ import annotations

import ast
import builtins
import io
import json
import math
import sys
import traceback
from types import ModuleType

MAX_STDOUT_CHARS = 4000
MAX_RESULT_ROWS = 500
MAX_RESULT_CHARS = 200_000

ALLOWED_MODULES = {
    "pandas", "numpy", "math", "statistics", "datetime", "decimal", "fractions", "json", "re",
    "collections", "itertools", "functools", "calendar",
}

# Attribute or name that is refused anywhere in the submitted code. Most are file, network or
# process access through pandas/numpy; the rest are introspection helpers used to escape sandboxes.
BLOCKED_NAMES = {
    # pandas / numpy I/O
    "read_csv", "read_table", "read_fwf", "read_excel", "read_json", "read_html", "read_xml", "read_parquet",
    "read_orc", "read_feather", "read_pickle", "read_sql", "read_sql_query", "read_sql_table", "read_hdf",
    "read_stata", "read_sas", "read_spss", "read_clipboard", "read_gbq",
    "to_csv", "to_excel", "to_json", "to_parquet", "to_orc", "to_feather", "to_pickle", "to_sql", "to_hdf",
    "to_stata", "to_clipboard", "to_html", "to_xml", "to_latex", "to_markdown", "to_gbq",
    "load", "loads", "loadtxt", "genfromtxt", "fromfile", "fromregex", "save", "savez", "savez_compressed",
    "savetxt", "tofile", "memmap", "DataSource", "ctypeslib", "ctypes", "lib", "testing", "f2py",
    "show_config", "show_runtime", "info", "lookfor", "source", "io", "api", "style", "core", "compat",
    "util", "utils", "plotting", "os", "sys", "subprocess", "importlib", "builtins", "inspect", "pickle",
    # introspection / escape helpers
    "eval", "exec", "compile", "open", "input", "globals", "locals", "vars", "getattr", "setattr", "delattr",
    "breakpoint", "help", "exit", "quit", "memoryview", "object", "type", "super", "classmethod",
    "staticmethod", "property", "format", "format_map", "query", "show_versions", "gi_frame", "cr_frame", "ag_frame", "f_globals", "f_locals", "f_back",
    "f_builtins", "tb_frame", "co_code", "func_globals", "mro",
}

SAFE_BUILTINS = (
    "abs all any bool bytes callable chr dict divmod enumerate filter float frozenset hash hex "
    "int isinstance issubclass iter len list map max min next oct ord pow print range repr reversed round "
    "set slice sorted str sum tuple zip True False None "
    "ArithmeticError AssertionError AttributeError Exception IndexError KeyError LookupError "
    "NameError OverflowError RuntimeError StopIteration TypeError ValueError ZeroDivisionError"
).split()


class SandboxError(Exception):
    """A rule of this sandbox was broken; the message is shown to the caller as is."""


def check_code(code: str) -> ast.Module:
    try:
        tree = ast.parse(code, filename="<calculation>", mode="exec")
    except SyntaxError as exc:
        raise SandboxError(f"SyntaxError on line {exc.lineno}: {exc.msg}") from None
    for node in ast.walk(tree):
        name = None
        if isinstance(node, ast.Name):
            name = node.id
        elif isinstance(node, ast.Attribute):
            name = node.attr
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if isinstance(node, ast.ClassDef):
                raise SandboxError(f"Line {node.lineno}: classes are not allowed here.")
            name = node.name
        elif isinstance(node, ast.arg):
            name = node.arg
        elif isinstance(node, ast.keyword):
            name = node.arg
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for m in mods:
                if m.split(".")[0] not in ALLOWED_MODULES or (isinstance(node, ast.ImportFrom) and node.level):
                    raise SandboxError(f"Line {node.lineno}: importing {m or '.'!r} is not allowed. "
                                       f"Allowed: {', '.join(sorted(ALLOWED_MODULES))}.")
            for a in node.names:
                if a.name.startswith("_") or a.name in BLOCKED_NAMES or a.name == "*":
                    raise SandboxError(f"Line {node.lineno}: importing {a.name!r} is not allowed.")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            raise SandboxError(f"Line {node.lineno}: global/nonlocal is not allowed.")
        elif isinstance(node, (ast.AsyncFunctionDef, ast.Await, ast.AsyncFor, ast.AsyncWith)):
            raise SandboxError(f"Line {node.lineno}: async code is not allowed.")
        if name is not None and ((name.startswith("_") and name != "_") or name in BLOCKED_NAMES):
            raise SandboxError(f"Line {getattr(node, 'lineno', '?')}: {name!r} is not allowed in calculations.")
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)) and \
                ("__" in node.value if isinstance(node.value, str) else b"__" in node.value):
            raise SandboxError(f"Line {node.lineno}: text containing '__' is not allowed.")
    return tree


# Modules the code may hold or reach through an attribute (pd.offsets, np.random, ...). Reaching any
# other module, e.g. the "sys" that some library module imported, is refused while the code runs.
REACHABLE_MODULES = ALLOWED_MODULES | {
    "numpy.random", "numpy.linalg", "pandas.tseries.offsets", "pandas.offsets", "pandas.arrays",
    "collections.abc", "datetime", "decimal", "re",
}


class _GuardAttributes(ast.NodeTransformer):
    """Turns every attribute read `x.name` into `_ga(x, "name")` so it is checked while running."""

    def visit_Attribute(self, node: ast.Attribute):
        self.generic_visit(node)
        if isinstance(node.ctx, ast.Load):
            call = ast.Call(func=ast.Name(id="_ga", ctx=ast.Load()), args=[node.value, ast.Constant(node.attr)], keywords=[])
            return ast.copy_location(call, node)
        return node


def _ga(obj, name: str):
    if name.startswith("_") or name in BLOCKED_NAMES:
        raise SandboxError(f"{name!r} is not allowed in calculations.")
    value = getattr(obj, name)
    if isinstance(value, ModuleType) and value.__name__ not in REACHABLE_MODULES:
        raise SandboxError(f"Reaching the module {value.__name__!r} is not allowed in calculations.")
    return value


def guard(tree: ast.Module) -> ast.Module:
    return ast.fix_missing_locations(_GuardAttributes().visit(tree))


def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name.split(".")[0] not in ALLOWED_MODULES:
        raise ImportError(f"importing {name!r} is not allowed")
    return builtins.__import__(name, globals, locals, fromlist, level)


def _block_network() -> None:
    import socket

    def refuse(*_a, **_k):
        raise OSError("network access is switched off in the calculation sandbox")

    for attr in ("socket", "create_connection", "create_server", "socketpair", "fromfd", "getaddrinfo"):
        setattr(socket, attr, refuse)


def build_frames(tables: dict, pd) -> dict:
    frames = {}
    for name, table in tables.items():
        cols = table.get("columns") or []
        rows = table.get("rows") or []
        keys = [c["key"] for c in cols] if cols else None
        df = pd.DataFrame(rows, columns=keys)
        for c in cols:
            k, t = c["key"], c.get("type", "text")
            if k not in df.columns:
                continue
            if t in ("number", "money", "percent", "qty"):
                df[k] = pd.to_numeric(df[k], errors="coerce")
            elif t in ("date", "datetime"):
                df[k] = pd.to_datetime(df[k], errors="coerce")
        frames[name] = df
    return frames


def _plain(v):
    """A JSON-safe Python value."""
    if v is None:
        return None
    if isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return None if (math.isnan(v) or math.isinf(v)) else round(v, 6)
    item = getattr(v, "item", None)  # numpy scalars
    if callable(item):
        try:
            return _plain(item())
        except (ValueError, TypeError):
            pass
    iso = getattr(v, "isoformat", None)  # datetime, date, pandas Timestamp
    if callable(iso):
        try:
            s = iso()
            return s[:-9] if s.endswith("T00:00:00") else s
        except ValueError:  # NaT
            return None
    if isinstance(v, (list, tuple, set)):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    try:
        import pandas as pd

        if v is pd.NaT or (pd.api.types.is_scalar(v) and pd.isna(v)):
            return None
    except (TypeError, ValueError):
        pass
    return str(v)


def to_output(result, pd) -> dict:
    if isinstance(result, pd.Series):
        result = result.to_frame(name=str(result.name) if result.name is not None else "value")
    if isinstance(result, pd.DataFrame):
        df = result
        if not isinstance(df.index, pd.RangeIndex) or df.index.name is not None:
            df = df.reset_index()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [" ".join(str(p) for p in c if str(p)) for c in df.columns]
        columns = [str(c) for c in df.columns]
        total = len(df)
        rows = [
            {columns[i]: _plain(v) for i, v in enumerate(rec)}
            for rec in df.head(MAX_RESULT_ROWS).itertuples(index=False, name=None)
        ]
        out = {"type": "table", "columns": columns, "row_count": total, "rows": rows}
        if total > MAX_RESULT_ROWS:
            out["note"] = f"Only the first {MAX_RESULT_ROWS} of {total} rows are returned."
        return out
    return {"type": "value", "value": _plain(result)}


def run(job: dict) -> dict:
    code = job.get("code")
    if not isinstance(code, str) or not code.strip():
        return {"ok": False, "error": "No code was given."}
    tables = job.get("tables") or {}
    if not isinstance(tables, dict):
        return {"ok": False, "error": "tables must be an object of name -> {columns, rows}."}
    try:
        tree = check_code(code)
    except SandboxError as exc:
        return {"ok": False, "error": str(exc)}

    import numpy as np
    import pandas as pd

    _block_network()
    try:
        frames = build_frames(tables, pd)
    except Exception as exc:  # noqa: BLE001 - bad input shape
        return {"ok": False, "error": f"Could not load the input tables: {exc}"}

    out = io.StringIO()

    def safe_print(*args, sep=" ", end="\n", **_k):
        if out.tell() < MAX_STDOUT_CHARS:
            out.write(sep.join(str(a) for a in args) + end)

    safe = {n: getattr(builtins, n) for n in SAFE_BUILTINS if hasattr(builtins, n)}
    safe.update({"print": safe_print, "__import__": _guarded_import})
    namespace = {"__builtins__": safe, "_ga": _ga, "__name__": "calculation", "pd": pd, "np": np, "math": math, "tables": frames}
    for name, df in frames.items():
        if name.isidentifier() and not name.startswith("_") and name not in namespace:
            namespace[name] = df
    if len(frames) == 1:
        namespace.setdefault("df", next(iter(frames.values())))

    try:
        exec(compile(guard(tree), "<calculation>", "exec"), namespace)  # noqa: S102 - this is the sandbox
    except SandboxError as exc:
        return {"ok": False, "error": str(exc), "stdout": out.getvalue()}
    except MemoryError:
        return {"ok": False, "error": "The calculation ran out of memory.", "stdout": out.getvalue()}
    except Exception as exc:  # noqa: BLE001 - report the user's error
        line = None
        for fr in traceback.extract_tb(exc.__traceback__):
            if fr.filename == "<calculation>":
                line = fr.lineno
        where = f" (line {line})" if line else ""
        return {"ok": False, "error": f"{type(exc).__name__}{where}: {exc}"[:1000], "stdout": out.getvalue()}

    if "result" not in namespace:
        return {"ok": False, "error": "The code must store its answer in a variable named result.",
                "stdout": out.getvalue()}
    try:
        result = to_output(namespace["result"], pd)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"Could not convert result: {exc}", "stdout": out.getvalue()}
    payload = {"ok": True, "result": result, "stdout": out.getvalue()[:MAX_STDOUT_CHARS]}
    if len(json.dumps(payload)) > MAX_RESULT_CHARS:
        return {"ok": False, "error": "The result is too large. Return fewer rows or a summary."}
    return payload


def main() -> None:
    real_stdout = sys.stdout
    sys.stdout = io.StringIO()  # anything that prints behind print()'s back can't corrupt the reply
    try:
        job = json.loads(sys.stdin.read())
    except ValueError:
        res = {"ok": False, "error": "Input was not valid JSON."}
    else:
        res = run(job)
    real_stdout.write(json.dumps(res, allow_nan=False))
    real_stdout.flush()


if __name__ == "__main__":
    main()
