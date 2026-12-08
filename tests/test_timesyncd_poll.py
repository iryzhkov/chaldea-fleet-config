"""The timesyncd poll cap installs one drop-in where timesyncd runs and makes the daemon load it."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/timesyncd_poll"
DROP_IN = "# Managed by chaldea-fleet-config role timesyncd_poll.\n[Time]\nPollIntervalMaxSec=1024\n"
ACTIVE = {"systemd-timesyncd.service": {"active": True, "enabled": True}}

# Stand-in for busctl reading timesyncd's PollIntervalMaxUSec. The daemon keeps
# the 2048 s default until the fake systemctl records a restart, then loads the
# drop-in, unless FAKE_TIMESYNC_OVERRIDE names a later drop-in's value.
FAKE_BUSCTL = """#!/usr/bin/env python3
import json, os, re
from pathlib import Path
calls = json.loads(Path(os.environ["FAKE_SYSTEMCTL_STATE"]).read_text())["calls"]
seconds = 2048
if ["restart", "systemd-timesyncd.service"] in calls:
    seconds = int(os.environ.get("FAKE_TIMESYNC_OVERRIDE") or 0) or seconds
    drop_in = Path(os.environ["FAKE_TIMESYNC_DROPIN"])
    if drop_in.is_file() and not os.environ.get("FAKE_TIMESYNC_OVERRIDE"):
        seconds = int(re.search(r"PollIntervalMaxSec=(\\d+)", drop_in.read_text()).group(1))
print(f"t {seconds * 1000000}")
"""


def unprivileged(tasks):
    """Strip root-only keywords so the role's own tasks run in scratch."""
    for task in tasks:
        task.pop("become", None)
        for module in ("ansible.builtin.file", "ansible.builtin.copy"):
            if module in task:
                task[module].pop("owner")
                task[module].pop("group")
        if "block" in task:
            unprivileged(task["block"])
    return tasks


def converge(tmp_path, monkeypatch, units, runs=2, override=None, args=(), **overrides):
    assert Path.home().is_relative_to(Path(os.environ["TMPDIR"]))
    manager = tmp_path / "manager.json"
    if not manager.exists():
        manager.write_text(json.dumps({"calls": [], "units": units}))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "busctl").write_text(FAKE_BUSCTL)
    (bin_dir / "busctl").chmod(0o755)
    drop_in_dir = tmp_path / "timesyncd.conf.d"
    monkeypatch.setenv("PATH", f"{bin_dir}:{ROOT / 'tests/fake-bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_SYSTEMCTL_STATE", str(manager))
    monkeypatch.setenv("FAKE_TIMESYNC_DROPIN", str(drop_in_dir / "60-chaldea-poll.conf"))
    monkeypatch.setenv("FAKE_TIMESYNC_OVERRIDE", str(override or ""))
    play_vars = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    play_vars.update(timesyncd_poll_dropin_dir=str(drop_in_dir),
                     ansible_python_interpreter=sys.executable, **overrides)
    play = tmp_path / "timesyncd.yml"
    play.write_text(yaml.safe_dump([{
        "name": "Cap timesyncd polling in scratch", "hosts": "localhost",
        "connection": "local", "gather_facts": False, "vars": play_vars,
        "tasks": unprivileged(yaml.safe_load((ROLE / "tasks/main.yml").read_text())),
    }]))
    results = [subprocess.run(["ansible-playbook", "-i", "localhost,", *args, str(play)],
                              capture_output=True, text=True) for _ in range(runs)]
    restarts = [call for call in json.loads(manager.read_text())["calls"] if call[0] == "restart"]
    return results, restarts


def test_active_timesyncd_gets_the_cap_and_one_restart(tmp_path, monkeypatch):
    runs, restarts = converge(tmp_path, monkeypatch, ACTIVE)
    for result in runs:
        assert result.returncode == 0, result.stdout + result.stderr
    assert "changed=0" in runs[1].stdout
    drop_in = tmp_path / "timesyncd.conf.d/60-chaldea-poll.conf"
    assert drop_in.read_text() == DROP_IN
    assert drop_in.stat().st_mode & 0o777 == 0o644
    assert restarts == [["restart", "systemd-timesyncd.service"]]


def test_a_pull_that_wrote_the_drop_in_but_never_restarted_is_repaired(tmp_path, monkeypatch):
    # An earlier pull wrote the drop-in and then failed before restarting.
    drop_in = tmp_path / "timesyncd.conf.d/60-chaldea-poll.conf"
    drop_in.parent.mkdir()
    drop_in.write_text(DROP_IN)
    drop_in.chmod(0o644)
    runs, restarts = converge(tmp_path, monkeypatch, ACTIVE)
    for result in runs:
        assert result.returncode == 0, result.stdout + result.stderr
    assert "changed=0" not in runs[0].stdout
    assert "changed=0" in runs[1].stdout
    assert restarts == [["restart", "systemd-timesyncd.service"]]


def test_an_overriding_drop_in_fails_the_play(tmp_path, monkeypatch):
    runs, _ = converge(tmp_path, monkeypatch, ACTIVE, runs=1, override=2048)
    assert runs[0].returncode != 0
    assert "overrides the cap" in runs[0].stdout


def test_check_mode_writes_and_restarts_nothing(tmp_path, monkeypatch):
    runs, restarts = converge(tmp_path, monkeypatch, ACTIVE, runs=1, args=("--check",))
    assert runs[0].returncode == 0, runs[0].stdout + runs[0].stderr
    assert not (tmp_path / "timesyncd.conf.d").exists()
    assert not restarts


def test_other_time_services_are_left_alone(tmp_path, monkeypatch):
    runs, restarts = converge(tmp_path, monkeypatch,
                              {"systemd-timesyncd.service": {"active": False, "enabled": False}})
    for result in runs:
        assert result.returncode == 0, result.stdout + result.stderr
    assert not (tmp_path / "timesyncd.conf.d").exists()
    assert not restarts


@pytest.mark.parametrize("cap", [16, 2048])
def test_a_cap_that_reopens_the_gap_is_refused(tmp_path, monkeypatch, cap):
    runs, _ = converge(tmp_path, monkeypatch, ACTIVE, timesyncd_poll_interval_max_sec=cap)
    assert runs[0].returncode != 0
    assert not (tmp_path / "timesyncd.conf.d").exists()
