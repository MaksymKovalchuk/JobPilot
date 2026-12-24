"""Manage one macOS user LaunchAgent, without token files or shell interpolation."""

import os
import plistlib
import re
import subprocess
import tempfile
from pathlib import Path

from .app import ROOT
from .i18n import tr
from .queue import flag

LABEL = "local.jobpilot.agent"
DOMAIN = f"gui/{os.getuid()}"
TARGET = f"{DOMAIN}/{LABEL}"


def spec(root, user):
    paths = [
        user / ".local/bin",
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
    ]
    return {
        "Label": LABEL,
        "ProgramArguments": [str(root / "pilot"), "run"],
        "WorkingDirectory": str(root),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 20,
        "ExitTimeOut": 75,
        "EnvironmentVariables": {"PATH": os.pathsep.join(map(str, paths)), "JOBPILOT_AGENT": "1"},
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
    }


def launch(*args, check=True):
    return subprocess.run(
        ["/bin/launchctl", *args], capture_output=True, text=True, check=check, timeout=90
    )


def manage(action, home):
    folder = Path.home() / "Library/LaunchAgents"
    path = folder / (LABEL + ".plist")
    if path.is_symlink():
        raise ValueError("symlink")
    active = launch("print", TARGET, check=False)
    if action == "service-status":
        pid = re.search(r"(?m)^\s*pid = (\d+)$", active.stdout)
        if not pid:
            return (
                tr("service.service_not_loaded")
                if active.returncode
                else tr("service.service_awaiting_launch")
            )
        ready = flag(home, "telegram_ready") == pid[1]
        return f"JobPilot · PID {pid[1]} · " + (
            tr("service.telegram_connected_on_startup")
            if ready
            else tr("service.startup_unconfirmed")
        )
    config = spec(ROOT, Path.home())
    if path.exists():
        old = plistlib.loads(path.read_bytes())
        if old.get("Label") != LABEL or old.get("ProgramArguments") != config["ProgramArguments"]:
            raise ValueError("different agent")
    elif not active.returncode:
        raise ValueError("different agent")
    if action == "service-off":
        if not active.returncode:
            launch("bootout", TARGET)
        path.unlink(missing_ok=True)
        return tr("service.autostart_disabled")
    if action != "service-on" or not flag(home, "owner"):
        raise ValueError("setup required")
    if not active.returncode:
        return manage("service-status", home)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
        plistlib.dump(config, f)
    os.replace(f.name, path)
    launch("bootstrap", DOMAIN, str(path))
    return tr("service.service_loaded_check_pilot_service_status")
