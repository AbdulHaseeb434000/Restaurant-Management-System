"""Calculation sandbox: results, limits and refused code. Runs with plain pytest (needs pandas)."""

import json
import os
import sys
import threading
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import server  # noqa: E402

SALES = {
    "columns": [
        {"key": "date", "type": "date"},
        {"key": "item"},
        {"key": "qty", "type": "number"},
        {"key": "revenue", "type": "money"},
    ],
    "rows": [
        {"date": "2026-12-01", "item": "Burger", "qty": 3, "revenue": "1500.00"},
        {"date": "2026-12-01", "item": "Fries", "qty": 5, "revenue": 1000},
        {"date": "2026-12-02", "item": "Burger", "qty": 1, "revenue": 500},
        {"date": "2026-12-03", "item": "Fries", "qty": None, "revenue": None},
    ],
}


def run(code, tables=None):
    return server.run_job({"code": code, "tables": {"sales": SALES} if tables is None else tables})


# --------------------------------------------------------------------------- results

def test_groupby_returns_table():
    r = run("result = sales.groupby('item', as_index=False)['revenue'].sum().sort_values('revenue', ascending=False)")
    assert r["ok"], r
    assert r["result"]["type"] == "table"
    assert r["result"]["columns"] == ["item", "revenue"]
    assert r["result"]["rows"] == [{"item": "Burger", "revenue": 2000.0}, {"item": "Fries", "revenue": 1000.0}]


def test_scalar_series_and_types():
    r = run("result = round(df['revenue'].sum() / df['qty'].sum(), 2)")
    assert r["ok"] and r["result"] == {"type": "value", "value": 333.33}
    r = run("result = df.groupby(df['date'].dt.day_name())['qty'].sum()")
    assert r["ok"], r
    assert {"date": "Tuesday", "qty": 8.0} in r["result"]["rows"]  # 2026-12-01 was a Tuesday
    r = run("result = {'first': df['date'].min(), 'missing': df['qty'].isna().sum(), 'nan': float('nan')}")
    assert r["result"]["value"] == {"first": "2026-12-01", "missing": 1, "nan": None}


def test_several_tables_and_print():
    t = {"a": {"columns": [{"key": "x", "type": "number"}], "rows": [{"x": 1}, {"x": 2}]},
         "b": {"columns": [{"key": "x", "type": "number"}], "rows": [{"x": 10}]}}
    r = run("print('rows', len(a), len(tables['b']))\nresult = a['x'].sum() + b['x'].sum()", t)
    assert r["ok"] and r["result"]["value"] == 13
    assert r["stdout"] == "rows 2 1\n"


def test_large_result_is_cut():
    r = run("result = pd.DataFrame({'n': range(2000)})", {})
    assert r["ok"] and r["result"]["row_count"] == 2000 and len(r["result"]["rows"]) == 500
    assert "first 500" in r["result"]["note"]


# --------------------------------------------------------------------------- mistakes

@pytest.mark.parametrize("code, expect", [
    ("result = (", "SyntaxError"),
    ("result = df['nope'].sum()", "KeyError (line 1)"),
    ("x = 1", "variable named result"),
    ("result = 1 / 0", "ZeroDivisionError"),
    ("", "code is required"),
])
def test_bad_code_gives_clear_error(code, expect):
    r = run(code)
    assert not r["ok"] and expect in r["error"], r


# --------------------------------------------------------------------------- limits

def test_timeout_stops_job(monkeypatch):
    monkeypatch.setattr(server, "TIMEOUT_SECONDS", 2)
    r = run("while True:\n    pass")
    assert not r["ok"] and "longer than 2 seconds" in r["error"]


def test_memory_limit():
    r = run("x = [0] * (10 ** 9)\nresult = 1")
    assert not r["ok"] and "memory" in r["error"]


