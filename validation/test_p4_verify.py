import io
import json
from unittest.mock import MagicMock

import pytest

from scripts import verify_cloud as v


@pytest.fixture
def smoke(monkeypatch):
    def conditions(*names):
        return [{"type": n, "status": "True"} for n in names]

    pods = [{"metadata": {"labels": {"app": n}},
             "status": {"phase": "Running", "conditions": conditions("Ready")}}
            for n in ("customer", "admin", "api")]
    scaling = conditions("AbleToScale", "ScalingActive")

    names = ("api", "customer", "admin", "loan-test-pdf", "loan-test-reminders",
             "loan-test-ocr")
    deployments = {name: {
        "metadata": {"name": name, "generation": 2,
                     "annotations": {"meta.helm.sh/release-name": "loan-test"}},
        "spec": {"replicas": 1, "template": {"spec": {"containers": [
            {"name": "api", "env": [{"name": "PDF_WORKER_URL"}]}]}}},
        "status": dict(observedGeneration=2, replicas=1, updatedReplicas=1,
                       readyReplicas=1, availableReplicas=1)}
        for name in names}
    hpas = {name: {"metadata": {"name": name},
                   "spec": {"scaleTargetRef": {"name": name, "kind": "Deployment"},
                            "minReplicas": 1, "maxReplicas": 4},
                   "status": {"conditions": scaling}}
            for name in (*names[:3], "loan-test-ocr")}

    def run(cmd, **kwargs):
        assert cmd[:3] == ["kubectl", "--namespace=test", "get"]
        assert "env" not in kwargs
        items = {"pods": pods, "deployments": list(deployments.values()),
                 "hpa": list(hpas.values())}
        return MagicMock(stdout=json.dumps({"items": items[cmd[3]]}))

    processes = []

    def launch(cmd, **kwargs):
        name = ("customer", "admin")[len(processes)]
        assert cmd == ["kubectl", "--namespace=test", "port-forward", "--address",
                       "127.0.0.1", "service/" + name, ":8080"]
        assert "env" not in kwargs
        proc = MagicMock()
        proc.__enter__.return_value = proc
        proc.stdout = io.BytesIO(b"Forwarding from 127.0.0.1:43210 -> 8080\n")
        proc.poll.return_value = None
        processes.append(proc)
        return proc

    http = MagicMock()
    monkeypatch.setattr(v.subprocess, "run", run)
    monkeypatch.setattr(v.subprocess, "Popen", launch)
    monkeypatch.setattr(v, "HTTPConnection", http)
    replies = {
        "/healthz": (204, b""),
        "/api/readyz": (200, b'{"status":"ready","database":"connected"}'),
        "/api/user/me": (401, b""),
        "/api/admin/profile": (403, b""),
        "/api/predict-loan": (200, b'{"status":"PENDING_REVIEW","confidence":85}'),
    }
    paths = []

    def respond():
        method, path, body, headers = http.return_value.request.call_args.args
        paths.append(path)
        assert method == ("POST" if path == "/api/predict-loan" else "GET")
        status, content = replies.get(path, (200, b"<title>LoanAdvisor" if len(processes) == 1
                                           else b"<title>LoanAdmin"))
        return MagicMock(status=status, read=MagicMock(return_value=content))

    http.return_value.getresponse.side_effect = respond
    return pods, scaling, processes, replies, paths, deployments, hpas


@pytest.mark.parametrize("ml", [False, True])
def test_smoke(smoke, ml):
    _, _, processes, _, paths, *_ = smoke
    assert v.main(["--namespace", "test"] + (["--ml"] if ml else [])) == 0
    assert paths == ["/healthz", "/", "/api/readyz", "/api/user/me"] + (
        ["/api/predict-loan"] if ml else []) + ["/healthz", "/", "/api/readyz", "/api/admin/profile"]
    for proc in processes:
        proc.terminate.assert_called_once()
        proc.wait.assert_called_once()


@pytest.mark.parametrize("bad", ["pod", "hpa", "/healthz", "/", "/api/readyz", "/api/user/me",
                                 "/api/admin/profile", "/api/predict-loan"])
def test_closed(smoke, bad, capsys):
    pods, scaling, processes, replies, *_ = smoke
    if bad == "pod":
        pods.pop()
    elif bad == "hpa":
        scaling.pop()
    else:
        replies[bad] = (200, b"sensitive-marker")
    assert v.main(["--namespace", "test", "--ml"]) == 1
    assert bool(processes) == bad.startswith("/")
    for proc in processes:
        proc.terminate.assert_called_once()
    captured = capsys.readouterr()
    assert "sensitive-marker" not in captured.out + captured.err

@pytest.mark.parametrize("issue", ["missing", "stale", "partial", "inactive", "target",
                                   "required", "missing-hpa"])
def test_workers(smoke, issue):
    deployments, hpas = smoke[-2:]
    args = ["--namespace", "test"]
    if issue == "missing":
        deployments.pop("loan-test-pdf")
    elif issue == "stale":
        deployments["loan-test-reminders"]["status"]["observedGeneration"] = 1
    elif issue == "partial":
        deployments["loan-test-ocr"]["status"]["readyReplicas"] = 0
    elif issue == "inactive":
        hpas["loan-test-ocr"]["status"]["conditions"] = []
    elif issue == "target":
        hpas["loan-test-ocr"]["spec"]["scaleTargetRef"]["name"] = "api"
    elif issue == "required":
        args.extend(["--require-worker", "prediction"])
    else:
        args.extend(["--require-worker-hpa", "pdf"])
    assert v.main(args) == 1
    assert not smoke[2]


def test_context(smoke, monkeypatch):
    cluster, forward = MagicMock(), MagicMock()
    monkeypatch.setattr(v, "cluster", cluster)
    monkeypatch.setattr(v, "forward", forward)
    monkeypatch.setattr(v, "portal", MagicMock())
    assert v.main(["--context", "provider/test"]) == 0
    cmd = ["kubectl", "--namespace=loan-advisor", "--context=provider/test"]
    cluster.assert_called_once_with(cmd, [], [])
    assert [call.args for call in forward.call_args_list] == [(cmd, n) for n in v.PORTALS]


def test_reject_non_loopback(smoke, monkeypatch):
    launch = v.subprocess.Popen

    def invalid(*args, **kwargs):
        proc = launch(*args, **kwargs)
        proc.stdout = io.BytesIO(b"Forwarding from 0.0.0.0:43210 -> 8080\n")
        return proc

    monkeypatch.setattr(v.subprocess, "Popen", invalid)
    assert v.main(["--namespace", "test"]) == 1
    smoke[2][0].terminate.assert_called_once()
    assert not smoke[4]
