"""agent-report: a log of environment problems that agents hit while they work.

  agent-report add --title T --detail D [--severity S] [--workaround W] [--tag X]
  agent-report list [--all | --closed] [--repo R] [--json]
  agent-report show ID [--json]
  agent-report close ID [--note N]
  agent-report reopen ID
  agent-report prompt ID [--mode fix|investigate]
  agent-report launch ID [--mode fix|investigate] [--provider P --model M]
  agent-report serve [--port 8765] [--open]
  agent-report worker [--once]
  agent-report sync
  agent-report hub init [--host NAME] | token | join URL | leave | status
  agent-report service install [--dry-run] | uninstall | status

Reports live in one SQLite file, $AGENT_REPORT_DB or
~/.local/share/agent-reports/reports.db. A second `add` with the same title in
the same repo while the first is open counts as another sighting, not a new
report. On a machine that joined a hub, every command reads and writes the
hub's reports, and `add` queues a report here when the hub is down.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

from . import agent, hub, service, store
from .config import (
    config_path,
    db_path,
    load_config,
    machine_name,
    platform_name,
    save_config,
)
from .server import DEFAULT_PORT, serve
from .store import SEVERITIES, ReportError

# Checked in order: T3 Code runs the other harnesses, so its own marker says nothing
# about which agent made the call.
AGENT_MARKERS = (
    ("claude-code", "CLAUDECODE"),
    ("codex", "CODEX_THREAD_ID"),
    ("codex", "CODEX_SANDBOX"),
    ("opencode", "OPENCODE"),
    ("antigravity", "ANTIGRAVITY_AGENT"),
    ("cursor", "CURSOR_AGENT"),
)
SESSION_VARS = ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "T3CODE_THREAD_ID")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config = load_config()
    db = store.connect(db_path())
    try:
        return args.run(db, config, args)
    except ReportError as err:
        print(f"agent-report: {err}", file=sys.stderr)
        return 1
    finally:
        db.close()


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="agent-report", description=(__doc__ or "").split("\n\n")[0]
    )
    sub = parser.add_subparsers(required=True, metavar="command")

    add = sub.add_parser(
        "add", help="report a problem, or add a sighting to an open one"
    )
    add.add_argument("--title", required=True, help="one line that names the problem")
    add.add_argument(
        "--detail", required=True, help="what you did, what happened, the error text"
    )
    add.add_argument("--severity", choices=SEVERITIES, default="medium")
    add.add_argument("--workaround", help="what you did to get past it, if anything")
    add.add_argument(
        "--tag", action="append", default=[], help="repeatable, e.g. --tag mise"
    )
    add.add_argument("--repo", help="default: the git repo of the current directory")
    add.add_argument("--agent", help="default: detected from the environment")
    add.set_defaults(run=cmd_add)

    ls = sub.add_parser("list", help="list open reports, most sighted first")
    state = ls.add_mutually_exclusive_group()
    state.add_argument("--all", action="store_true", help="open and closed")
    state.add_argument("--closed", action="store_true", help="closed only")
    ls.add_argument("--repo", help="only this repo name")
    ls.add_argument("--json", action="store_true")
    ls.set_defaults(run=cmd_list)

    show = sub.add_parser("show", help="one report with every sighting")
    show.add_argument("id", type=int)
    show.add_argument("--json", action="store_true")
    show.set_defaults(run=cmd_show)

    close = sub.add_parser("close", help="mark a report fixed or not worth fixing")
    close.add_argument("id", type=int)
    close.add_argument("--note", help="what fixed it, or why it stays")
    close.set_defaults(run=cmd_close)

    reopen = sub.add_parser("reopen", help="open a closed report again")
    reopen.add_argument("id", type=int)
    reopen.set_defaults(run=cmd_reopen)

    prompt = sub.add_parser("prompt", help="print the prompt a fix agent here gets")
    prompt.add_argument("id", type=int)
    prompt.add_argument("--mode", choices=agent.MODES, default="fix")
    prompt.set_defaults(run=cmd_prompt)

    launch = sub.add_parser("launch", help="start a T3 Code thread on a report, here")
    launch.add_argument("id", type=int)
    launch.add_argument("--mode", choices=agent.MODES, default="fix")
    launch.add_argument("--provider", default=agent.MODELS[0]["provider"])
    launch.add_argument("--model", default=agent.MODELS[0]["model"])
    launch.set_defaults(run=cmd_launch)

    srv = sub.add_parser("serve", help="run the dashboard on 127.0.0.1")
    srv.add_argument("--port", type=int, default=DEFAULT_PORT)
    srv.add_argument("--open", action="store_true", help="open it in the browser")
    srv.set_defaults(run=cmd_serve)

    worker = sub.add_parser(
        "worker", help="send reports to the hub and run its launches"
    )
    worker.add_argument("--once", action="store_true", help="one pass, then exit")
    worker.set_defaults(run=cmd_worker)

    sync = sub.add_parser("sync", help="send reports queued while the hub was down")
    sync.set_defaults(run=cmd_sync)

    hub_cmd = sub.add_parser("hub", help="make this machine a hub, or join one")
    hub_sub = hub_cmd.add_subparsers(required=True, metavar="action")
    init = hub_sub.add_parser("init", help="make this machine the hub")
    init.add_argument(
        "--host",
        action="append",
        default=[],
        help="a host name the dashboard is served under, e.g. a tailnet name",
    )
    init.set_defaults(run=cmd_hub_init)
    token = hub_sub.add_parser(
        "token", help="print the hub token, to pipe into `hub join`"
    )
    token.set_defaults(run=cmd_hub_token)
    join = hub_sub.add_parser("join", help="send this machine's reports to a hub")
    join.add_argument(
        "url", help="the hub's address, e.g. https://ai-master.example.ts.net:8443"
    )
    join.set_defaults(run=cmd_hub_join)
    leave = hub_sub.add_parser("leave", help="stop using the hub; keep reports here")
    leave.set_defaults(run=cmd_hub_leave)
    hub_status = hub_sub.add_parser("status", help="role, hub, and queued reports")
    hub_status.set_defaults(run=cmd_hub_status)

    svc = sub.add_parser("service", help="keep agent-report running for this role")
    svc_sub = svc.add_subparsers(required=True, metavar="action")
    install = svc_sub.add_parser("install", help="install or update the services")
    install.add_argument("--dry-run", action="store_true")
    install.set_defaults(run=cmd_service_install)
    uninstall = svc_sub.add_parser("uninstall", help="remove the services")
    uninstall.add_argument("--dry-run", action="store_true")
    uninstall.set_defaults(run=cmd_service_uninstall)
    svc_status = svc_sub.add_parser("status", help="show what runs")
    svc_status.set_defaults(run=cmd_service_status)

    return parser.parse_args(argv)


# Reports.


def cmd_add(db, config: dict, args: argparse.Namespace) -> int:
    sighting = store.new_sighting(
        title=args.title,
        detail=args.detail,
        repo=args.repo or current_repo(),
        severity=args.severity,
        workaround=args.workaround,
        tags=args.tag,
        agent=args.agent or detect_agent(),
        machine=machine_name(config),
        platform=platform_name(),
        session=detect_session(),
        cwd=os.getcwd(),
    )
    if not is_client(config):
        print_filed(store.record_sighting(db, sighting))
        return 0
    hub.queue(db, sighting)
    try:
        results = hub.flush(db, hub.client_for(config))
    except ReportError as err:
        print(
            f"queued for the hub, which did not answer ({err}); the worker will send it"
        )
        return 0
    [mine] = [r for r in results if r["uid"] == sighting["uid"]] or [None]
    if mine:
        print_filed(mine)
    else:
        print("queued for the hub; the worker will send it")
    return 0


def cmd_list(db, config: dict, args: argparse.Namespace) -> int:
    status = "all" if args.all else "closed" if args.closed else "open"
    if is_client(config):
        reports = hub.client_for(config).get(f"/api/reports?status={status}")["reports"]
        reports = [r for r in reports if not args.repo or r["repo"] == args.repo]
    else:
        reports = store.list_reports(db, status, args.repo)
    if args.json:
        print(json.dumps(reports, indent=2))
        return 0
    if not reports:
        print("no reports")
        return 0
    for r in reports:
        fix = "workaround" if r["workaround"] else "no workaround"
        print(
            f"#{r['id']:<4} {r['severity']:<6} x{r['sightings']:<3}"
            f" {r['repo'] or '-':<24} {r['title']}"
        )
        where = ",".join(r["machines"])
        print(
            f"      {r['status']}, {fix}, {','.join(r['agents'])} on {where},"
            f" last {r['last_seen'][:10]}"
        )
    return 0


def cmd_show(db, config: dict, args: argparse.Namespace) -> int:
    report = fetch(db, config, args.id)
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"#{report['id']} {report['title']}")
    print(
        f"repo: {report['repo'] or '-'}   severity: {report['severity']}"
        f"   status: {report['status']}"
    )
    print(f"tags: {', '.join(report['tags']) or '-'}")
    print(f"\n{report['detail']}")
    if report["workaround"]:
        print(f"\nworkaround: {report['workaround']}")
    if report["close_note"]:
        print(f"\nclosed: {report['close_note']}")
    print(f"\nsightings ({report['sightings']}):")
    for s in report["sightings_list"]:
        print(f"  {s['seen_at'][:16]}  {s['agent']} on {s['machine']}  {s['cwd']}")
    for t in report["threads"]:
        where = f" on {t['machine']}" if t.get("machine") else ""
        print(
            f"\nthread ({t['mode']}, {t['model']}{where}): {t['link'] or t['thread_id']}"
        )
    return 0


def cmd_close(db, config: dict, args: argparse.Namespace) -> int:
    if is_client(config):
        hub.client_for(config).post(
            f"/api/reports/{args.id}/close", {"note": args.note}
        )
    else:
        store.close_report(db, args.id, args.note)
    print(f"closed report #{args.id}")
    return 0


def cmd_reopen(db, config: dict, args: argparse.Namespace) -> int:
    if is_client(config):
        hub.client_for(config).post(f"/api/reports/{args.id}/reopen", {})
    else:
        store.reopen_report(db, args.id)
    print(f"reopened report #{args.id}")
    return 0


def cmd_prompt(db, config: dict, args: argparse.Namespace) -> int:
    report = fetch(db, config, args.id)
    print(agent.build_prompt(report, args.mode, here_or_last(report, config))["prompt"])
    return 0


def cmd_launch(db, config: dict, args: argparse.Namespace) -> int:
    report = fetch(db, config, args.id)
    machine = machine_name(config)
    thread = agent.start_thread(report, args.mode, args.provider, args.model, machine)
    if is_client(config):
        hub.client_for(config).post(
            f"/api/reports/{args.id}/threads", {"thread": thread}
        )
    else:
        store.record_thread(db, args.id, thread)
    print(f"started {thread['mode']} thread {thread['thread_id']} on {machine}")
    if thread["link"]:
        print(thread["link"])
    return 0


# Running.


def cmd_serve(db, config: dict, args: argparse.Namespace) -> int:
    if is_client(config):
        raise ReportError(
            f"this machine sends reports to {config['hub']}; open that dashboard"
        )
    db.close()
    return serve(config, args.port, args.open)


def cmd_worker(db, config: dict, args: argparse.Namespace) -> int:
    if not is_client(config):
        raise ReportError("the worker runs only on a machine that joined a hub")
    return hub.run_worker(db, config, once=args.once)


def cmd_sync(db, config: dict, args: argparse.Namespace) -> int:
    client = hub.client_for(config)
    sent = 0
    while batch := hub.flush(db, client):
        sent += len(batch)
    print(f"sent {sent} queued sighting(s) to {client.url}")
    return 0


# Hub membership.


def cmd_hub_init(db, config: dict, args: argparse.Namespace) -> int:
    if is_client(config):
        raise ReportError(
            "this machine is a client; run `agent-report hub leave` first"
        )
    config["role"] = "hub"
    config.setdefault("token", secrets.token_urlsafe(32))
    config["allowed_hosts"] = sorted(
        set(config.get("allowed_hosts", [])) | set(args.host)
    )
    save_config(config)
    print(
        f"this machine ({machine_name(config)}) is the hub; config in {config_path()}"
    )
    print(
        "serves under: 127.0.0.1, localhost"
        + "".join(f", {h}" for h in config["allowed_hosts"])
    )
    print("next: `agent-report service install`, then on each other machine:")
    print(
        "  <get the token here with `agent-report hub token`> | agent-report hub join URL"
    )
    return 0


def cmd_hub_token(db, config: dict, args: argparse.Namespace) -> int:
    if config.get("role") != "hub":
        raise ReportError("this machine is not a hub")
    print(config["token"])
    return 0


def cmd_hub_join(db, config: dict, args: argparse.Namespace) -> int:
    if config.get("role") == "hub":
        raise ReportError("this machine is the hub")
    if sys.stdin.isatty():
        token = getpass.getpass("hub token: ").strip()
    else:
        token = sys.stdin.readline().strip()
    if not token:
        raise ReportError(
            "no token: pipe it in from `agent-report hub token` on the hub"
        )
    client = hub.HubClient(args.url, token)
    answer = client.get("/api/machines")
    config.update(role="client", hub=client.url, token=token)
    save_config(config)
    adopted = hub.adopt_local_reports(db)
    sent = 0
    while batch := hub.flush(db, client):
        sent += len(batch)
    print(f"joined the hub on {answer['self']} at {client.url}")
    print(f"sent {sent} of {adopted} open sighting(s) already on this machine")
    print("next: `agent-report service install` to run the worker")
    return 0


def cmd_hub_leave(db, config: dict, args: argparse.Namespace) -> int:
    for key in ("hub", "token", "allowed_hosts"):
        config.pop(key, None)
    config["role"] = "local"
    save_config(config)
    print("this machine keeps its reports here now; run `agent-report service install`")
    return 0


def cmd_hub_status(db, config: dict, args: argparse.Namespace) -> int:
    role = config.get("role", "local")
    print(f"machine: {machine_name(config)} ({platform_name()})")
    print(f"role: {role}")
    if role == "hub":
        print(
            "serves under: 127.0.0.1, localhost"
            + "".join(f", {h}" for h in config.get("allowed_hosts", []))
        )
    if role == "client":
        queued = db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]
        print(f"hub: {config['hub']}")
        print(f"queued here: {queued}")
        try:
            hub.client_for(config).get("/api/machines")
            print("hub answers: yes")
        except ReportError as err:
            print(f"hub answers: no ({err})")
    return 0


# Services.


def cmd_service_install(db, config: dict, args: argparse.Namespace) -> int:
    for line in service.install(config.get("role", "local"), program(), args.dry_run):
        print(line)
    return 0


def cmd_service_uninstall(db, config: dict, args: argparse.Namespace) -> int:
    for line in service.uninstall(args.dry_run) or ["nothing installed"]:
        print(line)
    return 0


def cmd_service_status(db, config: dict, args: argparse.Namespace) -> int:
    print(f"role: {config.get('role', 'local')}")
    for line in service.status():
        print(line)
    return 0


# Helpers.


def is_client(config: dict) -> bool:
    return config.get("role") == "client"


def fetch(db, config: dict, report_id: int) -> dict:
    if is_client(config):
        return hub.client_for(config).get(f"/api/reports/{report_id}")
    return store.report_detail(db, report_id)


def here_or_last(report: dict, config: dict) -> str:
    here = machine_name(config)
    if any(s["machine"] == here for s in report["sightings_list"]):
        return here
    return agent.default_machine(report)


def print_filed(result: dict) -> None:
    if result["status"] == "filed":
        print(f"filed report #{result['report_id']}: {result['title']}")
    elif result["status"] == "sighting":
        print(
            f"added sighting {result['sightings']} to report #{result['report_id']}:"
            f" {result['title']}"
        )
    else:
        print(f"already recorded in report #{result['report_id']}")


def program() -> Path:
    linked = Path.home() / ".local" / "bin" / "agent-report"
    return linked if linked.exists() else Path(sys.argv[0]).absolute()


def current_repo() -> str | None:
    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return Path(top).name or None


def detect_agent() -> str:
    for name, var in AGENT_MARKERS:
        if os.environ.get(var):
            return name
    return os.environ.get("AGENT_REPORT_AGENT", "unknown")


def detect_session() -> str | None:
    for var in SESSION_VARS:
        if os.environ.get(var):
            return f"{var}={os.environ[var]}"
    return None
