"""The approved FATE canary limits score transport to its exact route scopes."""
import json
from pathlib import Path
import subprocess

import yaml

ROOT = Path(__file__).resolve().parents[1]
CLIENT_SHA = "83d3bf1f7456fa8f0460d8ab4c49f27e64145b0a79123a9a4aaca3f8c0ba3842"


def test_signed_route_ceilings_are_only_homelab_append_and_pc_read():
    issuers = json.loads((ROOT / "access-trust/issuer-grants.json").read_text())
    # Overlapping replacement kids repeat each issuer's ceilings, so compare
    # the distinct (issuer, ceiling) pairs in first-seen order.
    actual = []
    for row in issuers:
        for ceiling in row["ceilings"]:
            if ceiling["source"] == "route" and (row["issuer"], ceiling) not in actual:
                actual.append((row["issuer"], ceiling))
    assert actual == [
        ("chaldea:omarchy-pc", dict(audience="akasha", profile="route-service",
            project="chaldea", source="route", grants=[dict(resource="route", actions=["read"])])),
        ("chaldea:homelab", dict(audience="akasha", profile="route-service",
            project="chaldea", source="route", grants=[dict(resource="route", actions=["append"])])),
    ]


def test_helper_additions_bind_exact_uid_host_kind_and_action():
    additions = json.loads((ROOT / "access-trust/fate-route-helper-additions.json").read_text())
    assert set(additions) == {"homelab", "omarchy-pc"}
    for host, uid, action in [("homelab", 0, "append"), ("omarchy-pc", 1000, "read")]:
        assert additions[host] == [dict(uid=uid, audience="akasha", action=action,
            source="route", host=host, kind="route_score_snapshot",
            profile="route-service", project="chaldea")]


def test_actual_inventory_shares_client_pin_and_limits_score_transport_to_pc():
    result = subprocess.run(["ansible-inventory", "-i", str(ROOT / "inventory/hosts.yml"), "--list"],
                            check=True, text=True, capture_output=True)
    hosts = json.loads(result.stdout)["_meta"]["hostvars"]
    for host in ["agent-a", "agent-b", "laptop", "omarchy-pc"]:
        values = hosts[host]
        assert values["chaldea_client_version"] == "client-v0.4.38"
        assert values["chaldea_token_helper_client_version"] == values["chaldea_client_version"]
        assert values["chaldea_token_helper_client_sha256"] == values["chaldea_client_sha256"]
        assert not values.get("chaldea_job_client_exec_entry"), host
        assert not values.get("chaldea_job_client_exec_node"), host
        if host != "omarchy-pc":
            assert not values.get("chaldea_client_route_targets", {}).get("scores", {}).get("enabled", False)
    pc = hosts["omarchy-pc"]
    assert pc["chaldea_client_sha256"] == CLIENT_SHA
    targets = pc["chaldea_client_route_targets"]
    assert targets == dict(
        scores=dict(enabled=True, url="https://akasha.ryzhkov.dev",
                    tokenHelper="/usr/local/bin/chaldea-token-helper", host="omarchy-pc"),
        announceHost="homelab", pins={},
        floors={"builder": 48},
        driverModels={"antigravity": ["gemini-4-neon"]},
        roleProviderExclusions={"bulk-read": ["antigravity"]},
        bans=["*sonnet*", "gemini-pro-orchestrator-*", "gpt-oss-*",
              "gemini-4-hydrogen*", "gemini-4-argon*", "gemini-3.8-flash*",
              "gpt-6-astra", "gpt-6.1-sol", "gpt-6.2-astra", "claude-fable-5-1"],
        benchmark=dict(indexVersion="5.1", anchors={
            "builder": ["gpt-6.2-sol"],
            "bulk-read": ["gpt-6.2-sol", "claude-opus-5-5"],
            "critical-review": ["gpt-6.2-sol", "claude-fable-5-2"],
            "general": ["gpt-6.2-sol"],
            "executor": ["gpt-6.2-sol"]}))


def test_actual_managed_pc_rollback_releases_remain_explicitly_retained():
    values = yaml.safe_load((ROOT / "inventory/host_vars/omarchy-pc/chaldea-staging-retention.yml").read_text())
    assert set(values["chaldea_client_retained_versions"]) == {
        "client-v0.4.0", "client-v0.4.2", "client-v0.4.7", "client-v0.4.8", "client-v0.4.11", "client-v0.4.20"}


def test_only_the_builder_floor_is_lowered_and_default_release_is_preserved():
    common = yaml.safe_load((ROOT / "inventory/group_vars/all/main.yml").read_text())
    assert common["chaldea_client_version"] == "client-v0.4.38"
    targets = yaml.safe_load((ROOT / "inventory/host_vars/omarchy-pc/fate-route.yml").read_text())[
        "chaldea_client_route_targets"]
    assert targets["floors"] == {"builder": 48}
