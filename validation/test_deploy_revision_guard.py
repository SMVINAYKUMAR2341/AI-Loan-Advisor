import argparse
import json
from unittest.mock import Mock, call

import pytest

from scripts import deploy


@pytest.fixture
def opts(monkeypatch):
    monkeypatch.setattr(deploy.shutil, "which", lambda name: name)
    for name in ("run", "prepare_chart", "read_env", "prerequisites"):
        monkeypatch.setattr(deploy, name, Mock(side_effect=AssertionError(name)))
    for name in ("terraform", "cluster_runner", "wait_for_api"):
        monkeypatch.setattr(deploy, name, Mock())
    return argparse.Namespace(action="rollback", cloud="aws", namespace="test", revision=2,
                              min_api=None, max_api=None, values=None, env_file=None,
                              storage_class=None, storage_size=None)


@pytest.mark.parametrize("revision", [None, -1, 0, True, "2", 2**31])
def test_invalid_revision(opts, revision):
    opts.revision = revision
    with pytest.raises(SystemExit, match="revision"):
        deploy.release(opts)
    deploy.terraform.assert_not_called()


@pytest.mark.parametrize("fault", ["owner", "namespace", "failed", "post", None])
def test_rollback(opts, fault):
    client = deploy.cluster_runner.return_value
    hpa = json.dumps({"metadata": {"annotations": {
        "meta.helm.sh/release-name": "other" if fault == "owner" else "loan",
        "meta.helm.sh/release-namespace": "test"}},
        "spec": {"minReplicas": 2, "maxReplicas": 5, "scaleTargetRef": {
            "kind": "Deployment", "name": "api", "apiVersion": "apps/v1"}}})

    def status(version, state, ns="test"):
        return json.dumps(dict(name="loan", namespace=ns, version=version, info=dict(status=state)))

    client.side_effect = [
        hpa, status(4, "deployed"),
        status(2, "failed" if fault == "failed" else "superseded",
               "wrong" if fault == "namespace" else "test"),
        None, status(5, "failed" if fault == "post" else "deployed"),
        None, None, None, hpa]
    if fault:
        with pytest.raises(SystemExit):
            deploy.release(opts)
        deploy.wait_for_api.assert_not_called()
    else:
        deploy.release(opts)
        assert deploy.wait_for_api.call_args.args[1:] == (2, 5)
        for name in ("customer", "admin"):
            client.assert_any_call("kubectl", "-n", "test", "rollout", "status",
                                   "deployment/" + name, "--timeout=5m")
    mutations = [c for c in client.call_args_list if c.args[:2] == ("helm", "rollback")]
    expected = call("helm", "rollback", "loan", "2", "-n", "test",
                    "--wait", "--wait-for-jobs", "--timeout", "15m")
    assert mutations == ([expected] if fault in (None, "post") else [])


def test_direct_account(opts, monkeypatch, tmp_path):
    opts.action, opts.account, opts.revision = "deploy", "123456789012", None
    monkeypatch.setattr(deploy, "ROOT", tmp_path)
    cloud = tmp_path / "infrastructure/cloud/aws"
    cloud.mkdir(parents=True)
    (cloud / "terraform.tfvars").touch()
    deploy.prepare_chart.side_effect = None
    deploy.prepare_chart.return_value = ([], {})
    deploy.terraform.side_effect = SystemExit("stop")
    with pytest.raises(SystemExit, match="stop"):
        deploy.release(opts)
    deploy.terraform.assert_called_once_with(["terraform", f"-chdir={cloud}"], "deploy",
                                            target=("aws", opts.account))
