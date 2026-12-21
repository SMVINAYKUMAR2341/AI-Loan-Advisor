"""Offline launch integration tests. Only external CLI responses are simulated."""
import base64
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
try:
    import cloud
    import check_cloud_access
    import publish_images
finally:
    sys.path.pop(0)

AZ = "11111111-2222-3333-4444-555555555555"
CASES = {
    "aws": ("123456789012", "operator_role_arn", "123456789012.dkr.ecr.us-east-1.amazonaws.com",
            "aws eks update-kubeconfig --region us-east-1 --name loans",
            "arn:aws:eks:us-east-1:123456789012:cluster/loans"),
    "azure": (AZ, "subscription_id", "loanregistry.azurecr.io",
              f"az aks get-credentials --subscription {AZ} --resource-group loans-rg --name loans --format exec",
              "loans"),
    "gcp": ("loan-test", "project_id", "us-central1-docker.pkg.dev/loan-test/images",
            "gcloud container clusters get-credentials loans --region us-central1 --project loan-test",
            "gke_loan-test_us-central1_loans"),
}
PASSWORD = "synthetic-password-only"
TOKEN = "synthetic-registry-token"
URL = f"postgresql+asyncpg://tester:{PASSWORD}@database.internal.invalid/loans"
NS = "loan-test"


