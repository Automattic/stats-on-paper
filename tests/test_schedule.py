"""`sop schedule`: a push every few hours, as a launchd job on macOS and a
crontab line on Linux, installed for the folder it runs from."""

from __future__ import annotations

import plistlib
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from sop.config import ConfigError
from sop.schedule import (
    DEFAULT_EVERY,
    LABEL,
    MARKER,
    Host,
    install,
    launch_agent,
    remove,
    state,
)

OTHER_JOB = "0 3 * * * /usr/local/bin/backup\n"


class FakeSystem:
    """Records every command and answers the way launchctl and crontab do."""

    def __init__(self, *, crontab: str | None = "") -> None:
        self.crontab = crontab
        self.loaded = False
        self.commands: list[list[str]] = []

    def run(
        self, args: Sequence[str], stdin: str | None
    ) -> subprocess.CompletedProcess[str]:
        command = list(args)
        self.commands.append(command)
        code, out = 0, ""
        if command == ["crontab", "-l"]:
            if self.crontab is None:
                raise FileNotFoundError("crontab")
            code, out = (0, self.crontab) if self.crontab else (1, "")
        elif command == ["crontab", "-"]:
            self.crontab = stdin or ""
        elif command[:2] == ["launchctl", "bootstrap"]:
            self.loaded = True
        elif command[:2] == ["launchctl", "bootout"]:
            code = 0 if self.loaded else 3
            self.loaded = False
        elif command[:2] == ["launchctl", "print"]:
            code = 0 if self.loaded else 113
        return subprocess.CompletedProcess(command, code, out, "")


def _checkout(parent: Path) -> Path:
    checkout = parent / "stats-on-paper"
    program = checkout / ".venv" / "bin" / "sop"
    program.parent.mkdir(parents=True)
    program.touch()
    return checkout


def _host(tmp_path: Path, system: str, fake: FakeSystem) -> Host:
    return Host(system=system, home=tmp_path, uid=501, run=fake.run)


def test_a_mac_pushes_every_hour_and_on_waking_after_a_missed_hour(
    tmp_path: Path,
) -> None:
    checkout = _checkout(tmp_path)

    job = plistlib.loads(launch_agent(checkout, every=1))

    assert job["Label"] == LABEL
    assert job["ProgramArguments"] == [
        str(checkout / ".venv" / "bin" / "sop"),
        "push",
        "--wait-for-network",
    ]
    assert job["WorkingDirectory"] == str(checkout)
    # launchd runs a calendar job that sleep made it miss once the Mac wakes.
    assert job["StartCalendarInterval"] == {"Minute": 17}
    assert job["StandardOutPath"] == job["StandardErrorPath"]
    assert job["StandardOutPath"] == str(checkout / "push.log")
    assert "RunAtLoad" not in job, "launchd asks jobs not to run at login"


def test_the_default_pushes_every_three_hours_on_the_computers_clock(
    tmp_path: Path,
) -> None:
    """The stats are daily counts, so a push every hour is more than a glance
    at the screen needs; every three hours keeps today's count recent."""
    checkout = _checkout(tmp_path)

    job = plistlib.loads(launch_agent(checkout))

    assert DEFAULT_EVERY == 3
    assert job["StartCalendarInterval"] == [
        {"Hour": hour, "Minute": 17} for hour in (0, 3, 6, 9, 12, 15, 18, 21)
    ]


@pytest.mark.parametrize(("system", "crontab"), [("Darwin", ""), ("Linux", OTHER_JOB)])
def test_the_schedule_reports_how_often_it_pushes(
    tmp_path: Path, system: str, crontab: str
) -> None:
    checkout = _checkout(tmp_path)
    host = _host(tmp_path, system, FakeSystem(crontab=crontab))

    message = install(checkout, host, every=6)
    found = state(checkout, host)

    assert "every 6 hours" in message
    assert "00:17, 06:17, 12:17, and 18:17" in message
    assert found.installed
    assert "every 6 hours" in found.detail

    install(checkout, host, every=1)

    assert "every hour" in state(checkout, host).detail


def test_an_interval_that_does_not_divide_the_day_is_refused(
    tmp_path: Path,
) -> None:
    fake = FakeSystem()
    host = _host(tmp_path, "Darwin", fake)

    with pytest.raises(ConfigError, match="1, 2, 3, 4, 6, or 12"):
        install(_checkout(tmp_path), host, every=5)

    assert fake.commands == [], "nothing is written or loaded"
    assert not (tmp_path / "Library").exists()


