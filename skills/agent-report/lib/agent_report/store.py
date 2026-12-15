"""The SQLite store: reports, their sightings, agent threads, and the launch queue."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import re
import sqlite3
import uuid

SEVERITIES = ("low", "medium", "high")
WORKER_ONLINE_S = 45
SENSITIVE = re.compile(
    r"(?i)(api[_-]?key|token|secret|password|authorization)(\s*[=:]\s*)([^\s,;\"']+)"
)
BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
  id          INTEGER PRIMARY KEY,
  title       TEXT NOT NULL,
  title_key   TEXT NOT NULL,
  detail      TEXT NOT NULL,
  repo        TEXT,
  severity    TEXT NOT NULL,
  workaround  TEXT,
  tags        TEXT NOT NULL DEFAULT '[]',
  status      TEXT NOT NULL DEFAULT 'open',
  close_note  TEXT,
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sightings (
  id         INTEGER PRIMARY KEY,
  report_id  INTEGER NOT NULL REFERENCES reports(id),
  agent      TEXT NOT NULL,
  machine    TEXT NOT NULL,
  session    TEXT,
  cwd        TEXT NOT NULL,
  detail     TEXT NOT NULL,
  seen_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS threads (
  id          INTEGER PRIMARY KEY,
  report_id   INTEGER NOT NULL REFERENCES reports(id),
  thread_id   TEXT NOT NULL,
  link        TEXT,
  mode        TEXT NOT NULL,
  provider    TEXT NOT NULL,
  model       TEXT NOT NULL,
  started_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS launches (
  id            INTEGER PRIMARY KEY,
  report_id     INTEGER NOT NULL REFERENCES reports(id),
  machine       TEXT NOT NULL,
  mode          TEXT NOT NULL,
  provider      TEXT NOT NULL,
  model         TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'pending',
  thread_id     TEXT,
  link          TEXT,
  error         TEXT,
  requested_at  TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workers (
  machine    TEXT PRIMARY KEY,
  platform   TEXT,
  last_seen  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
  uid         TEXT PRIMARY KEY,
  payload     TEXT NOT NULL,
  created_at  TEXT NOT NULL,
  attempts    INTEGER NOT NULL DEFAULT 0,
  last_error  TEXT
);
CREATE INDEX IF NOT EXISTS reports_open_key ON reports(status, repo, title_key);
CREATE INDEX IF NOT EXISTS launches_pending ON launches(machine, status);
"""

# Columns added after the first release; ALTER TABLE has no IF NOT EXISTS.
MIGRATIONS = (
    ("sightings", "uid", "TEXT"),
    ("sightings", "platform", "TEXT"),
    ("threads", "machine", "TEXT"),
)


class ReportError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode = WAL")
    db.executescript(SCHEMA)
    for table, column, kind in MIGRATIONS:
        columns = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    db.execute(
        "UPDATE sightings SET uid = lower(hex(randomblob(16))) WHERE uid IS NULL"
    )
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS sightings_uid ON sightings(uid)")
    db.commit()
    return db


def new_sighting(
    *,
    title: str,
    detail: str,
    repo: str | None,
    severity: str,
    workaround: str | None,
    tags: list[str],
    agent: str,
    machine: str,
    platform: str,
    session: str | None,
    cwd: str,
) -> dict:
    """One sighting, ready to store here or to send to a hub."""
    if severity not in SEVERITIES:
        raise ReportError(f"severity must be one of {', '.join(SEVERITIES)}")
    return {
        "uid": uuid.uuid4().hex,
        "title": redact(" ".join(title.split())),
        "detail": redact(detail.strip()),
        "repo": repo,
        "severity": severity,
        "workaround": redact(workaround.strip()) if workaround else None,
        "tags": sorted({t.strip().lower() for t in tags if t.strip()}),
        "agent": agent,
        "machine": machine,
        "platform": platform,
        "session": session,
        "cwd": cwd,
        "seen_at": now(),
    }


