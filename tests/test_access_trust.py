"""Trust packaging contracts; no real services or keys."""
import base64
import hashlib
import json
from pathlib import Path

from jinja2 import Environment, StrictUndefined
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/chaldea_access_trust"


def test_inventory_disabled_and_units_use_isolated_state():
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    inventory = yaml.safe_load((ROOT / "inventory/group_vars/all/main.yml").read_text())
    assert defaults["chaldea_access_trust_enabled"] is False
    assert inventory["chaldea_access_trust_enabled"] is False
    assert inventory["chaldea_access_trust_repository"] == "ssh://git@github.com/iryzhkov/chaldea-trust.git"
    assert inventory["chaldea_access_trust_bundle_path"] == "bundle.jws"
    assert not (ROOT / "access-trust/bundle.jws").exists()
    fetch_copy = next(t["ansible.builtin.copy"] for t in yaml.safe_load(
        (ROLE / "tasks/main.yml").read_text()) if t["name"] == "Install byte-only Git downloader")
    assert fetch_copy["src"] == "{{ chaldea_host_artifact_root }}/chaldea-access-trust-fetch"
    assert fetch_copy["remote_src"] is True
    assert not (ROLE / "files/chaldea-access-trust-fetch").exists()
    env = Environment(undefined=StrictUndefined)
    env.filters["to_nice_json"] = json.dumps
    config_vars = inventory | defaults | {
        "chaldea_access_trust_state": "/scratch/state",
        "chaldea_access_trust_root": "/scratch/config",
        "chaldea_access_trust_runtime": "/scratch/runtime",
        "chaldea_access_trust_ssh_key": "/scratch/read-key",
        "chaldea_access_trust_known_hosts": "/scratch/known_hosts"}
    updater_config = json.loads(env.from_string((ROLE / "templates/updater.json.j2").read_text()).render(config_vars))
    assert updater_config["repository"] == inventory["chaldea_access_trust_repository"]
    assert updater_config["bundle_path"] == "bundle.jws"
    # A source placeholder cannot become a valid public pin by accident.
    assert inventory["chaldea_deployment_anchor_kid"] == "deployment-2026-10b"
    key = inventory["chaldea_deployment_anchor_public_jwk"]
    assert key["kty"] == "OKP" and key["crv"] == "Ed25519"
    if key["x"].startswith("REPLACE_"):
        assert key["x"] == "REPLACE_WITH_NORMANDY_PUBLIC_JWK_X"
        assert inventory["chaldea_deployment_anchor_spki_sha256"] == "REPLACE_WITH_NORMANDY_SPKI_SHA256"
    else:
        spki = bytes.fromhex("302a300506032b6570032100") + base64.urlsafe_b64decode(key["x"] + "=")
        assert hashlib.sha256(spki).hexdigest() == inventory["chaldea_deployment_anchor_spki_sha256"]
    assert inventory["chaldea_access_trust_anchors"] == [{
        "kid": "{{ chaldea_deployment_anchor_kid }}",
        "public_key": "{{ chaldea_deployment_anchor_public_jwk }}"}]
    variables = defaults | {
        "chaldea_access_paths": {"clock_health": "/scratch/run/clock-health.json"},
        "chaldea_access_trust_fetcher": "/scratch/fetch",
        "chaldea_access_trust_root": "/scratch/config",
        "chaldea_access_trust_state": "/scratch/state",
        "chaldea_access_trust_public": "/scratch/public",
        "chaldea_access_trust_run": "/scratch/run",
    }
    env = Environment(undefined=StrictUndefined)
    units = {}
    for path in (ROLE / "templates").glob("*.service.j2"):
        units[path.name] = env.from_string(path.read_text()).render(variables)
    updater = units["chaldea-access-trust.service.j2"]
    assert "User=root" in updater and "NoNewPrivileges=true" in updater
    assert "ProtectHome=true" in updater and "ProtectSystem=strict" in updater
    assert "ReadWritePaths=/scratch/state /scratch/public" in updater
    assert "TMPDIR=/scratch/state" in updater
    timer = (ROLE / "templates/chaldea-access-trust.timer.j2").read_text()
    assert "OnUnitActiveSec=120s" in timer
    clock = units["chaldea-clock-health.service.j2"]
    assert "clock-health --output /scratch/run/clock-health.json" in clock
    assert "RuntimeDirectoryPreserve=yes" in clock
    assert "ReadWritePaths=/scratch/run -/run/chrony" in clock
    assert "--check-runtime" in clock
    tasks = (ROLE / "tasks/main.yml").read_text()
    assert "initialize-state" not in tasks and "genpkey" not in tasks
    keys = json.loads((ROOT / "access-trust/issuer-grants.json").read_text())
    policy = json.loads((ROOT / "access-trust/akasha-enrollment.json").read_text())
    assert {row["issuer"] for row in keys} == {"chaldea:" + host for host in policy}
    assert len(keys) == 12
    key = keys[0]
    assert (key["issuer"], key["kid"]) == ("chaldea:agent-a", "agent-a-2026-11")
    assert key["public_key"] == {"kty": "OKP", "crv": "Ed25519", "x": "Dui1JSMyV_q_L4g1GzGL5oU3Hx3chOL3AdSoINrCCRk"}
    # Old rows remain verifiable while the helper selects the replacement kid.
    assert {row["kid"] for row in keys} == {
        host + suffix for host in policy for suffix in ("-2026-11", "-2026-11r")}
    assert len({row["public_key"]["x"] for row in keys}) == 12
    for host in policy:
        old = next(row for row in keys if row["kid"] == host + "-2026-11")
        new = next(row for row in keys if row["kid"] == host + "-2026-11r")
        assert (old["not_before"], old["issue_until"], old["verify_until"]) == (
            1794441600, 1797033600, 1797034410)
        assert (new["not_before"], new["issue_until"], new["verify_until"]) == (
            1794441600, 1803772800, 1803773610)
        sweep_sources = ("docker-update", "docker-update-agent") if host in {
            "omarchy-pc", "omarchy-normandy"} else ()
        assert new["ceilings"] == old["ceilings"] + [
            {"audience": "akasha", "profile": "feed-writer", "project": "chaldea",
             "source": source, "grants": [{"resource": source, "actions": ["append"]}]}
            for source in sweep_sources
        ]
        assert [grant for grant in policy[host]["grants"]
                if grant["source"] in ("docker-update", "docker-update-agent")] == [
            {"uid": 1000, "audience": "akasha", "action": "append", "source": source,
             "host": host, "kind": "feed_post", "profile": "feed-writer", "project": "chaldea"}
            for source in sweep_sources
        ]
        assert policy[host]["kid"] == new["kid"]
    assert key["not_before"] == 1794441600
    assert key["issue_until"] - key["not_before"] == 30 * 86400
    assert key["verify_until"] - key["issue_until"] == 810
    assert {(c["profile"], c["project"], c["source"]) for c in key["ceilings"]} == {
        ("daily-health", "homelab", "chaldea.daily-health.agent-a"),
        ("fleet-timers", "chaldea", "agent-a.fleet"),
        ("toolfeedback", "chaldea", "agent-a.toolfeedback"),
        ("feed-writer", "chaldea", "feed"),
        # Approved 2026-11-12: interactive hosts read the fleet feed.
        ("fleet-reader", "chaldea", "fleet-reader"),
    }
    for ceiling in key["ceilings"]:
        assert ceiling["audience"] == "akasha"
        action = "read" if ceiling["source"] == "fleet-reader" else "append"
        assert ceiling["grants"] == [{"resource": ceiling["source"], "actions": [action]}]


def test_updater_paths_are_one_consistent_fetch_and_unit_contract():
    inventory = yaml.safe_load((ROOT / "inventory/group_vars/all/main.yml").read_text())
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    validate = next(t for t in tasks if t["name"] == "Validate explicit trust enrollment")
    conditions = [c for c in validate["ansible.builtin.assert"]["that"] if "chaldea_access_paths." in c]
    assert len(conditions) == 3
    paths = inventory["chaldea_access_paths"]
    values = {
        "chaldea_access_paths": paths,
        "chaldea_access_trust_state": paths["state"],
        "chaldea_access_trust_public": paths["public"],
        "chaldea_access_trust_run": paths["run"],
    }
    env = Environment(undefined=StrictUndefined)
    expressions = [env.compile_expression(c) for c in conditions]
    assert all(expression(**values) for expression in expressions)
    for key in ("updater_state", "bundle", "clock_health"):
        inconsistent = values | {"chaldea_access_paths": paths | {key: "/wrong/path"}}
        assert not all(expression(**inconsistent) for expression in expressions)
