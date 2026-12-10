"""Run `sop push` every few hours from one folder: a launchd job on macOS, a
crontab line on Linux. Setting it up again moves it rather than adding one."""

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
# Each divides the day, so the pushes fall at the same times every day.
EVERY_HOURS = (1, 2, 3, 4, 6, 12)
DEFAULT_EVERY = 3
# macOS keeps scheduled jobs out of these folders without telling anyone.
PROTECTED_FOLDERS = ("Desktop", "Documents", "Downloads")
ANOTHER_WAY = (
    "`sop schedule` works on macOS, and on Linux with cron. Here, run "
    "`sop push` every few hours another way."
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
    """Whether this folder's scheduled push is set up, in words `sop check` shows."""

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


def launch_agent(checkout: Path, every: int = DEFAULT_EVERY) -> bytes:
    """The launchd job: `sop push` at 17 minutes past every `every`th hour,
    into push.log.

    Unlike cron, launchd runs a calendar job the Mac slept through as soon as
    it wakes (`man launchd.plist`). RunAtLoad stays off, as launchd asks.
    """

    log = str(checkout / "push.log")
    interval: dict[str, int] | list[dict[str, int]] = {"Minute": MINUTE}
    if every != 1:
        interval = [{"Hour": hour, "Minute": MINUTE} for hour in _hours(every)]
    return plistlib.dumps(
        {
            "Label": LABEL,
            "ProgramArguments": [str(program(checkout)), "push", "--wait-for-network"],
            "WorkingDirectory": str(checkout),
            "StartCalendarInterval": interval,
            "StandardOutPath": log,
            "StandardErrorPath": log,
        }
    )


def cron_line(checkout: Path, every: int = DEFAULT_EVERY) -> str:
    hours = "*" if every == 1 else f"*/{every}"
    return (
        f"{MINUTE} {hours} * * * '{program(checkout)}' push --wait-for-network "
        f">> '{checkout / 'push.log'}' 2>&1 {MARKER}"
    )


def install(checkout: Path, host: Host, *, every: int = DEFAULT_EVERY) -> str:
    """Push every `every` hours from `checkout`, replacing any earlier schedule."""

    _require_folder(checkout, host)
    if host.system == "Darwin":
        agent = _agent_path(host)
        agent.parent.mkdir(parents=True, exist_ok=True)
        agent.write_bytes(launch_agent(checkout, every))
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
        kept = [line for line in _lines(crontab) if not _ours(line)]
        _write_crontab(host, [*kept, cron_line(checkout, every)])
        when = "It runs while this computer is on."
    else:
        raise ConfigError(ANOTHER_WAY)
    return (
        f"Scheduled `sop push` {_cadence(every)}, from {checkout}. {when} Each "
        f"run adds a line to {checkout / 'push.log'}. To stop it, run "
        "`uv run sop schedule --remove`."
    )


def remove(host: Host) -> str:
    """Take the schedule away, from whichever folder it ran."""

    if host.system == "Darwin":
        agent = _agent_path(host)
        if not agent.exists():
            return "No schedule was set up."
        host.run(["launchctl", "bootout", _service(host)], None)
        agent.unlink()
        return f"Removed the schedule, {agent}."
    crontab = _crontab(host) if host.system == "Linux" else None
    lines = _lines(crontab or "")
    if not any(_ours(line) for line in lines):
        return "No schedule was set up."
    _write_crontab(host, [line for line in lines if not _ours(line)])
    return "Removed the schedule from your crontab."


def state(checkout: Path, host: Host) -> ScheduleState:
    """Whether the scheduled push runs from `checkout`, and if not, what to do."""

    if host.system == "Darwin":
        agent = _agent_path(host)
        if not agent.exists():
            return ScheduleState(True, False, TODO)
        job = plistlib.loads(agent.read_bytes())
        folder = job.get("WorkingDirectory")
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
                "schedule` again, and check that `sop` is switched on in "
                "System Settings → General → Login Items & Extensions.",
            )
        times = job.get("StartCalendarInterval")
        every = 24 // len(times) if isinstance(times, list) and times else 1
        return ScheduleState(
            True,
            True,
            f"launchd runs `sop push` {_cadence(every)}, and once the Mac wakes "
            "if it slept through one",
        )
    try:
        crontab = _crontab(host) if host.system == "Linux" else None
    except ConfigError as error:
        return ScheduleState(True, False, str(error))
    if crontab is None:
        return ScheduleState(False, False, ANOTHER_WAY)
    pushes = [line for line in _lines(crontab) if _ours(line)]
    if not pushes:
        return ScheduleState(True, False, TODO)
    if f"'{program(checkout)}'" not in pushes[0]:
        return ScheduleState(
            True,
            False,
            "Your crontab pushes from another folder. Run `uv run sop schedule` "
            "here to move it.",
        )
    hours = pushes[0].split()[1]
    every = int(hours.removeprefix("*/")) if hours.startswith("*/") else 1
    return ScheduleState(True, True, f"cron runs `sop push` {_cadence(every)}")


