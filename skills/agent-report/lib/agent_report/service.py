"""Keep agent-report running: a launchd agent on macOS, a systemd user unit on Linux.

The role decides what runs. local and hub run `serve`; client runs `worker`.
Units that the role does not need are removed, so a change of role is one
`agent-report service install`.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

from .store import ReportError

UNITS_BY_ROLE = {"local": ("serve",), "hub": ("serve",), "client": ("worker",)}
ALL_UNITS = ("serve", "worker")


def install(role: str, program: Path, dry_run: bool = False) -> list[str]:
    manager = _manager()
    wanted = UNITS_BY_ROLE[role]
    actions = []
    for name in ALL_UNITS:
        if name in wanted:
            actions += manager.ensure(name, program, dry_run)
        else:
            actions += manager.remove(name, dry_run)
    return actions


def uninstall(dry_run: bool = False) -> list[str]:
    manager = _manager()
    return [action for name in ALL_UNITS for action in manager.remove(name, dry_run)]


def status() -> list[str]:
    manager = _manager()
    return [f"{name}: {manager.state(name)}" for name in ALL_UNITS]


def _manager() -> "Launchd | Systemd":
    if sys.platform == "darwin":
        return Launchd()
    if shutil.which("systemctl"):
        return Systemd()
    raise ReportError("no launchd or systemd here; run `agent-report serve` yourself")


def _path_env() -> str:
    home = Path.home()
    return ":".join(
        [
            f"{home}/.local/bin",
            f"{home}/.local/share/mise/shims",
            f"{home}/.t3/bin",
            "/opt/homebrew/bin",
            "/usr/local/bin",
            "/usr/bin",
            "/bin",
            "/usr/sbin",
            "/sbin",
        ]
    )


def _run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    done = subprocess.run(cmd, capture_output=True, text=True)
    if check and done.returncode != 0:
        raise ReportError(
            f"{' '.join(cmd)} failed: {(done.stderr or done.stdout).strip()}"
        )
    return done


def _write(path: Path, text: str, dry_run: bool) -> bool:
    """Write the file if its text changed. Returns whether it changed."""
    if path.is_file() and not path.is_symlink() and path.read_text() == text:
        return False
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            path.unlink()
        path.write_text(text)
    return True


class Launchd:
    def label(self, name: str) -> str:
        return f"com.agent-report.{name}"

    def plist(self, name: str) -> Path:
        return Path.home() / "Library" / "LaunchAgents" / f"{self.label(name)}.plist"

    def target(self, name: str) -> str:
        return f"gui/{os.getuid()}/{self.label(name)}"

    def loaded(self, name: str) -> bool:
        return (
            _run(["launchctl", "print", self.target(name)], check=False).returncode == 0
        )

    def ensure(self, name: str, program: Path, dry_run: bool) -> list[str]:
        log = Path.home() / "Library" / "Logs" / f"agent-report-{name}.log"
        # launchd expands neither ~ nor variables, so the paths are written out.
        command = f'export PATH="{_path_env()}"; exec "{program}" {name} >>"{log}" 2>&1'
        text = PLIST.format(label=self.label(name), command=_xml(command))
        changed = _write(self.plist(name), text, dry_run)
        loaded = self.loaded(name)
        if not changed and loaded:
            return [f"· {self.label(name)} running"]
        if dry_run:
            return [f"would {'update' if loaded else 'load'} {self.label(name)}"]
        if loaded:
            _run(["launchctl", "bootout", self.target(name)], check=False)
        _run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(self.plist(name))])
        return [f"+ {'updated' if loaded else 'loaded'} {self.label(name)}"]

    def remove(self, name: str, dry_run: bool) -> list[str]:
        if not self.plist(name).exists() and not self.loaded(name):
            return []
        if dry_run:
            return [f"would remove {self.label(name)}"]
        _run(["launchctl", "bootout", self.target(name)], check=False)
        self.plist(name).unlink(missing_ok=True)
        return [f"- removed {self.label(name)}"]

    def state(self, name: str) -> str:
        if not self.loaded(name):
            return "not loaded"
        out = _run(["launchctl", "print", self.target(name)]).stdout
        for line in out.splitlines():
            if line.strip().startswith("state ="):
                return line.strip().removeprefix("state = ")
        return "loaded"


class Systemd:
    def unit(self, name: str) -> str:
        return f"agent-report-{name}.service"

    def path(self, name: str) -> Path:
        return Path.home() / ".config" / "systemd" / "user" / self.unit(name)

    def ctl(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return _run(["systemctl", "--user", *args], check=check)

    def ensure(self, name: str, program: Path, dry_run: bool) -> list[str]:
        text = UNIT.format(name=name, path=_path_env(), program=program)
        changed = _write(self.path(name), text, dry_run)
        active = self.ctl("is-active", self.unit(name), check=False).returncode == 0
        if not changed and active:
            return [f"· {self.unit(name)} running"]
        if dry_run:
            return [f"would {'update' if active else 'start'} {self.unit(name)}"]
        self.ctl("daemon-reload")
        self.ctl("enable", self.unit(name))
        self.ctl("restart", self.unit(name))
        return [f"+ {'updated' if active else 'started'} {self.unit(name)}"]

    def remove(self, name: str, dry_run: bool) -> list[str]:
        if not self.path(name).exists():
            return []
        if dry_run:
            return [f"would remove {self.unit(name)}"]
        self.ctl("disable", "--now", self.unit(name), check=False)
        self.path(name).unlink()
        self.ctl("daemon-reload")
        return [f"- removed {self.unit(name)}"]

    def state(self, name: str) -> str:
        if not self.path(name).exists():
            return "not installed"
        return self.ctl("is-active", self.unit(name), check=False).stdout.strip()


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


PLIST = """\
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<!-- Written by `agent-report service install`; edits are overwritten. -->
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>{label}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/sh</string>
    <string>-c</string>
    <string>{command}</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>10</integer>
</dict>
</plist>
"""

UNIT = """\
# Written by `agent-report service install`; edits are overwritten.
[Unit]
Description=agent-report {name}
After=network-online.target

[Service]
Environment=PATH={path}
ExecStart={program} {name}
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
"""
