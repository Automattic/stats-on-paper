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
    cron_line,
    install,
    launch_agent,
    remove,
    state,
)

OTHER_JOB = "0 3 * * * /usr/local/bin/backup\n"


class FakeSystem:
    """Records every command and answers the way launchctl and crontab do."""

    def __init__(
        self,
        *,
        crontab: str | None = "",
        none_yet: str = "no crontab for pi\n",
        unreadable: str | Exception | None = None,
    ) -> None:
        self.crontab = crontab
        self.none_yet = none_yet
        self.unreadable = unreadable
        self.loaded = False
        self.commands: list[list[str]] = []

    def run(
        self, args: Sequence[str], stdin: str | None
    ) -> subprocess.CompletedProcess[str]:
        command = list(args)
        self.commands.append(command)
        code, out, err = 0, "", ""
        if command == ["crontab", "-l"]:
            if self.crontab is None:
                raise FileNotFoundError("crontab")
            if isinstance(self.unreadable, Exception):
                raise self.unreadable
            if self.unreadable:
                code, err = 1, self.unreadable
            elif self.crontab:
                out = self.crontab
            else:
                code, err = 1, self.none_yet
        elif command == ["crontab", "-"]:
            self.crontab = stdin or ""
        elif command[:2] == ["launchctl", "bootstrap"]:
            self.loaded = True
        elif command[:2] == ["launchctl", "bootout"]:
            code = 0 if self.loaded else 3
            self.loaded = False
        elif command[:2] == ["launchctl", "print"]:
            code = 0 if self.loaded else 113
        return subprocess.CompletedProcess(command, code, out, err)


def _checkout(parent: Path) -> Path:
    checkout = parent / "stats-on-paper"
    program = checkout / ".venv" / "bin" / "sop"
    program.parent.mkdir(parents=True)
    program.touch()
    return checkout


def _host(tmp_path: Path, system: str, fake: FakeSystem) -> Host:
    return Host(system=system, home=tmp_path, uid=501, run=fake.run)


def test_a_mac_job_pushes_on_the_hour_and_on_waking(tmp_path: Path) -> None:
    checkout = _checkout(tmp_path)

    job = plistlib.loads(launch_agent(checkout, every=1))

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
    assert plistlib.loads(launch_agent(checkout))["StartCalendarInterval"] == [
        {"Hour": hour, "Minute": 17} for hour in range(0, 24, DEFAULT_EVERY)
    ]


def test_a_mac_schedule_is_set_up_checked_and_removed(tmp_path: Path) -> None:
    checkout = _checkout(tmp_path)
    fake = FakeSystem()
    host = _host(tmp_path, "Darwin", fake)
    agent = tmp_path / "Library" / "LaunchAgents" / f"{LABEL}.plist"

    install(checkout, host)
    message = install(checkout, host, every=6)

    assert agent.read_bytes() == launch_agent(checkout, every=6)
    loads = [c for c in fake.commands if c[:2] == ["launchctl", "bootstrap"]]
    unloads = [c for c in fake.commands if c[:2] == ["launchctl", "bootout"]]
    assert len(loads) == len(unloads) == 2, "the earlier job goes before each load"
    assert "00:17, 06:17, 12:17, and 18:17" in message
    assert str(checkout / "push.log") in message and "wakes" in message
    assert "every 6 hours" in state(checkout, host).detail

    elsewhere = state(_checkout(tmp_path / "dev"), host)
    assert not elsewhere.installed and str(checkout) in elsewhere.detail

    fake.loaded = False
    assert "Login Items" in state(checkout, host).detail

    remove(host)
    assert not agent.exists()
    assert "No schedule" in remove(host)


