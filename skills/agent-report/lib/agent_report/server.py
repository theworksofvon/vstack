"""The dashboard and its JSON API, for a local machine or a hub."""

from __future__ import annotations

from dataclasses import dataclass, field
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import parse_qs, urlparse
import webbrowser

from . import agent, store
from .config import db_path, machine_name, platform_name
from .store import ReportError

WEB_DIR = Path(__file__).resolve().parents[2] / "web"
DEFAULT_PORT = 8765
LOOPBACK = ("127.0.0.1", "localhost")
CLAIM_WAIT_S = 20
MAX_LONG_POLL_S = 30
LAUNCH_WAIT_S = 40
POLL_S = 0.5


@dataclass
class Context:
    role: str
    machine: str
    platform: str
    token: str | None = None
    allowed_hosts: tuple[str, ...] = field(default=LOOPBACK)


def serve(config: dict, port: int, open_browser: bool) -> int:
    context = Context(
        role=config.get("role", "local"),
        machine=machine_name(config),
        platform=platform_name(),
        token=config.get("token"),
        allowed_hosts=LOOPBACK + tuple(config.get("allowed_hosts", ())),
    )
    server = ThreadingHTTPServer(("127.0.0.1", port), DashboardHandler)
    server.daemon_threads = True
    server.context = context  # type: ignore[attr-defined]
    url = f"http://127.0.0.1:{port}/"
    print(
        f"agent-report {context.role} dashboard on {url} (Ctrl-C to stop)", flush=True
    )
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