def record_sighting(db: sqlite3.Connection, s: dict) -> dict:
    """Store a sighting. A repeat of an open problem joins its report.

    Sending a sighting twice, as a retry after a lost reply does, stores it once.
    """
    seen = db.execute(
        "SELECT report_id FROM sightings WHERE uid = ?", (s["uid"],)
    ).fetchone()
    if seen:
        return {"uid": s["uid"], "report_id": seen["report_id"], "status": "duplicate"}

    title = redact(" ".join(s["title"].split()))
    severity = s.get("severity", "medium")
    if severity not in SEVERITIES:
        raise ReportError(f"severity must be one of {', '.join(SEVERITIES)}")
    tags = sorted({t.strip().lower() for t in s.get("tags") or [] if t.strip()})
    workaround = redact(s["workaround"]) if s.get("workaround") else None
    stamp = s.get("seen_at") or now()
    existing = db.execute(
        "SELECT id, tags, severity FROM reports"
        " WHERE status = 'open' AND title_key = ? AND repo IS ?",
        (title_key(title), s.get("repo")),
    ).fetchone()

    if existing:
        report_id = existing["id"]
        merged_tags = sorted(set(json.loads(existing["tags"])) | set(tags))
        severity = max(existing["severity"], severity, key=SEVERITIES.index)
        db.execute(
            "UPDATE reports SET tags = ?, severity = ?, workaround = COALESCE(workaround, ?),"
            " updated_at = ? WHERE id = ?",
            (json.dumps(merged_tags), severity, workaround, stamp, report_id),
        )
    else:
        report_id = db.execute(
            "INSERT INTO reports (title, title_key, detail, repo, severity, workaround, tags,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                title,
                title_key(title),
                redact(s["detail"]),
                s.get("repo"),
                severity,
                workaround,
                json.dumps(tags),
                stamp,
                stamp,
            ),
        ).lastrowid

    db.execute(
        "INSERT INTO sightings (report_id, uid, agent, machine, platform, session, cwd,"
        " detail, seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            report_id,
            s["uid"],
            s.get("agent") or "unknown",
            s["machine"],
            s.get("platform"),
            s.get("session"),
            s.get("cwd") or "",
            redact(s["detail"]),
            stamp,
        ),
    )
    db.commit()
    count = db.execute(
        "SELECT COUNT(*) FROM sightings WHERE report_id = ?", (report_id,)
    ).fetchone()[0]
    return {
        "uid": s["uid"],
        "report_id": report_id,
        "status": "sighting" if existing else "filed",
        "sightings": count,
        "title": title,
    }


def list_reports(
    db: sqlite3.Connection, status: str = "open", repo: str | None = None
) -> list[dict]:
    if status not in ("open", "closed", "all"):
        raise ReportError("status must be open, closed, or all")
    where, params = [], []
    if status != "all":
        where.append("r.status = ?")
        params.append(status)
    if repo:
        where.append("r.repo = ?")
        params.append(repo)
    rows = db.execute(
        "SELECT r.*, COUNT(s.id) AS sightings, MAX(s.seen_at) AS last_seen,"
        " GROUP_CONCAT(DISTINCT s.agent) AS agents,"
        " GROUP_CONCAT(DISTINCT s.machine || '|' || COALESCE(s.platform, '')) AS machine_pairs"
        " FROM reports r JOIN sightings s ON s.report_id = r.id"
        + (" WHERE " + " AND ".join(where) if where else "")
        + " GROUP BY r.id ORDER BY sightings DESC, last_seen DESC",
        params,
    ).fetchall()
    return [report_dict(r) for r in rows]


def summarize(db: sqlite3.Connection) -> dict:
    open_reports = list_reports(db, "open")
    by_agent: dict[str, int] = {}
    for r in open_reports:
        for agent in r["agents"]:
            by_agent[agent] = by_agent.get(agent, 0) + 1
    closed = db.execute(
        "SELECT COUNT(*) FROM reports WHERE status = 'closed'"
    ).fetchone()[0]
    return {
        "open": len(open_reports),
        "closed": closed,
        "high_open": sum(r["severity"] == "high" for r in open_reports),
        "with_workaround_open": sum(bool(r["workaround"]) for r in open_reports),
        "open_by_agent": by_agent,
    }