def test_linux_keeps_other_cron_jobs_and_one_push_line(tmp_path: Path) -> None:
    checkout = _checkout(tmp_path)
    # An earlier push line, with a note someone added after the marker.
    old = (
        f"17 * * * * '/old/.venv/bin/sop' push >> '/old/push.log' 2>&1 {MARKER}"
        " (moved to the Pi)\n"
    )
    # Someone else's job that only mentions the marker is not ours to remove.
    mention = f"0 4 * * * tar czf /backup/sop.tgz ~/stats-on-paper {MARKER} notes\n"
    # Read under a Latin-1 locale, UTF-8 Cyrillic (here U+0445) can hold
    # U+0085, a line break to Python's splitlines but not to cron.
    foreign = "0 5 * * * /usr/local/bin/backup /home/pi/\xd1\x85\n"
    fake = FakeSystem(crontab=OTHER_JOB + foreign + mention + old)
    host = _host(tmp_path, "Linux", fake)

    message = install(checkout, host)
    install(checkout, host)

    assert fake.crontab is not None
    lines = fake.crontab.split("\n")
    assert lines[:3] == [
        job.removesuffix("\n") for job in (OTHER_JOB, foreign, mention)
    ]
    pushes = [line for line in lines if line.endswith(MARKER)]
    assert pushes == [
        f"17 */3 * * * '{checkout}/.venv/bin/sop' push --wait-for-network "
        f">> '{checkout}/push.log' 2>&1 {MARKER}"
    ]
    assert not any(c[0] == "launchctl" for c in fake.commands)
    assert str(checkout / "push.log") in message
    assert "every 3 hours" in state(checkout, host).detail

    remove(host)

    assert fake.crontab == OTHER_JOB + foreign + mention


@pytest.mark.parametrize(
    "none_yet",
    [
        "no crontab for pi\n",  # cronie, Debian's cron, and macOS
        "crontab: can't open 'pi': No such file or directory\n",  # BusyBox
    ],
)
def test_a_first_schedule_starts_the_crontab(tmp_path: Path, none_yet: str) -> None:
    checkout = _checkout(tmp_path)
    fake = FakeSystem(none_yet=none_yet)
    host = _host(tmp_path, "Linux", fake)

    assert "No schedule" in remove(host)
    install(checkout, host)

    assert fake.crontab == f"{cron_line(checkout, DEFAULT_EVERY)}\n"


@pytest.mark.parametrize(
    ("trouble", "said"),
    [
        ("crontab: error reading crontab: I/O error\n", "I/O error"),
        (subprocess.TimeoutExpired(["crontab", "-l"], 30), "did not answer"),
    ],
)
def test_a_crontab_that_cannot_be_read_is_never_rewritten(
    tmp_path: Path, trouble: str | Exception, said: str
) -> None:
    """Only cron's own "no crontab" means there are no jobs. Any other failure
    to read it would have the schedule write back its one line and nothing
    else, deleting every other job, or say there was none to remove."""
    checkout = _checkout(tmp_path)
    fake = FakeSystem(crontab=OTHER_JOB, unreadable=trouble)
    host = _host(tmp_path, "Linux", fake)

    for change in (lambda: install(checkout, host), lambda: remove(host)):
        with pytest.raises(ConfigError, match=said):
            change()
    # `sop check` still lists every step, this one with the reason.
    found = state(checkout, host)
    assert found.supported and not found.installed
    assert said in found.detail

    assert fake.crontab == OTHER_JOB
    assert ["crontab", "-"] not in fake.commands


def test_folders_a_schedule_cannot_run_from_are_refused(tmp_path: Path) -> None:
    fake = FakeSystem()
    mac = _host(tmp_path, "Darwin", fake)
    linux = _host(tmp_path, "Linux", fake)

    with pytest.raises(ConfigError, match="Documents"):
        install(_checkout(tmp_path / "Documents"), mac)
    with pytest.raises(ConfigError, match="apostrophe"):
        install(_checkout(tmp_path / "it's"), linux)
    # A line break would end the cron line early and start a job of its own.
    with pytest.raises(ConfigError, match="line break"):
        install(_checkout(tmp_path / "stats\n* * * * * touch /tmp/x #"), linux)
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
