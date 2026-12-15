"""The client side of a hub: send sightings, read reports, and run launches here."""

from __future__ import annotations

import json
import sqlite3
import sys
import time
import urllib.error
from urllib.parse import quote
import urllib.request

from . import agent
from .config import machine_name, platform_name
from .store import ReportError, now

# The hub holds each poll open until a launch arrives or LONG_POLL_S passes,
# so an idle worker sends about 2 requests a minute and a launch starts at once.
LONG_POLL_S = 25
RETRY_S = 5
SEND_TIMEOUT_S = 5
OUTBOX_BATCH = 50


class HubClient:
    def __init__(self, url: str, token: str):
        self.url = url.rstrip("/")
        self.token = token

    def get(self, path: str, timeout: float = SEND_TIMEOUT_S) -> object:
        return self.request("GET", path, None, timeout)

    def post(self, path: str, body: dict, timeout: float = SEND_TIMEOUT_S) -> object:
        return self.request("POST", path, body, timeout)

    def request(
        self, method: str, path: str, body: dict | None, timeout: float
    ) -> object:
        request = urllib.request.Request(
            self.url + path,
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as err:
            with err:
                try:
                    message = json.loads(err.read()).get("error", err.reason)
                except (json.JSONDecodeError, AttributeError):
                    message = err.reason
            raise ReportError(f"hub: {message}", err.code) from err
        except (urllib.error.URLError, OSError) as err:
            reason = getattr(err, "reason", err)
            raise ReportError(f"hub unreachable at {self.url}: {reason}", 503) from err


def client_for(config: dict) -> HubClient:
    if not config.get("hub") or not config.get("token"):
        raise ReportError("this machine has no hub; run `agent-report hub join URL`")
    return HubClient(config["hub"], config["token"])


def queue(db: sqlite3.Connection, sighting: dict) -> None:
    db.execute(
        "INSERT OR IGNORE INTO outbox (uid, payload, created_at) VALUES (?, ?, ?)",
        (sighting["uid"], json.dumps(sighting), now()),
    )
    db.commit()


def flush(db: sqlite3.Connection, client: HubClient) -> list[dict]:
    """Send queued sightings. Returns the hub's answer for each one it stored."""
    rows = db.execute(
        "SELECT uid, payload FROM outbox ORDER BY created_at LIMIT ?", (OUTBOX_BATCH,)
    ).fetchall()
    if not rows:
        return []
    try:
        answer = client.post(
            "/api/ingest", {"sightings": [json.loads(r["payload"]) for r in rows]}
        )
    except ReportError as err:
        db.executemany(
            "UPDATE outbox SET attempts = attempts + 1, last_error = ? WHERE uid = ?",
            [(str(err), r["uid"]) for r in rows],
        )
        db.commit()
        raise
    results = answer["results"]
    db.executemany("DELETE FROM outbox WHERE uid = ?", [(r["uid"],) for r in results])
    db.commit()
    return results


def adopt_local_reports(db: sqlite3.Connection) -> int:
    """Queue every sighting in this machine's own database for the hub, once.

    Run when a machine joins a hub, so the reports it already has are not lost.
    """
    rows = db.execute(
        "SELECT s.*, r.title, r.repo, r.severity, r.workaround, r.tags"
        " FROM sightings s JOIN reports r ON r.id = s.report_id"
        " WHERE r.status = 'open' ORDER BY s.seen_at"
    ).fetchall()
    for row in rows:
        queue(
            db,
            {
                "uid": row["uid"],
                "title": row["title"],
                "detail": row["detail"],
                "repo": row["repo"],
                "severity": row["severity"],
                "workaround": row["workaround"],
                "tags": json.loads(row["tags"]),
                "agent": row["agent"],
                "machine": row["machine"],
                "platform": row["platform"] or platform_name(),
                "session": row["session"],
                "cwd": row["cwd"],
                "seen_at": row["seen_at"],
            },
        )
    return len(rows)


def run_worker(db: sqlite3.Connection, config: dict, once: bool = False) -> int:
    """Send queued sightings and start the threads the hub asks this machine for."""
    client = client_for(config)
    machine, platform = machine_name(config), platform_name()
    while True:
        try:
            flush(db, client)
            wait = 0 if once else LONG_POLL_S
            answer = client.get(
                f"/api/worker/launches?machine={quote(machine)}"
                f"&platform={platform}&wait={wait}",
                timeout=wait + SEND_TIMEOUT_S,
            )
            for launch in answer["launches"]:
                run_launch(client, launch, machine)
        except ReportError as err:
            print(f"agent-report worker: {err}", file=sys.stderr, flush=True)
            if not once:
                time.sleep(RETRY_S)
        if once:
            return 0


def run_launch(client: HubClient, launch: dict, machine: str) -> None:
    try:
        thread = agent.start_thread(
            launch["report"],
            launch["mode"],
            launch["provider"],
            launch["model"],
            machine,
        )
        body: dict = {"thread": thread}
        print(
            f"agent-report worker: started {thread['mode']} thread for"
            f" #{launch['report']['id']}: {thread['link'] or thread['thread_id']}",
            flush=True,
        )
    except ReportError as err:
        body = {"error": str(err)}
        print(f"agent-report worker: launch #{launch['id']} failed: {err}", flush=True)
    client.post(f"/api/worker/launches/{launch['id']}", body)