def report_detail(db: sqlite3.Connection, report_id: int) -> dict:
    fetch_report(db, report_id)
    [report] = [r for r in list_reports(db, "all") if r["id"] == report_id]
    report["sightings_list"] = [
        {
            k: s[k]
            for k in (
                "agent",
                "machine",
                "platform",
                "session",
                "cwd",
                "detail",
                "seen_at",
            )
        }
        for s in db.execute(
            "SELECT * FROM sightings WHERE report_id = ? ORDER BY seen_at", (report_id,)
        )
    ]
    report["threads"] = [
        {
            k: t[k]
            for k in (
                "thread_id",
                "link",
                "mode",
                "provider",
                "model",
                "machine",
                "started_at",
            )
        }
        for t in db.execute(
            "SELECT * FROM threads WHERE report_id = ? ORDER BY started_at DESC",
            (report_id,),
        )
    ]
    return report


def close_report(db: sqlite3.Connection, report_id: int, note: str | None) -> None:
    fetch_report(db, report_id)
    db.execute(
        "UPDATE reports SET status = 'closed', close_note = ?, updated_at = ? WHERE id = ?",
        (redact(note) if note else None, now(), report_id),
    )
    db.commit()


def reopen_report(db: sqlite3.Connection, report_id: int) -> None:
    report = fetch_report(db, report_id)
    clash = db.execute(
        "SELECT id FROM reports WHERE status = 'open' AND title_key = ? AND repo IS ? AND id != ?",
        (report["title_key"], report["repo"], report_id),
    ).fetchone()
    if clash:
        raise ReportError(f"#{clash['id']} is already open for the same problem", 409)
    db.execute(
        "UPDATE reports SET status = 'open', close_note = NULL, updated_at = ? WHERE id = ?",
        (now(), report_id),
    )
    db.commit()


def set_severity(db: sqlite3.Connection, report_id: int, severity: str) -> None:
    if severity not in SEVERITIES:
        raise ReportError(f"severity must be one of {', '.join(SEVERITIES)}")
    fetch_report(db, report_id)
    db.execute(
        "UPDATE reports SET severity = ?, updated_at = ? WHERE id = ?",
        (severity, now(), report_id),
    )
    db.commit()


def record_thread(db: sqlite3.Connection, report_id: int, thread: dict) -> None:
    fetch_report(db, report_id)
    db.execute(
        "INSERT INTO threads (report_id, thread_id, link, mode, provider, model, machine,"
        " started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            report_id,
            thread["thread_id"],
            thread.get("link"),
            thread["mode"],
            thread["provider"],
            thread["model"],
            thread.get("machine"),
            thread.get("started_at") or now(),
        ),
    )
    db.commit()


def touch_worker(db: sqlite3.Connection, machine: str, platform: str | None) -> None:
    db.execute(
        "INSERT INTO workers (machine, platform, last_seen) VALUES (?, ?, ?)"
        " ON CONFLICT(machine) DO UPDATE SET platform = excluded.platform,"
        " last_seen = excluded.last_seen",
        (machine, platform, now()),
    )
    db.commit()


def machines(db: sqlite3.Connection, own: str, own_platform: str) -> list[dict]:
    """Every machine seen in a sighting or as a worker, and whether it can launch now."""
    found: dict[str, dict] = {}
    for row in db.execute(
        "SELECT machine, platform, MAX(seen_at) AS last_seen FROM sightings GROUP BY machine"
    ):
        found[row["machine"]] = {
            "machine": row["machine"],
            "platform": row["platform"],
            "online": False,
            "worker_seen": None,
        }
    cutoff = (
        (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=WORKER_ONLINE_S))
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    for row in db.execute("SELECT * FROM workers"):
        entry = found.setdefault(row["machine"], {"machine": row["machine"]})
        entry["platform"] = row["platform"] or entry.get("platform")
        entry["worker_seen"] = row["last_seen"]
        entry["online"] = row["last_seen"] >= cutoff
    entry = found.setdefault(own, {"machine": own, "worker_seen": None})
    entry.update(platform=own_platform, online=True, hub=True)
    return sorted(
        found.values(), key=lambda m: (not m.get("hub"), m["machine"].lower())
    )