def _hours(every: int) -> range:
    return range(0, 24, every)


def _cadence(every: int) -> str:
    """When the pushes fall, on this computer's clock, in words."""

    if every == 1:
        return f"at {MINUTE} minutes past every hour"
    times = [f"{hour:02d}:{MINUTE}" for hour in _hours(every)]
    if len(times) == 2:
        listed = " and ".join(times)
    elif len(times) <= 4:
        listed = f"{', '.join(times[:-1])}, and {times[-1]}"
    else:
        listed = f"{', '.join(times[:3])}, and so on"
    return f"every {every} hours, at {listed}"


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
    # A line break would end the cron line early and start a line of its own.
    if host.system == "Linux" and any(mark in str(checkout) for mark in "'%\n\r"):
        raise ConfigError(
            "cron cannot run from a folder whose path has an apostrophe ('), a "
            "percent sign (%), or a line break. Move the folder, then run "
            "`uv run sop schedule` there."
        )


def _agent_path(host: Host) -> Path:
    return host.home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _service(host: Host) -> str:
    return f"gui/{host.uid}/{LABEL}"


def _ours(line: str) -> bool:
    """A crontab line this module wrote: it runs `sop push` and has the marker."""

    return MARKER in line and "/.venv/bin/sop' push" in line


def _lines(crontab: str) -> list[str]:
    """A crontab's lines, split only where cron splits them: at a newline."""

    return crontab.removesuffix("\n").split("\n") if crontab else []


def _crontab(host: Host) -> str | None:
    """The user's crontab: empty when there is none, None without `crontab`.

    Only cron's own answer for someone without one means there are no jobs.
    Any other failure stops here, since writing back what was read would
    delete every job that could not be read.
    """

    try:
        listed = host.run(["crontab", "-l"], None)
    except FileNotFoundError:
        return None
    except subprocess.TimeoutExpired as error:
        raise ConfigError(
            "Could not read your crontab: `crontab -l` did not answer in "
            f"{error.timeout:g} seconds."
        ) from error
    if listed.returncode == 0:
        return listed.stdout
    said = listed.stderr.strip()
    # cronie, Debian's cron, and macOS say "no crontab for <user>"; BusyBox
    # cannot open the user's file.
    if any(none in said.lower() for none in ("no crontab for", "no such file")):
        return ""
    raise ConfigError(
        "Could not read your crontab: "
        f"{said or f'crontab -l exited with {listed.returncode}'}"
    )


def _write_crontab(host: Host, lines: list[str]) -> None:
    written = host.run(["crontab", "-"], "".join(f"{line}\n" for line in lines))
    if written.returncode != 0:
        raise ConfigError(f"crontab refused the change: {written.stderr.strip()}")