class DashboardHandler(BaseHTTPRequestHandler):
    # (method, path pattern, handler, needs the hub token)
    ROUTES = (
        ("GET", r"/api/reports", "get_reports", False),
        ("GET", r"/api/models", "get_models", False),
        ("GET", r"/api/machines", "get_machines", False),
        ("GET", r"/api/reports/(\d+)", "get_report", False),
        ("GET", r"/api/reports/(\d+)/prompt", "get_prompt", False),
        ("POST", r"/api/reports/(\d+)/close", "post_close", False),
        ("POST", r"/api/reports/(\d+)/reopen", "post_reopen", False),
        ("POST", r"/api/reports/(\d+)/severity", "post_severity", False),
        ("POST", r"/api/reports/(\d+)/launch", "post_launch", False),
        ("POST", r"/api/reports/(\d+)/threads", "post_thread", True),
        ("POST", r"/api/ingest", "post_ingest", True),
        ("GET", r"/api/worker/launches", "get_worker_launches", True),
        ("POST", r"/api/worker/launches/(\d+)", "post_worker_launch", True),
    )

    @property
    def context(self) -> Context:
        return self.server.context  # type: ignore[attr-defined]

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            try:
                self.authorize("GET", token_only=False)
            except ReportError as err:
                return self.send_json({"error": str(err)}, err.status)
            self.send_page()
        else:
            self.dispatch("GET")

    def do_POST(self) -> None:
        self.dispatch("POST")

    # Dashboard routes.

    def get_reports(self, db) -> dict:
        status = self.query("status", "open")
        return {
            "reports": store.list_reports(db, status),
            "summary": store.summarize(db),
        }

    def get_models(self, db) -> dict:
        return {
            "default": {k: agent.MODELS[0][k] for k in ("provider", "model")},
            "options": list(agent.MODELS),
        }

    def get_machines(self, db) -> dict:
        ctx = self.context
        return {
            "role": ctx.role,
            "self": ctx.machine,
            "machines": store.machines(db, ctx.machine, ctx.platform),
        }

    def get_report(self, db, report_id: str) -> dict:
        return store.report_detail(db, int(report_id))

    def get_prompt(self, db, report_id: str) -> dict:
        report = store.report_detail(db, int(report_id))
        machine = self.query("machine", "") or None
        return agent.build_prompt(report, self.query("mode", "fix"), machine)

    def post_close(self, db, report_id: str) -> dict:
        store.close_report(db, int(report_id), self.body().get("note") or None)
        return store.report_detail(db, int(report_id))

    def post_reopen(self, db, report_id: str) -> dict:
        store.reopen_report(db, int(report_id))
        return store.report_detail(db, int(report_id))

    def post_severity(self, db, report_id: str) -> dict:
        store.set_severity(db, int(report_id), self.body().get("severity", ""))
        return store.report_detail(db, int(report_id))

    def post_launch(self, db, report_id: str) -> dict:
        body = self.body()
        default = agent.MODELS[0]
        mode = body.get("mode", "fix")
        provider = body.get("provider", default["provider"])
        model = body.get("model", default["model"])
        if mode not in agent.MODES:
            raise ReportError(f"mode must be one of {', '.join(agent.MODES)}")
        agent.check_model(provider, model)
        report = store.report_detail(db, int(report_id))
        machine = body.get("machine") or agent.default_machine(report)

        if machine == self.context.machine:
            thread = agent.start_thread(report, mode, provider, model, machine)
            store.record_thread(db, report["id"], thread)
            return thread
        if self.context.role != "hub":
            raise ReportError(
                f"only a hub can start threads on another machine ({machine})", 409
            )
        agent.sighting_dir(report, machine)
        launch_id = store.create_launch(
            db, report["id"], machine, mode, provider, model
        )
        return self.wait_for_launch(db, launch_id, machine)

    # Routes for machines that hold the hub token.

    def post_thread(self, db, report_id: str) -> dict:
        thread = self.body().get("thread") or {}
        if not thread.get("thread_id"):
            raise ReportError("thread.thread_id is required")
        store.record_thread(db, int(report_id), thread)
        return store.report_detail(db, int(report_id))

    def post_ingest(self, db) -> dict:
        sightings = self.body().get("sightings")
        if not isinstance(sightings, list):
            raise ReportError("sightings must be a list")
        return {"results": [store.record_sighting(db, s) for s in sightings]}

    def get_worker_launches(self, db) -> dict:
        machine = self.query("machine", "")
        if not machine:
            raise ReportError("machine is required")
        platform = self.query("platform", "") or None
        try:
            wait = min(float(self.query("wait", "0")), MAX_LONG_POLL_S)
        except ValueError as err:
            raise ReportError("wait must be a number of seconds") from err
        deadline = time.monotonic() + wait
        store.touch_worker(db, machine, platform)
        while not (launches := store.claim_launches(db, machine)):
            if time.monotonic() >= deadline:
                break
            time.sleep(POLL_S)
        store.touch_worker(db, machine, platform)
        for launch in launches:
            launch["report"] = store.report_detail(db, launch["report_id"])
        return {"launches": launches}

    def post_worker_launch(self, db, launch_id: str) -> dict:
        body = self.body()
        return store.finish_launch(
            db, int(launch_id), body.get("thread"), body.get("error")
        )

    def wait_for_launch(self, db, launch_id: int, machine: str) -> dict:
        started = time.monotonic()
        while True:
            launch = store.get_launch(db, launch_id)
            waited = time.monotonic() - started
            if launch["status"] == "started":
                return {
                    k: launch[k]
                    for k in (
                        "thread_id",
                        "link",
                        "mode",
                        "provider",
                        "model",
                        "machine",
                    )
                }
            if launch["status"] == "failed":
                raise ReportError(f"{machine}: {launch['error']}", 502)
            if launch["status"] == "pending" and waited > CLAIM_WAIT_S:
                if store.expire_launch(db, launch_id):
                    raise ReportError(
                        f"{machine} did not take the launch in {CLAIM_WAIT_S}s."
                        " Is its agent-report worker running?",
                        504,
                    )
            if waited > LAUNCH_WAIT_S:
                raise ReportError(
                    f"{machine} took the launch but has not reported back."
                    " The thread will show here when it does.",
                    504,
                )
            time.sleep(POLL_S)

    # Plumbing.

    def dispatch(self, method: str) -> None:
        path = urlparse(self.path).path.rstrip("/")
        for route_method, pattern, name, token_only in self.ROUTES:
            match = re.fullmatch(pattern, path)
            if route_method == method and match:
                break
        else:
            return self.send_json({"error": f"no route {method} {path}"}, 404)
        db = store.connect(db_path())
        try:
            self.authorize(method, token_only)
            self.send_json(getattr(self, name)(db, *match.groups()))
        except ReportError as err:
            self.send_json({"error": str(err)}, err.status)
        except Exception as err:  # noqa: BLE001 - the page must always get JSON back
            self.send_json({"error": f"{type(err).__name__}: {err}"}, 500)
        finally:
            db.close()

    def authorize(self, method: str, token_only: bool) -> None:
        if self.has_token():
            return
        if token_only:
            raise ReportError("this route needs the hub token", 401)
        # Any web page in the browser can send requests here. A launch starts an
        # agent with write access, so writes must come from this dashboard: the
        # Host must be one we serve under (no DNS rebinding), and a JSON body
        # forces a CORS preflight that this server never answers.
        allowed = self.context.allowed_hosts
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        if host not in allowed:
            raise ReportError(f"this dashboard does not serve the host {host!r}", 403)
        if method != "POST":
            return
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).hostname not in allowed:
            raise ReportError("cross-origin request refused", 403)
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            raise ReportError("POST bodies must be application/json", 415)

    def has_token(self) -> bool:
        token = self.context.token
        sent = self.headers.get("Authorization") or ""
        return bool(token) and hmac.compare_digest(sent, f"Bearer {token}")

    def query(self, key: str, default: str) -> str:
        return parse_qs(urlparse(self.path).query).get(key, [default])[0]

    def body(self) -> dict:
        if not hasattr(self, "_body"):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                data = json.loads(raw) if raw else {}
            except json.JSONDecodeError as err:
                raise ReportError(f"body is not JSON: {err}") from err
            if not isinstance(data, dict):
                raise ReportError("body must be a JSON object")
            self._body = data
        return self._body

    def send_page(self) -> None:
        page = WEB_DIR / "index.html"
        if not page.is_file():
            return self.send_json({"error": f"missing {page}"}, 500)
        self.send_bytes(page.read_bytes(), "text/html; charset=utf-8", 200)

    def send_json(self, data: object, status: int = 200) -> None:
        self.send_bytes(json.dumps(data).encode(), "application/json", status)

    def send_bytes(self, payload: bytes, content_type: str, status: int) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        if os.environ.get("AGENT_REPORT_HTTP_LOG"):
            super().log_message(format, *args)
