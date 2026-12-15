"""Where this machine keeps its data, which role it plays, and what it is called.

A machine plays one of three roles, kept in ~/.config/agent-report/config.json:

  local   the default: reports stay in this machine's database and it serves
          its own dashboard
  hub     the same, but other machines send reports here, and the dashboard
          launches agent threads on them
  client  reports go to the hub; a worker sends them and runs the agent
          threads the hub asks this machine to start
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import sys

ROLES = ("local", "hub", "client")


def config_path() -> Path:
    override = os.environ.get("AGENT_REPORT_CONFIG")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "agent-report" / "config.json"


def db_path() -> Path:
    override = os.environ.get("AGENT_REPORT_DB")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".local" / "share" / "agent-reports" / "reports.db"


def load_config() -> dict:
    try:
        config = json.loads(config_path().read_text())
    except FileNotFoundError:
        return {"role": "local"}
    config.setdefault("role", "local")
    return config


def save_config(config: dict) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # The file holds the hub token, so it is created unreadable by others.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(config, handle, indent=2)
        handle.write("\n")
    os.chmod(path, 0o600)


def machine_name(config: dict | None = None) -> str:
    override = os.environ.get("AGENT_REPORT_MACHINE") or (config or {}).get("machine")
    return override or socket.gethostname().split(".")[0]


def platform_name() -> str:
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("win"):
        return "windows"
    if os.environ.get("WSL_DISTRO_NAME"):
        return "wsl"
    try:
        if "microsoft" in Path("/proc/version").read_text().lower():
            return "wsl"
    except OSError:
        pass
    return "linux"