def create_launch(
    db: sqlite3.Connection,
    report_id: int,
    machine: str,
    mode: str,
    provider: str,
    model: str,
) -> int:
    fetch_report(db, report_id)
    stamp = now()
    launch_id = db.execute(
        "INSERT INTO launches (report_id, machine, mode, provider, model, requested_at,"
        " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (report_id, machine, mode, provider, model, stamp, stamp),
    ).lastrowid
    db.commit()
    return launch_id


def get_launch(db: sqlite3.Connection, launch_id: int) -> dict:
    row = db.execute("SELECT * FROM launches WHERE id = ?", (launch_id,)).fetchone()
    if row is None:
        raise ReportError(f"no launch #{launch_id}", 404)
    return dict(row)


def claim_launches(db: sqlite3.Connection, machine: str) -> list[dict]:
    claimed = []
    for row in db.execute(
        "SELECT id FROM launches WHERE machine = ? AND status = 'pending' ORDER BY id",
        (machine,),
    ).fetchall():
        took = db.execute(
            "UPDATE launches SET status = 'claimed', updated_at = ?"
            " WHERE id = ? AND status = 'pending'",
            (now(), row["id"]),
        ).rowcount
        if took:
            claimed.append(get_launch(db, row["id"]))
    db.commit()
    return claimed


def finish_launch(
    db: sqlite3.Connection, launch_id: int, thread: dict | None, error: str | None
) -> dict:
    launch = get_launch(db, launch_id)
    if launch["status"] != "claimed":
        raise ReportError(
            f"launch #{launch_id} is {launch['status']}, not claimed", 409
        )
    if thread:
        db.execute(
            "UPDATE launches SET status = 'started', thread_id = ?, link = ?, updated_at = ?"
            " WHERE id = ?",
            (thread["thread_id"], thread.get("link"), now(), launch_id),
        )
        record_thread(
            db,
            launch["report_id"],
            thread | {k: launch[k] for k in ("mode", "provider", "model", "machine")},
        )
    else:
        db.execute(
            "UPDATE launches SET status = 'failed', error = ?, updated_at = ? WHERE id = ?",
            (error or "unknown error", now(), launch_id),
        )
    db.commit()
    return get_launch(db, launch_id)


def expire_launch(db: sqlite3.Connection, launch_id: int) -> bool:
    """Expire a launch that no worker took, so a late worker does not start it."""
    took = db.execute(
        "UPDATE launches SET status = 'expired', updated_at = ? WHERE id = ? AND status = 'pending'",
        (now(), launch_id),
    ).rowcount
    db.commit()
    return bool(took)


def fetch_report(db: sqlite3.Connection, report_id: int) -> sqlite3.Row:
    row = db.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
    if row is None:
        raise ReportError(f"no report #{report_id}", 404)
    return row


def report_dict(row: sqlite3.Row) -> dict:
    out = {k: row[k] for k in row.keys() if k not in ("title_key", "machine_pairs")}
    out["tags"] = json.loads(out["tags"])
    if "agents" in out:
        out["agents"] = sorted(set(out["agents"].split(","))) if out["agents"] else []
    if "machine_pairs" in row.keys():
        platforms: dict[str, str | None] = {}
        for pair in (row["machine_pairs"] or "").split(","):
            if not pair:
                continue
            machine, _, platform = pair.rpartition("|")
            platforms[machine] = platforms.get(machine) or platform or None
        out["machines"] = sorted(platforms)
        out["machine_platforms"] = platforms
    return out


def title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def redact(value: str) -> str:
    value = BEARER.sub("Bearer [REDACTED]", value)
    return SENSITIVE.sub(lambda m: m.group(1) + m.group(2) + "[REDACTED]", value)


def now() -> str:
    return (
        dt.datetime.now(dt.timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
