"""Calculation sandbox for the AI Business Analyst.

A tiny HTTP service (standard library only, plus pandas for the jobs) that the backend calls with
some pandas code and the report rows it already fetched. Each job runs in a brand-new Python process
(runner.py) with hard limits on CPU time, memory, open files and file writes, and is killed after a
wall-clock timeout. The service never sees the database and, in Docker Compose, sits on an internal
network with no route to the internet.

    GET  /health  -> {"ok": true}
    POST /run     -> body {"code": "...", "tables": {"daily": {"columns": [...], "rows": [...]}}}
                     reply {"ok": true, "result": {...}, "stdout": "...", "elapsed_ms": 12}
                        or {"ok": false, "error": "..."}

Settings (environment variables): SANDBOX_PORT (8000), SANDBOX_TIMEOUT_SECONDS (10),
SANDBOX_MEMORY_MB (512, address space per job), SANDBOX_MAX_JOBS (2 at once),
SANDBOX_MAX_BODY_MB (4), SANDBOX_TOKEN (optional shared secret, sent as X-Sandbox-Token).
"""

from __future__ import annotations

import hmac
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "runner.py")

PORT = int(os.environ.get("SANDBOX_PORT", "8000"))
TIMEOUT_SECONDS = float(os.environ.get("SANDBOX_TIMEOUT_SECONDS", "10"))
MEMORY_MB = int(os.environ.get("SANDBOX_MEMORY_MB", "512"))
MAX_JOBS = int(os.environ.get("SANDBOX_MAX_JOBS", "2"))
MAX_BODY_BYTES = int(float(os.environ.get("SANDBOX_MAX_BODY_MB", "4")) * 1024 * 1024)
MAX_REPLY_BYTES = 512 * 1024
MAX_TABLES = 10
MAX_ROWS_PER_TABLE = 20000
MAX_CODE_CHARS = 20000
TOKEN = os.environ.get("SANDBOX_TOKEN", "")

_slots = threading.BoundedSemaphore(MAX_JOBS)


def _limit_child() -> None:
    """Runs in the job process just before Python starts: hard resource limits."""
    import resource

    mem = MEMORY_MB * 1024 * 1024
    cpu = max(1, int(TIMEOUT_SECONDS))
    resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))  # cannot write files of any size
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))


def _child_env() -> dict:
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": "/tmp",
        "LANG": "C.UTF-8",
        # one thread each, so a job cannot fan out over every core
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_MAX_THREADS": "1",
    }


def validate(job) -> str | None:
    if not isinstance(job, dict):
        return "Body must be a JSON object."
    code = job.get("code")
    if not isinstance(code, str) or not code.strip():
        return "code is required."
    if len(code) > MAX_CODE_CHARS:
        return f"code is longer than {MAX_CODE_CHARS} characters."
    tables = job.get("tables", {})
    if not isinstance(tables, dict):
        return "tables must be an object of name -> {columns, rows}."
    if len(tables) > MAX_TABLES:
        return f"At most {MAX_TABLES} tables per job."
    for name, t in tables.items():
        if not isinstance(t, dict) or not isinstance(t.get("rows", []), list) or not isinstance(t.get("columns", []), list):
            return f"Table {name!r} must look like {{columns: [...], rows: [...]}}."
        if len(t.get("rows", [])) > MAX_ROWS_PER_TABLE:
            return f"Table {name!r} has more than {MAX_ROWS_PER_TABLE} rows."
    return None


def run_job(job: dict) -> dict:
    """Run one job in a fresh limited process and return its JSON reply."""
    error = validate(job)
    if error:
        return {"ok": False, "error": error}
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="job-") as workdir:
        proc = subprocess.Popen(
            [sys.executable, "-I", "-B", RUNNER],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=workdir,
            env=_child_env(),
            preexec_fn=_limit_child,
            start_new_session=True,  # own process group, so the whole group can be killed
            close_fds=True,
        )
        try:
            out, _ = proc.communicate(json.dumps(job).encode(), timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            _kill(proc)
            return {"ok": False, "error": f"The calculation took longer than {TIMEOUT_SECONDS:g} seconds and was stopped."}
        finally:
            _kill(proc)
    elapsed = int((time.monotonic() - started) * 1000)
    if proc.returncode in (-signal.SIGXCPU, -signal.SIGKILL) and not out:
        return {"ok": False, "error": "The calculation used too much CPU time and was stopped.", "elapsed_ms": elapsed}
    if len(out) > MAX_REPLY_BYTES:
        return {"ok": False, "error": "The result is too large. Return fewer rows or a summary.", "elapsed_ms": elapsed}
    try:
        reply = json.loads(out.decode() or "null")
    except ValueError:
        reply = None
    if not isinstance(reply, dict):
        why = "ran out of memory" if proc.returncode not in (0, None) else "returned nothing"
        return {"ok": False, "error": f"The calculation {why} (exit code {proc.returncode}).", "elapsed_ms": elapsed}
    reply["elapsed_ms"] = elapsed
    return reply


def _kill(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.wait()


class Handler(BaseHTTPRequestHandler):
    server_version = "rms-calc-sandbox/1"
    sys_version = ""

    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):  # one short line per request, never the code or data
        sys.stderr.write("sandbox %s %s\n" % (self.command, self.path))

    def do_GET(self):
        if self.path == "/health":
            return self._send(200, {"ok": True})
        return self._send(404, {"ok": False, "error": "Not found."})

    def do_POST(self):
        if self.path != "/run":
            return self._send(404, {"ok": False, "error": "Not found."})
        if TOKEN and not hmac.compare_digest(self.headers.get("X-Sandbox-Token", ""), TOKEN):
            return self._send(401, {"ok": False, "error": "Missing or wrong sandbox token."})
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length <= 0:
            return self._send(400, {"ok": False, "error": "A JSON body is required."})
        if length > MAX_BODY_BYTES:
            return self._send(413, {"ok": False, "error": f"Body is larger than {MAX_BODY_BYTES // (1024 * 1024)} MB."})
        try:
            job = json.loads(self.rfile.read(length))
        except ValueError:
            return self._send(400, {"ok": False, "error": "Body is not valid JSON."})
        if not _slots.acquire(timeout=5):
            return self._send(429, {"ok": False, "error": "The sandbox is busy. Try again in a moment."})
        try:
            reply = run_job(job)
        finally:
            _slots.release()
        return self._send(200, reply)


def make_server(port: int = PORT, host: str = "0.0.0.0") -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


if __name__ == "__main__":
    srv = make_server()
    print(f"calculation sandbox listening on :{srv.server_address[1]}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