@pytest.mark.parametrize("provider", CASES)
@pytest.mark.parametrize("scenario", ["success", "wrong_identity", "wrong_plan", "wrong_context"])
def test_launch(provider, scenario, tmp_path, monkeypatch, capsys):
    account, key, registry, credentials, context = CASES[provider]
    infra = tmp_path / "infrastructure"
    folder = infra / "cloud" / provider
    folder.mkdir(parents=True)
    monkeypatch.setattr(cloud, "INFRA", infra)
    monkeypatch.setattr(cloud.deploy, "ROOT", tmp_path)
    monkeypatch.setattr(cloud.shutil, "which", lambda name: name)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("Unexpected process"))
    (folder / "launch.json").write_text(json.dumps(dict(account=account, namespace=NS, min_api=2, max_api=5)))
    (folder / "terraform.tfvars").touch()
    (folder / "release.yaml").write_text("images: {}\n")
    runtime = folder / "runtime.env"
    runtime.write_text("".join(f"{k}={URL if k == 'DATABASE_URL' else PASSWORD}\n"
                               for k in sorted(cloud.deploy.REQUIRED)))
    events, pushes, builds, configs = [], [], [], []
    managed = URL.replace("database.internal.invalid", "db.test")
    markers = [PASSWORD, TOKEN] + [base64.b64encode(x.encode()).decode() for x in (PASSWORD, URL, managed)]
    pod = {"containers": [{"envFrom": [{"secretRef": {"name": "runtime"}}]}],
           "volumes": [{"name": "storage", "persistentVolumeClaim": {"claimName": "files"}}]}
    hpa = {"metadata": {"resourceVersion": "7", "annotations": {
        "meta.helm.sh/release-name": "loan", "meta.helm.sh/release-namespace": NS}},
        "spec": {"scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": "api"},
                 "minReplicas": 2, "maxReplicas": 5}}

    def respond(cmd, kw):
        tool, *args = cmd
        data = kw.get("input")
        env = kw.get("env") or {}
        if tool == sys.executable:
            script = Path(args[0]).name
            events.append(script)
            if script == "check_cloud_access.py":
                assert args[1:] == [provider, "--account", account]
                check_cloud_access.main(args[1:])
            elif script == "publish_images.py":
                publish_images.main(args[1:])
            else:
                assert script == "verify_cloud.py" and args[1:] == ["--namespace", NS]
                assert Path(env["KUBECONFIG"]).is_file()
            return ""
        if tool == cloud.deploy.TOOLS[provider]:
            if cmd[:len(credentials.split())] == credentials.split():
                config = Path(env["KUBECONFIG"])
                configs.append(config)
                config.write_text("offline")
                return ""
            if kw.get("capture_output"):
                if provider == "azure":
                    return json.dumps(dict(loginServer=registry, accessToken=TOKEN))
                return TOKEN
            return "wrong-target" if scenario == "wrong_identity" else account
        if tool == "terraform":
            assert args[0] == f"-chdir={folder}"
            op = args[1]
            events.append(op)
            if op == "show":
                target = "999999999999" if scenario == "wrong_plan" else account
                if provider == "aws":
                    target = f"arn:aws:iam::{target}:role/operator"
                return json.dumps(dict(variables={key: dict(value=target)}, resource_changes=[]))
            if op == "output":
                if args[-1] == "-json":
                    assert kw["stderr"] == kw["stdout"] == subprocess.PIPE
                    return json.dumps({k: dict(value=v) for k, v in dict(
                        image_registry=registry, storage_class="shared", database_host="db.test").items()})
                return {"cluster_name": "loans", "kubeconfig_command": credentials}[args[-1]]
            assert op in ("init", "validate", "plan", "apply")
            return ""
        if tool == "docker":
            events.append(args[0])
            if args[0] == "build":
                builds.append(args[args.index("-t")+1])
            elif args[0] == "login":
                assert args[-1] == "--password-stdin" and data == (TOKEN+"\n").encode()
                configs.append(Path(env["DOCKER_CONFIG"]))
            elif args[0] == "push":
                assert Path(env["DOCKER_CONFIG"]) == configs[-1]
                pushes.append(args[1])
            else:
                assert args[0] == "info"
            return ""
        if tool == "helm":
            if args[0] == "template":
                return json.dumps(dict(kind="Deployment", metadata=dict(name="api"),
                                       spec=dict(template=dict(spec=pod))))
            if args[0] == "upgrade":
                events.append("upgrade")
                values = Path(args[args.index("-f")+1])
                configs.append(values)
                assert "--atomic" in args
                images = yaml.safe_load(values.read_text())["images"]
                assert set(images) == {"api", "customer", "admin"}
                assert sorted(images.values()) == sorted(pushes)
                for name, image in images.items():
                    assert image.startswith(f"{registry}/loan-{name}:release-")
            else:
                assert args[0] == "lint"
            return ""
        assert tool == "kubectl"
        if args == ["config", "current-context"]:
            if scenario == "wrong_context":
                return context.replace(account, "999999999999") if provider == "aws" else "other"
            return context
        if args[:2] == ["-n", NS]:
            args = args[2:]
        if args[0] == "apply":
            obj = json.loads(data)
            events.append(obj["kind"])
            if obj["kind"] == "Secret":
                assert kw["stderr"] == kw["stdout"] == subprocess.PIPE
                assert base64.b64decode(obj["data"]["DATABASE_URL"]).decode() == managed
            elif obj["kind"] == "PersistentVolumeClaim":
                assert obj["spec"]["storageClassName"] == "shared"
        elif args[:2] == ["get", "pvc"]:
            return json.dumps(dict(metadata={}, spec=dict(accessModes=["ReadWriteMany"])))
        elif args[:2] == ["get", "hpa"]:
            return json.dumps(hpa)
        elif args[:2] == ["patch", "hpa"]:
            events.append("patch")
            patch = json.loads(args[-1])
            assert patch == dict(metadata=dict(resourceVersion="7"), spec=dict(minReplicas=3, maxReplicas=8))
            hpa["spec"].update(patch["spec"])
        elif args[:2] == ["get", "deployment"]:
            return json.dumps(dict(spec=dict(replicas=3), status=dict(availableReplicas=3)))
        else:
            assert args[0] in ("wait", "rollout", "get")
            events.append(args[0])
        return ""

    def fake_run(command, **kw):
        cmd = list(map(str, command))
        assert not any(marker in str(cmd) for marker in markers)
        result = respond(cmd, kw)
        return subprocess.CompletedProcess(cmd, 0, stdout=result if kw.get("text") else result.encode())

    monkeypatch.setattr(subprocess, "run", fake_run)
    verify = "verify_cloud.py"
    access = "check_cloud_access.py"
    if scenario == "success":
        cloud.launch(provider, "deploy")
        assert builds == pushes and len(pushes) == 3
        expected = [access, "plan", "show", "apply", "publish_images.py", "login", "push", "push", "push",
                    "PersistentVolumeClaim", "Secret", "upgrade", "rollout", verify]
        assert [e for e in events if e in expected] == expected
        assert events.index("push") < events.index("Secret")
        runtime.unlink()
        for action, bounds in [("scale", (3, 8)), ("verify", ())]:
            events.clear()
            cloud.launch(provider, action, *bounds)
            assert events[0] == access and events[-1] == verify
            assert events.count("patch") == int(action == "scale")
            assert not set(events) & {"upgrade", "apply", "Secret", "push"}
    else:
        with pytest.raises(SystemExit, match={"wrong_identity": "does not match", "wrong_plan": "another account",
                                              "wrong_context": "context"}[scenario]):
            cloud.launch(provider, "verify" if scenario == "wrong_context" else "deploy")
        assert not set(events) & {"apply", "push", "upgrade", "Secret", "patch", verify}
        if scenario == "wrong_identity":
            assert events == [access]
    assert all(not path.exists() for path in configs)
    assert not any(marker in "".join(capsys.readouterr()) for marker in markers)

