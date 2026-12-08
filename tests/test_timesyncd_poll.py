"""The timesyncd poll cap installs one drop-in only where timesyncd runs, idempotently."""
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


def converge(tmp_path, monkeypatch, units, **overrides):
    assert Path.home().is_relative_to(Path(os.environ["TMPDIR"]))
    manager = tmp_path / "manager.json"
    manager.write_text(json.dumps({"calls": [], "units": units}))
    monkeypatch.setenv("PATH", str(ROOT / "tests/fake-bin") + ":" + os.environ["PATH"])
    monkeypatch.setenv("FAKE_SYSTEMCTL_STATE", str(manager))
    play_vars = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    play_vars.update(timesyncd_poll_dropin_dir=str(tmp_path / "timesyncd.conf.d"),
                     ansible_python_interpreter=sys.executable, **overrides)
    play = tmp_path / "timesyncd.yml"
    play.write_text(yaml.safe_dump([{
        "name": "Cap timesyncd polling in scratch", "hosts": "localhost",
        "connection": "local", "gather_facts": False, "vars": play_vars,
        "tasks": unprivileged(yaml.safe_load((ROLE / "tasks/main.yml").read_text())),
        "handlers": unprivileged(yaml.safe_load((ROLE / "handlers/main.yml").read_text())),
    }]))
    runs = [subprocess.run(["ansible-playbook", "-i", "localhost,", str(play)],
                           capture_output=True, text=True) for _ in range(2)]
    return runs, json.loads(manager.read_text())["calls"]


def test_active_timesyncd_gets_the_cap_and_one_restart(tmp_path, monkeypatch):
    runs, calls = converge(tmp_path, monkeypatch,
                           {"systemd-timesyncd.service": {"active": True, "enabled": True}})
    for result in runs:
        assert result.returncode == 0, result.stdout + result.stderr
    assert "changed=0" in runs[1].stdout
    drop_in = tmp_path / "timesyncd.conf.d/60-chaldea-poll.conf"
    assert drop_in.read_text() == DROP_IN
    assert drop_in.stat().st_mode & 0o777 == 0o644
    assert [call for call in calls if call[0] == "restart"] == [["restart", "systemd-timesyncd.service"]]


def test_other_time_services_are_left_alone(tmp_path, monkeypatch):
    runs, calls = converge(tmp_path, monkeypatch,
                           {"systemd-timesyncd.service": {"active": False, "enabled": False}})
    for result in runs:
        assert result.returncode == 0, result.stdout + result.stderr
    assert not (tmp_path / "timesyncd.conf.d").exists()
    assert not [call for call in calls if call[0] == "restart"]


@pytest.mark.parametrize("cap", [16, 2048])
def test_a_cap_that_reopens_the_gap_is_refused(tmp_path, monkeypatch, cap):
    runs, _ = converge(tmp_path, monkeypatch,
                       {"systemd-timesyncd.service": {"active": True, "enabled": True}},
                       timesyncd_poll_interval_max_sec=cap)
    assert runs[0].returncode != 0
    assert not (tmp_path / "timesyncd.conf.d").exists()