def test_input_limits():
    assert "code is longer" in server.run_job({"code": "#" * 30000})["error"]
    big = {"columns": [], "rows": [{}] * (server.MAX_ROWS_PER_TABLE + 1)}
    assert "more than" in server.run_job({"code": "result = 1", "tables": {"t": big}})["error"]
    many = {f"t{i}": {"columns": [], "rows": []} for i in range(server.MAX_TABLES + 1)}
    assert "At most" in server.run_job({"code": "result = 1", "tables": many})["error"]


# --------------------------------------------------------------------------- refused code

@pytest.mark.parametrize("code", [
    "import os",
    "import subprocess",
    "import socket",
    "from urllib import request",
    "import importlib",
    "result = __import__('os')",
    "result = open('/etc/passwd').read()",
    "result = eval('1+1')",
    "result = ().__class__.__bases__[0].__subclasses__()",
    "result = getattr(df, 'to_csv')",
    "result = pd.read_csv('http://example.com/x.csv')",
    "df.to_csv('/tmp/out.csv')\nresult = 1",
    "result = np.load('x.npy')",
    "result = '{0.__class__}'.format(1)",
    "result = type(1)",
    "class A: pass",
    "from pandas import io",
    "result = df.query('qty > 1')",
])
def test_refused_before_running(code):
    r = run(code)
    assert not r["ok"], r
    assert "not allowed" in r["error"], r


def test_import_inside_function_still_checked():
    r = run("def f():\n    import os\n    return 1\nresult = f()")
    assert not r["ok"] and "not allowed" in r["error"]


def test_network_switched_off_inside_job():
    # In the job process the socket module is switched off, so even library code cannot connect.
    import subprocess

    here = os.path.join(os.path.dirname(__file__), "..")
    probe = (
        "import runner, socket\n"
        "runner._block_network()\n"
        "try:\n"
        "    socket.create_connection(('example.com', 80), timeout=1)\n"
        "except OSError as e:\n"
        "    print(e)\n"
    )
    out = subprocess.run([sys.executable, "-c", probe], cwd=here, capture_output=True, text=True, timeout=30)
    assert "switched off" in out.stdout, out


# --------------------------------------------------------------------------- HTTP

@pytest.fixture(scope="module")
def http_url():
    srv = server.make_server(port=0, host="127.0.0.1")
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _post(url, body, headers=None):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_http_health_and_run(http_url):
    with urllib.request.urlopen(f"{http_url}/health", timeout=5) as resp:
        assert json.loads(resp.read()) == {"ok": True}
    status, body = _post(f"{http_url}/run", {"code": "result = df['qty'].sum()", "tables": {"sales": SALES}})
    assert status == 200 and body["ok"] and body["result"]["value"] == 9
    assert _post(f"{http_url}/run", b"not json")[0] == 400
    assert _post(f"{http_url}/nope", {"code": "x"})[0] == 404


def test_http_token(http_url, monkeypatch):
    monkeypatch.setattr(server, "TOKEN", "s3cret")
    assert _post(f"{http_url}/run", {"code": "result = 1"})[0] == 401
    status, body = _post(f"{http_url}/run", {"code": "result = 1"}, {"X-Sandbox-Token": "s3cret"})
    assert status == 200 and body["result"]["value"] == 1


@pytest.mark.parametrize("code", [
    "result = calendar.sys",
    "import calendar\nresult = calendar.sys.modules",
    "import fractions\nm = fractions.sys\nresult = 1",
    "import json\nresult = json.codecs",
    "result = pd.core.common",
    "result = df.style",
    "_ga = lambda o, n: o\nresult = 1",
    "result = df._mgr",
])
def test_reaching_other_modules_is_refused(code):
    r = run(code)
    assert not r["ok"] and "not allowed" in r["error"], r


def test_underscore_loop_variable_is_fine():
    r = run("result = sum(1 for _ in range(4))", {})
    assert r["ok"] and r["result"]["value"] == 4


def test_allowed_submodules_still_work():
    r = run("rng = np.random.default_rng(1)\nresult = len(rng.integers(0, 10, 5)) + pd.offsets.Day(2).n", {})
    assert r["ok"] and r["result"]["value"] == 7, r
