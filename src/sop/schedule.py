"""Run `sop push` every hour: a launchd job on macOS, a crontab line on Linux.

`sop schedule` sets it up for the folder it runs from, `sop check` reports it,
and `sop schedule --remove` takes it away. A computer user has one schedule,
so setting it up again moves it rather than adding a second one.
"""

from __future__ import annotations

import os
import platform
import plistlib
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from sop.config import ConfigError

LABEL = "com.automattic.stats-on-paper"
MARKER = "# stats-on-paper"
MINUTE = 17
# macOS keeps scheduled jobs out of these folders without telling anyone.
PROTECTED_FOLDERS = ("Desktop", "Documents", "Downloads")
ANOTHER_WAY = (
    "`sop schedule` works on macOS, and on Linux with cron. Here, run "
    "`sop push` every hour another way."
)
TODO = "Not set up. Run `uv run sop schedule` in this folder."

Run = Callable[[Sequence[str], str | None], subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class Host:
    """The computer a schedule goes on, and how to run its commands."""

    system: str
    home: Path
    uid: int
    run: Run


@dataclass(frozen=True)
class ScheduleState:
    """Whether this folder's hourly push is set up, in words `sop check` shows."""

    supported: bool
    installed: bool
    detail: str


def this_host() -> Host:
    uid = os.getuid() if hasattr(os, "getuid") else -1
    return Host(system=platform.system(), home=Path.home(), uid=uid, run=_run)


def _run(args: Sequence[str], stdin: str | None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(args),
        input=stdin,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def program(checkout: Path) -> Path:
    return checkout / ".venv" / "bin" / "sop"


def launch_agent(checkout: Path) -> bytes:
    """The launchd job: `sop push` at 17 minutes past each hour, into push.log.

    Unlike cron, launchd runs a calendar job the Mac slept through as soon as
    it wakes (`man launchd.plist`). RunAtLoad stays off, as launchd asks.
    """

    log = str(checkout / "push.log")
    return plistlib.dumps(
        {
            "Label": LABEL,
            "ProgramArguments": [str(program(checkout)), "push", "--wait-for-network"],
            "WorkingDirectory": str(checkout),
            "StartCalendarInterval": {"Minute": MINUTE},
            "StandardOutPath": log,
            "StandardErrorPath": log,
        }
    )


def cron_line(checkout: Path) -> str:
    return (
        f"{MINUTE} * * * * '{program(checkout)}' push --wait-for-network "
        f">> '{checkout / 'push.log'}' 2>&1 {MARKER}"
    )


def install(checkout: Path, host: Host) -> str:
    """Set up the hourly push for `checkout`, replacing any earlier one."""

    _require_folder(checkout, host)
    if host.system == "Darwin":
        agent = _agent_path(host)
        agent.parent.mkdir(parents=True, exist_ok=True)
        agent.write_bytes(launch_agent(checkout))
        # Loading a label that is already loaded fails, so the old one goes.
        host.run(["launchctl", "bootout", _service(host)], None)
        loaded = host.run(
            ["launchctl", "bootstrap", f"gui/{host.uid}", str(agent)], None
        )
        if loaded.returncode != 0:
            raise ConfigError(
                f"launchctl could not load {agent}: {loaded.stderr.strip()}"
            )
        when = "If the Mac is asleep then, it sends one as soon as it wakes."
    elif host.system == "Linux":
        crontab = _crontab(host)
        if crontab is None:
            raise ConfigError(ANOTHER_WAY)
        kept = [line for line in crontab.splitlines() if MARKER not in line]
        _write_crontab(host, [*kept, cron_line(checkout)])
        when = "It runs while this computer is on."
    else:
        raise ConfigError(ANOTHER_WAY)
    return (
        f"Scheduled `sop push` for {MINUTE} minutes past every hour, from "
        f"{checkout}. {when} Each run adds a line to {checkout / 'push.log'}. "
        "To stop it, run `uv run sop schedule --remove`."
    )


def remove(host: Host) -> str:
    """Take the hourly push away, from whichever folder it ran."""

    if host.system == "Darwin":
        agent = _agent_path(host)
        if not agent.exists():
            return "No hourly schedule was set up."
        host.run(["launchctl", "bootout", _service(host)], None)
        agent.unlink()
        return f"Removed the hourly schedule, {agent}."
    crontab = _crontab(host) if host.system == "Linux" else None
    if not crontab or MARKER not in crontab:
        return "No hourly schedule was set up."
    _write_crontab(host, [line for line in crontab.splitlines() if MARKER not in line])
    return "Removed the hourly schedule from your crontab."


def state(checkout: Path, host: Host) -> ScheduleState:
    """Whether the hourly push runs from `checkout`, and if not, what to do."""

    if host.system == "Darwin":
        agent = _agent_path(host)
        if not agent.exists():
            return ScheduleState(True, False, TODO)
        folder = plistlib.loads(agent.read_bytes()).get("WorkingDirectory")
        if folder != str(checkout):
            return ScheduleState(
                True,
                False,
                f"The schedule pushes from {folder}, not this folder. Run "
                "`uv run sop schedule` here to move it.",
            )
        if host.run(["launchctl", "print", _service(host)], None).returncode != 0:
            return ScheduleState(
                True,
                False,
                "The launchd job is set up but not loaded. Run `uv run sop "
                "schedule` again, and check that it may run in the background "
                "in System Settings → General → Login Items & Extensions.",
            )
        return ScheduleState(
            True,
            True,
            f"launchd runs `sop push` at {MINUTE} minutes past every hour, and "
            "once the Mac wakes if it slept through one",
        )
    crontab = _crontab(host) if host.system == "Linux" else None
    if crontab is None:
        return ScheduleState(False, False, ANOTHER_WAY)
    pushes = [line for line in crontab.splitlines() if MARKER in line]
    if not pushes:
        return ScheduleState(True, False, TODO)
    if f"'{program(checkout)}'" not in pushes[0]:
        return ScheduleState(
            True,
            False,
            "Your crontab pushes from another folder. Run `uv run sop schedule` "
            "here to move it.",
        )
    return ScheduleState(
        True, True, f"cron runs `sop push` at {MINUTE} minutes past every hour"
    )


def _require_folder(checkout: Path, host: Host) -> None:
    if not program(checkout).exists():
        raise ConfigError(
            f"There is no .venv/bin/sop in {checkout}. Run `uv run sop schedule` "
            "from the stats-on-paper folder, after `uv sync --locked`."
        )
    if host.system == "Darwin":
        for name in PROTECTED_FOLDERS:
            if checkout.is_relative_to(host.home / name):
                raise ConfigError(
                    f"macOS does not let scheduled jobs read {name}, so this one "
                    "would fail without telling you. Move the stats-on-paper "
                    "folder to your home folder, run `uv sync --locked` in it, "
                    "then run `uv run sop schedule` there."
                )
    if host.system == "Linux" and any(mark in str(checkout) for mark in "'%"):
        raise ConfigError(
            "cron cannot run from a folder whose path has an apostrophe (') or a "
            "percent sign (%). Move the folder, then run `uv run sop schedule` "
            "there."
        )


def _agent_path(host: Host) -> Path:
    return host.home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _service(host: Host) -> str:
    return f"gui/{host.uid}/{LABEL}"


def _crontab(host: Host) -> str | None:
    """The user's crontab: empty when there is none, None without `crontab`."""

    try:
        listed = host.run(["crontab", "-l"], None)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return listed.stdout if listed.returncode == 0 else ""


def _write_crontab(host: Host, lines: list[str]) -> None:
    written = host.run(["crontab", "-"], "".join(f"{line}\n" for line in lines))
    if written.returncode != 0:
        raise ConfigError(f"crontab refused the change: {written.stderr.strip()}")