def test_scheduling_on_a_mac_writes_and_loads_one_job(tmp_path: Path) -> None:
    checkout = _checkout(tmp_path)
    fake = FakeSystem()
    host = _host(tmp_path, "Darwin", fake)
    agent = tmp_path / "Library" / "LaunchAgents" / f"{LABEL}.plist"

    message = install(checkout, host)
    install(checkout, host)

    assert agent.read_bytes() == launch_agent(checkout)
    loads = [c for c in fake.commands if c[:2] == ["launchctl", "bootstrap"]]
    assert loads == [["launchctl", "bootstrap", "gui/501", str(agent)]] * 2
    unloads = [c for c in fake.commands if c[:2] == ["launchctl", "bootout"]]
    assert len(unloads) == 2, "the earlier job is unloaded before each load"
    assert not any(c[0] == "crontab" for c in fake.commands)
    assert str(checkout / "push.log") in message
    assert "wakes" in message
    assert "sop schedule --remove" in message
    assert state(checkout, host).installed


def test_removing_the_mac_schedule_unloads_and_deletes_it(tmp_path: Path) -> None:
    checkout = _checkout(tmp_path)
    fake = FakeSystem()
    host = _host(tmp_path, "Darwin", fake)
    install(checkout, host)

    remove(host)

    assert ["launchctl", "bootout", f"gui/501/{LABEL}"] in fake.commands
    assert not (tmp_path / "Library" / "LaunchAgents" / f"{LABEL}.plist").exists()
    assert not state(checkout, host).installed
    assert "No schedule" in remove(host)


def test_a_job_that_is_not_loaded_says_how_to_fix_it(tmp_path: Path) -> None:
    checkout = _checkout(tmp_path)
    fake = FakeSystem()
    host = _host(tmp_path, "Darwin", fake)
    install(checkout, host)
    fake.loaded = False

    found = state(checkout, host)

    assert not found.installed
    assert "sop schedule" in found.detail
    assert "Login Items" in found.detail


def test_a_job_for_another_folder_is_not_this_ones(tmp_path: Path) -> None:
    fake = FakeSystem()
    host = _host(tmp_path, "Darwin", fake)
    install(_checkout(tmp_path), host)
    elsewhere = _checkout(tmp_path / "dev")

    found = state(elsewhere, host)

    assert not found.installed
    assert str(tmp_path / "stats-on-paper") in found.detail


def test_linux_keeps_other_cron_jobs_and_one_push_line(tmp_path: Path) -> None:
    checkout = _checkout(tmp_path)
    old = f"17 * * * * '/old/.venv/bin/sop' push >> '/old/push.log' 2>&1 {MARKER}\n"
    fake = FakeSystem(crontab=OTHER_JOB + old)
    host = _host(tmp_path, "Linux", fake)

    message = install(checkout, host)
    install(checkout, host)

    assert fake.crontab is not None
    lines = fake.crontab.splitlines()
    assert lines[0] == OTHER_JOB.strip()
    pushes = [line for line in lines if MARKER in line]
    assert pushes == [
        f"17 */3 * * * '{checkout}/.venv/bin/sop' push --wait-for-network "
        f">> '{checkout}/push.log' 2>&1 {MARKER}"
    ]
    assert not any(c[0] == "launchctl" for c in fake.commands)
    assert str(checkout / "push.log") in message
    assert state(checkout, host).installed

    remove(host)

    assert fake.crontab == OTHER_JOB


def test_folders_a_schedule_cannot_run_from_are_refused(tmp_path: Path) -> None:
    fake = FakeSystem()
    mac = _host(tmp_path, "Darwin", fake)
    linux = _host(tmp_path, "Linux", fake)

    with pytest.raises(ConfigError, match="Documents"):
        install(_checkout(tmp_path / "Documents"), mac)
    with pytest.raises(ConfigError, match="apostrophe"):
        install(_checkout(tmp_path / "it's"), linux)
    with pytest.raises(ConfigError, match="stats-on-paper folder"):
        install(tmp_path / "empty", mac)

    assert fake.commands == [], "nothing is written or loaded"
    assert not (tmp_path / "Library").exists()


def test_systems_without_a_scheduler_are_told_so(tmp_path: Path) -> None:
    checkout = _checkout(tmp_path)
    windows = _host(tmp_path, "Windows", FakeSystem())
    no_cron = _host(tmp_path, "Linux", FakeSystem(crontab=None))

    with pytest.raises(ConfigError, match="another way"):
        install(checkout, windows)
    for host in (windows, no_cron):
        found = state(checkout, host)
        assert not found.supported
        assert "another way" in found.detail
