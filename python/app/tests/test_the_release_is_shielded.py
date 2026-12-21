"""The Helm release is shielded: what may pass is the complete list.

Renders deploy/helm/mpa-corpus with `helm template` (skipped where no helm
binary is installed) and checks the network policies and pod settings against
the rule in deploy/helm/README.md: the backend reaches its own storage, its
plugins and the LLM proxy and nothing else unless a value names it; a plugin
reaches only the backend; postgres and rustfs reach nothing; directory agents
get a door of their own that admits no one until someone is listed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
CHART = ROOT / "deploy" / "helm" / "mpa-corpus"
#: A cluster's own values file, outside the tree, named by MPA_HOUSE_VALUES;
#: every test below holds for the chart's defaults and, when named, for it.
HOUSE = Path(os.environ.get("MPA_HOUSE_VALUES") or "/nonexistent")
NGINX = ROOT / "js" / "app" / "deploy" / "nginx.conf.template"
OWN_IMAGES = {"backend", "gateway", "plugin", "plugin-helper"}


def _helm() -> str | None:
    found = shutil.which("helm")
    if found:
        return found
    fallback = Path.home() / "opt" / "bin" / "helm"
    return str(fallback) if os.access(fallback, os.X_OK) else None


HELM = _helm()
pytestmark = pytest.mark.skipif(HELM is None, reason="no helm binary")


def render(*args: str) -> list[dict]:
    out = subprocess.run(
        [HELM, "template", "t", str(CHART), "--namespace", "mpa", *args],
        check=True, capture_output=True, text=True).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def by_kind(docs: list[dict], kind: str) -> dict[str, dict]:
    return {d["metadata"]["name"]: d for d in docs if d["kind"] == kind}


def component(policy: dict) -> str | None:
    return policy["spec"]["podSelector"].get("matchLabels", {}).get(
        "app.kubernetes.io/component")


def peer_components(rule: dict) -> set[str]:
    names = set()
    for peer in rule.get("to", []) + rule.get("from", []):
        labels = peer.get("podSelector", {}).get("matchLabels", {})
        if "namespaceSelector" in peer or "ipBlock" in peer:
            ns = peer.get("namespaceSelector", {}).get("matchLabels", {})
            names.add(ns.get("kubernetes.io/metadata.name")
                      or peer.get("ipBlock", {}).get("cidr") or "?")
        elif "app.kubernetes.io/component" in labels:
            names.add(labels["app.kubernetes.io/component"])
    return names


def egress_of(docs: list[dict], name: str) -> list[dict]:
    return by_kind(docs, "NetworkPolicy")[name]["spec"].get("egress", [])


def test_every_pod_falls_under_the_deny_all():
    docs = render()
    deny = by_kind(docs, "NetworkPolicy")["t-mpa-corpus-deny-all"]["spec"]
    assert deny["policyTypes"] == ["Ingress", "Egress"]
    assert "ingress" not in deny and "egress" not in deny
    selector = deny["podSelector"]["matchLabels"]
    for name, deployment in by_kind(docs, "Deployment").items():
        labels = deployment["spec"]["template"]["metadata"]["labels"]
        assert selector.items() <= labels.items(), name


def test_the_backend_reaches_its_counterparts_and_the_llm_proxy_only():
    docs = render()
    reached = set()
    for rule in egress_of(docs, "t-mpa-corpus-backend"):
        reached |= peer_components(rule)
    assert reached == {"postgres", "rustfs", "plugin", "gpu-orchestrator"}


def test_an_extra_egress_is_only_what_the_values_name():
    docs = render("--set-json", 'networkPolicy.backend.egress=[{"to":[{"ipBlock":{"cidr":"10.0.0.9/32"}}],"ports":[{"protocol":"TCP","port":443}]}]')
    reached = set()
    for rule in egress_of(docs, "t-mpa-corpus-backend"):
        reached |= peer_components(rule)
    assert reached == {"postgres", "rustfs", "plugin", "gpu-orchestrator", "10.0.0.9/32"}


def test_a_plugin_reaches_only_the_backend_and_its_own_helpers():
    docs = render()
    for plugin in ("pdf", "image"):
        rules = egress_of(docs, f"t-mpa-corpus-{plugin}-plugin")
        assert [peer_components(r) for r in rules] == [{"backend"}], plugin
    rules = egress_of(docs, "t-mpa-corpus-office-plugin")
    assert [peer_components(r) for r in rules] == [{"backend"}, {"plugin-helper"}]
    helper = rules[1]["to"][0]["podSelector"]["matchLabels"]
    assert helper["mpa-corpus/plugin"] == "office"
    assert helper["mpa-corpus/helper"] == "convert"


def test_a_helper_reaches_nothing_not_even_a_name_server():
    """A helper runs a program fed files that are not ours. What a crafted
    one makes it do stays in a pod that can send nothing anywhere."""
    docs = render()
    policies = by_kind(docs, "NetworkPolicy")
    helper = policies["t-mpa-corpus-office-convert-helper"]["spec"]
    assert helper["policyTypes"] == ["Ingress", "Egress"]
    assert helper["egress"] == []
    dns = policies["t-mpa-corpus-dns"]["spec"]["podSelector"]
    assert {"key": "app.kubernetes.io/component", "operator": "NotIn",
            "values": ["plugin-helper"]} in dns["matchExpressions"]
    # Nothing else opens a way out for it: every other policy selects by a
    # component that is not the helper's.
    for name, policy in policies.items():
        if name in ("t-mpa-corpus-deny-all", "t-mpa-corpus-dns",
                    "t-mpa-corpus-office-convert-helper"):
            continue
        assert component(policy) != "plugin-helper", name


def test_only_its_plugin_reaches_a_helper():
    docs = render()
    helper = by_kind(docs, "NetworkPolicy")["t-mpa-corpus-office-convert-helper"]
    (rule,) = helper["spec"]["ingress"]
    (peer,) = rule["from"]
    assert peer["podSelector"]["matchLabels"]["app.kubernetes.io/component"] == "plugin"
    assert peer["podSelector"]["matchLabels"]["mpa-corpus/plugin"] == "office"
    plugin = by_kind(docs, "Deployment")["t-mpa-corpus-office-plugin"]
    env = {e["name"]: e.get("value") for e in
           plugin["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert env["MPA_HELPER_CONVERT"] == "http://t-mpa-corpus-office-convert:8094"


def test_a_helper_switched_off_is_gone_with_its_address():
    docs = render("--set", "plugins.office.helpers.convert.enabled=false")
    assert "t-mpa-corpus-office-convert" not in by_kind(docs, "Deployment")
    assert "t-mpa-corpus-office-convert-helper" not in by_kind(docs, "NetworkPolicy")
    plugin = by_kind(docs, "Deployment")["t-mpa-corpus-office-plugin"]
    names = [e["name"] for e in plugin["spec"]["template"]["spec"]["containers"][0]["env"]]
    assert "MPA_HELPER_CONVERT" not in names


def test_the_storage_reaches_nothing():
    docs = render()
    for name in ("postgres", "rustfs"):
        assert egress_of(docs, f"t-mpa-corpus-{name}") == []


def test_the_agent_door_admits_no_one_until_listed():
    closed = render("--set", "syncAgents.enabled=true")
    gateway = by_kind(closed, "NetworkPolicy")["t-mpa-corpus-gateway"]["spec"]
    ports = [p["port"] for r in gateway["ingress"] for p in r["ports"]]
    assert ports == [8080]

    opened = render("--set", "syncAgents.enabled=true",
                    "--set-json", 'syncAgents.from=[{"ipBlock":{"cidr":"10.1.2.3/32"}}]')
    gateway = by_kind(opened, "NetworkPolicy")["t-mpa-corpus-gateway"]["spec"]
    door = [r for r in gateway["ingress"] if r["ports"][0]["port"] == 8081]
    assert door and peer_components(door[0]) == {"10.1.2.3/32"}
    assert "t-mpa-corpus-agents" in by_kind(opened, "Service")


def test_the_ui_port_does_not_serve_the_agent_door():
    template = NGINX.read_text(encoding="utf-8")
    ui, agents = template.split("listen       8081", 1)
    assert "location ^~ /api/connect/" in ui and "return 404" in ui
    assert "location ^~ /api/connect/" in agents and "Upgrade" in agents


def _house() -> list:
    """The house cluster's rendering, or nothing where the file is absent."""
    return [render("-f", str(HOUSE))] if HOUSE.is_file() else []


def test_own_containers_run_unprivileged_without_an_api_token():
    for docs in (render(), *_house()):
        for name, deployment in by_kind(docs, "Deployment").items():
            pod = deployment["spec"]["template"]["spec"]
            assert pod["automountServiceAccountToken"] is False, name
            assert pod["securityContext"]["runAsUser"] != 0, name
            if deployment["metadata"]["labels"]["app.kubernetes.io/component"] not in OWN_IMAGES:
                continue
            for container in pod["containers"] + pod.get("initContainers", []):
                sc = container["securityContext"]
                assert sc["readOnlyRootFilesystem"] is True, (name, container["name"])
                assert sc["allowPrivilegeEscalation"] is False, (name, container["name"])
                assert sc["capabilities"]["drop"] == ["ALL"], (name, container["name"])


def test_no_plugin_gets_a_door_of_its_own():
    docs = next(iter(_house()), None) or render()
    for name, service in by_kind(docs, "Service").items():
        helper = service["metadata"]["labels"].get(
            "app.kubernetes.io/component") == "plugin-helper"
        if helper or "plugin" in name \
                or name.endswith(("-backend", "-postgres", "-rustfs")):
            assert service["spec"]["type"] == "ClusterIP", name
