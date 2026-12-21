"""Run the real deploy CLI against synthetic files and a closed set of CLI responses."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from scripts import deploy


PROVIDERS = {
    "aws": ("aws eks update-kubeconfig --region us-east-1 --name demo",
            "arn:aws:eks:us-east-1:123456789012:cluster/demo"),
    "gcp": ("gcloud container clusters get-credentials demo --region us-central1 --project demo-project",
            "gke_demo-project_us-central1_demo"),
    "azure": ("az aks get-credentials --subscription 00000000-0000-0000-0000-000000000001 "
              "--resource-group demo-rg --name demo --format exec", "demo"),
}


@pytest.fixture(params=PROVIDERS)
def simulate(request, tmp_path, monkeypatch):
    provider = request.param
    command, context = PROVIDERS[provider]
    cloud = tmp_path / "infrastructure/cloud" / provider
    cloud.mkdir(parents=True)
    (cloud / "terraform.tfvars").touch()
    (tmp_path / "infrastructure/release.yaml").write_text("{}")
    runtime = tmp_path / "synthetic.txt"
    runtime.write_text("".join(f"{key}=fixture-only\n" for key in sorted(deploy.REQUIRED)))
    source = Path(deploy.__file__)
    script = compile(source.read_bytes(), str(source), "exec")
    calls = []
    pod = {"containers": [{"envFrom": [{"secretRef": {"name": "runtime"}}]}],
           "volumes": [{"name": "storage", "persistentVolumeClaim": {"claimName": "files"}}]}
    chart = {"kind": "Deployment", "metadata": {"name": "api"}, "spec": {"template": {"spec": pod}}}
    spec = {"minReplicas": 2, "maxReplicas": 8,
            "scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": "api"}}
    annotations = {"meta.helm.sh/release-name": "loan", "meta.helm.sh/release-namespace": "test"}
    hpa = {"metadata": {"annotations": annotations, "resourceVersion": "17"}, "spec": spec}
    config = plan = None

    def invoke(action, *flags, fault=None):
        nonlocal config, plan

        def respond(argv, **kw):
            nonlocal config, plan
            assert kw["check"] and kw["cwd"] == tmp_path
            assert "fixture-only" not in " ".join(argv)
            tool, *args = argv
            if tool == "terraform":
                assert args.pop(0) == f"-chdir={cloud}"
                calls.append(args[0])
                if args[0] in ("init", "validate"):
                    if args[0] == "init":
                        assert ("-backend=false" in args) == (action == "check")
                    return ""
                if args[0] == "plan":
                    plan = next(a[5:] for a in args if a.startswith("-out="))
                    return ""
                if args[0] == "show":
                    assert args == ["show", "-json", plan]
                    actions = ["delete", "create"] if fault == "replace" else ["update"]
                    return {"resource_changes": [{"change": {"actions": actions}}]}
                if args[0] == "apply":
                    assert args == ["apply", "-input=false", plan]
                    return ""
                assert args[:2] == ["output", "-raw"]
                return {"cluster_name": "demo", "kubeconfig_command": command}[args[2]]
            if tool == "helm" and args[0] in ("lint", "template"):
                calls.append(args[0])
                return chart if args[0] == "template" else ""
            env = kw["env"]
            assert "HELM_KUBECONTEXT" not in env and "KUBERNETES_SERVICE_HOST" not in env
            if tool == command.split()[0]:
                config = Path(env["KUBECONFIG"])
                assert config.name == "config" and not config.exists()
                assert argv == command.split() + (["--file", str(config)] if provider == "azure" else [])
                config.write_text("synthetic")
                calls.append("credentials")
                return ""
            assert Path(env["KUBECONFIG"]) == config and config.is_file()
            if tool == "helm":
                assert args[:3] == ["upgrade", "--install", "loan"]
                assert "--atomic" in args and "maxApi=8" in args and "minApi=3" in args
                assert args[args.index("-n") + 1] == "test"
                calls.append("upgrade")
                if fault == "helm":
                    raise subprocess.CalledProcessError(1, argv, stderr="fixture-only")
                spec["minReplicas"] = 3
                return ""
            assert tool == "kubectl"
            if args == ["config", "current-context"]:
                calls.append("context")
                return "other" if fault == "context" else context
            if "apply" in args:
                obj = json.loads(kw["input"])
                calls.append(obj["kind"])
                if obj["kind"] == "Namespace":
                    assert obj["metadata"]["name"] == "test"
                else:
                    assert args[:2] == ["-n", "test"]
                    assert obj["metadata"] == {"name": "runtime", "namespace": "test"}
                    assert set(obj["data"]) == deploy.REQUIRED
                    assert kw["stdout"] == kw["stderr"] == subprocess.PIPE
                return ""
            assert args[:2] == ["-n", "test"]
            op = " ".join(args[2:4])
            calls.append(op)
            if op == "get hpa":
                if fault == "foreign":
                    annotations["meta.helm.sh/release-name"] = "other"
                return hpa
            if op == "get pvc":
                return {"metadata": {}, "spec": {"accessModes": ["ReadWriteOnce" if fault == "pvc" else "ReadWriteMany"]}}
            if op == "patch hpa":
                patch = json.loads(args[-1])
                assert args[4:7] == ["api", "--type=merge", "-p"]
                assert patch == {"metadata": {"resourceVersion": "17"},
                                 "spec": {"minReplicas": 3, "maxReplicas": 8}}
                spec.update(patch["spec"])
                return ""
            if op == "get deployment":
                return {"spec": {"replicas": 3}, "status": {"availableReplicas": 3}}
            assert op in ("get deployment/api", "get deploy,hpa,pvc,ingress",
                          "wait --for=condition=ScalingActive", "rollout status")
            return ""

        def run(argv, **kw):
            result = respond(argv, **kw)
            return subprocess.CompletedProcess(argv, 0, result if isinstance(result, str) else json.dumps(result))

        argv = ["deploy.py", provider, action, "--namespace", "test", *flags]
        if action == "deploy":
            argv.extend(["--env-file", str(runtime), "--min-api", "3"])
        with monkeypatch.context() as m:
            m.setattr(sys, "argv", argv)
            m.setattr(os, "environ", {"HELM_KUBECONTEXT": "wrong", "KUBERNETES_SERVICE_HOST": "wrong"})
            m.setattr(shutil, "which", lambda tool: tool)
            m.setattr(subprocess, "run", run)
            m.setattr(time, "sleep", lambda _: pytest.fail("unexpected capacity retry"))
            try:
                exec(script, {"__name__": "__main__", "__file__": str(tmp_path / "scripts/deploy.py")})
            finally:
                assert config is None or not config.exists()

    return invoke, calls


READY = ["wait --for=condition=ScalingActive", "get deployment", "rollout status"]
CONNECT = ["output", "output", "credentials", "context", "get hpa"]


def test_check(simulate):
    invoke, calls = simulate
    invoke("check")
    assert calls == ["lint", "template", "init", "validate"]


def test_deploy(simulate):
    invoke, calls = simulate
    invoke("deploy")
    assert calls == (["lint", "template", "init", "validate", "plan", "show", "apply"] + CONNECT +
                     ["lint", "template", "Namespace", "get pvc", "Secret", "upgrade",
                      "get deploy,hpa,pvc,ingress", "get hpa"] + READY)


def test_scale(simulate):
    invoke, calls = simulate
    invoke("scale", "--min-api", "3")
    assert calls == ["init", "validate"] + CONNECT + ["patch hpa", "get deployment/api"] + READY


@pytest.mark.parametrize("fault,message,last", [
    ("replace", "replacement", "show"),
    ("context", "Unexpected Kubernetes context", "context"),
    ("pvc", "ReadWriteMany", "get pvc"),
    ("helm", "helm failed with exit code 1", "upgrade"),
])
def test_deploy_stops(simulate, fault, message, last):
    invoke, calls = simulate
    with pytest.raises(SystemExit, match=message) as error:
        invoke("deploy", fault=fault)
    assert calls[-1] == last
    assert "fixture-only" not in str(error.value)
    if fault == "replace":
        assert "apply" not in calls


@pytest.mark.parametrize("minimum,fault,message", [
    ("9", None, "installed range"),
    ("3", "foreign", "does not belong"),
])
def test_scale_refuses_unsafe_patch(simulate, minimum, fault, message):
    invoke, calls = simulate
    with pytest.raises(SystemExit, match=message):
        invoke("scale", "--min-api", minimum, fault=fault)
    assert calls == ["init", "validate"] + CONNECT
