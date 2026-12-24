"""One release per dedicated namespace. Chart checks use PyYAML (backend requirements)."""
import argparse
import base64
from functools import partial
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
CHART = ROOT / "infrastructure/chart"
TOOLS = {"aws": "aws", "gcp": "gcloud", "azure": "az"}
# Match the three Terraform outputs exactly. Never pass arbitrary CLI flags from state.
CREDENTIALS = {
    "aws": r"aws eks update-kubeconfig --region ([a-z]{2}(?:-[a-z]+)+-[0-9]+) --name (?P<name>[a-z][a-z0-9-]{0,38})",
    "gcp": (r"gcloud container clusters get-credentials (?P<name>[a-z][a-z0-9-]{0,23}) "
            r"--region ([a-z]+-[a-z]+[0-9]+) --project ([a-z][a-z0-9-]{4,28}[a-z0-9])"),
    "azure": (r"az aks get-credentials --subscription [a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12} "
              r"--resource-group (?P<name>[a-z][a-z0-9-]{1,38}[a-z0-9])-rg --name (?P=name) --format exec"),
}
REQUIRED = {"DATABASE_URL", "JWT_SECRET_KEY", "FIELD_ENCRYPTION_KEYS", "CORS_ORIGINS",
            "CORS_ORIGIN_REGEX", "PARTICIPANT_SMTP_HOST", "PARTICIPANT_SMTP_USER",
            "PARTICIPANT_SMTP_PASSWORD", "PARTICIPANT_SMTP_FROM"}


def run(*args, capture=False, data=None, env=None, sensitive=False):
    result = subprocess.run(list(map(str, args)), cwd=ROOT, input=data, text=True,
                            encoding="utf-8", errors="replace", check=True, env=env,
                            stdout=subprocess.PIPE if capture or sensitive else None,
                            stderr=subprocess.PIPE if sensitive else None)
    return result.stdout.strip() if capture else None


def read_env(path):
    # Plain KEY=value only. A bare key must never import the runner's environment.
    data = {}
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or key in data:
            raise SystemExit(f"Invalid or duplicate runtime entry at line {number}. Use KEY=value.")
        data[key] = base64.b64encode(value.encode()).decode()
    validate_secret(data)
    return data


def validate_secret(data):
    missing = sorted(key for key in REQUIRED if not base64.b64decode(data.get(key, "")).strip())
    if missing:
        raise SystemExit("Missing runtime settings: " + ", ".join(missing))


def cluster_runner(cloud, tf, directory, account=None):
    command = run(*tf, "output", "-raw", "kubeconfig_command", capture=True)
    match = re.fullmatch(CREDENTIALS[cloud], command)
    if not match or match["name"] != run(*tf, "output", "-raw", "cluster_name", capture=True):
        raise SystemExit("Unexpected Terraform cluster or credential command.")
    if account and ((cloud == "gcp" and match[3] != account) or
                    (cloud == "azure" and command.split()[4].lower() != account.lower())):
        raise SystemExit("Terraform credential command targets another account.")
    config = Path(directory) / "config"
    # Avoid inherited Helm overrides, in-cluster credentials and the user's default context.
    env = {k: v for k, v in os.environ.items() if not k.startswith("HELM_KUBE") and
           k not in {"KUBERNETES_MASTER", "KUBERNETES_SERVICE_HOST", "KUBERNETES_SERVICE_PORT"}}
    env["KUBECONFIG"] = str(config)
    client = partial(run, env=env)
    tool, *args = command.split()
    if cloud == "azure":
        args.extend(["--file", config])
    # Windows gcloud and az may be .cmd launchers.
    client(shutil.which(tool), *args)
    if not config.is_file() or not config.stat().st_size:
        raise SystemExit("Cloud CLI did not create the temporary kubeconfig.")
    context = client("kubectl", "config", "current-context", capture=True)
    if cloud == "aws":
        owner = re.escape(account) if account else r"[0-9]{12}"
        expected = rf"arn:aws:eks:{match[1]}:{owner}:cluster/{match['name']}"
    elif cloud == "gcp":
        expected = f"gke_{match[3]}_{match[2]}_{match['name']}"
    else:
        expected = match["name"]
    if not re.fullmatch(expected, context):
        raise SystemExit("Unexpected Kubernetes context. Aborting before cluster changes.")
    print(f"Using Kubernetes context {context}", flush=True)
    return client


def get_hpa(k, ns):
    raw = k("get", "hpa", "api", "--ignore-not-found", "-o", "json", capture=True)
    if not raw:
        return None
    obj = json.loads(raw)
    annotations = obj["metadata"].get("annotations", {})
    if (annotations.get("meta.helm.sh/release-name") != "loan" or
            annotations.get("meta.helm.sh/release-namespace") != ns or
            obj["spec"]["scaleTargetRef"] != {"apiVersion": "apps/v1", "kind": "Deployment", "name": "api"}):
        raise SystemExit("The API autoscaler does not belong to this loan release.")
    return obj


def scale(k, opts, hpa):
    if not hpa:
        raise SystemExit("No installed API autoscaler in this namespace.")
    spec = hpa["spec"]
    low = opts.min_api if opts.min_api is not None else spec["minReplicas"]
    high = opts.max_api if opts.max_api is not None else spec["maxReplicas"]
    if low > high:
        raise SystemExit("Check --min-api and --max-api against the installed range.")
    # A Helm upgrade here could roll out unrelated chart changes without migration.
    # The resource version makes concurrent edits fail instead of overwriting them.
    patch = {"metadata": {"resourceVersion": hpa["metadata"]["resourceVersion"]},
             "spec": {"minReplicas": low, "maxReplicas": high}}
    k("patch", "hpa", "api", "--type=merge", "-p", json.dumps(patch))
    return low, high


def wait_for_capacity(k, name, low, high):
    # Rollout status alone can succeed before the HPA has reconciled the new minimum.
    k("wait", "--for=condition=ScalingActive", f"hpa/{name}", "--timeout=5m")
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        deployment = json.loads(k("get", "deployment", name, "-o", "json", capture=True))
        if (low <= deployment["spec"]["replicas"] <= high
                and deployment.get("status", {}).get("availableReplicas", 0) >= low):
            k("rollout", "status", f"deployment/{name}", "--timeout=5m")
            return
        time.sleep(5)
    raise SystemExit(f"{name} capacity did not converge. Check metrics and worker capacity.")


def prepare_chart(opts, installed=None, preflight=False):
    try:
        import yaml
    except ImportError:
        raise SystemExit("Install PyYAML from backend/requirements.txt for chart validation.")
    config = (opts.values or ROOT / "infrastructure/release.yaml").resolve()
    if not config.is_file():
        raise SystemExit("Provide release values copied from infrastructure/release.example.yaml")
    try:
        values = yaml.safe_load(config.read_text(encoding="utf-8-sig"))
    except yaml.YAMLError:
        raise SystemExit("Invalid YAML in release values.")
    if not isinstance(values, dict):
        raise SystemExit("Expected a mapping of release values.")
    args = ["-n", opts.namespace, "-f", config]
    # Explicit CLI and values-file settings take precedence over the live HPA.
    for key, flag, field in (("minApi", opts.min_api, "minReplicas"),
                             ("maxApi", opts.max_api, "maxReplicas")):
        if flag is not None:
            args.extend(["--set", f"{key}={flag}"])
        elif installed and key not in values:
            args.extend(["--set", f"{key}={installed['spec'][field]}"])
    # For an upgrade, wait for the live HPA before deciding if a single override
    # fits the other bound. Never install these provisional lint values.
    if preflight:
        low = opts.min_api if opts.min_api is not None else values.get("minApi")
        high = opts.max_api if opts.max_api is not None else values.get("maxApi")
        if low is not None and high is None:
            args.extend(["--set", f"maxApi={low}"])
        elif high is not None and low is None:
            args.extend(["--set", f"minApi={high}"])
    run("helm", "lint", CHART, *args)
    rendered = run("helm", "template", "loan", CHART, *args, capture=True)
    if opts.action != "check" and "registry.invalid" in rendered:
        raise SystemExit("Configure real release images for all three services.")
    api = next(o for o in yaml.safe_load_all(rendered) if o and o["kind"] == "Deployment"
               and o["metadata"]["name"] == "api")
    return args, api["spec"]["template"]["spec"]


def check_worker_secrets(pod, data):
    if data is None:
        return
    names = {e["name"] for e in pod["containers"][0].get("env", [])}
    for key, urls in (("COMPUTE_SERVICE_TOKEN", {"PREDICTION_SERVICE_URL", "OCR_SERVICE_URL"}),
                      ("PDF_WORKER_TOKEN", {"PDF_WORKER_URL"})):
        if names & urls or any(data.get(url) for url in urls):
            token = base64.b64decode(data.get(key, ""))
            if len(token) < 32 or not token.isascii() or not token.isprintable() or token.strip() != token:
                raise SystemExit(f"Use a random printable ASCII {key} of at least 32 characters.")


def prerequisites(client, k, opts, pod, data):
    ns = opts.namespace
    secret = pod["containers"][0]["envFrom"][0]["secretRef"]["name"]
    claim = next(v["persistentVolumeClaim"]["claimName"] for v in pod["volumes"] if v["name"] == "storage")
    client("kubectl", "apply", "--server-side", "-f", "-", data=json.dumps(
        {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns}}))
    for ref in pod.get("imagePullSecrets", []):
        k("get", "secret", ref["name"], "-o", "name")
    if data is None:
        existing = json.loads(k("get", "secret", secret, "-o", "json", capture=True, sensitive=True))
        validate_secret(existing.get("data", {}))
        check_worker_secrets(pod, existing.get("data", {}))
    if opts.storage_class:
        pvc = {"apiVersion": "v1", "kind": "PersistentVolumeClaim",
               "metadata": {"name": claim, "namespace": ns},
               "spec": {"storageClassName": opts.storage_class, "accessModes": ["ReadWriteMany"],
                        "resources": {"requests": {"storage": opts.storage_size or "100Gi"}}}}
        k("apply", "--server-side", "-f", "-", data=json.dumps(pvc))
    pvc = json.loads(k("get", "pvc", claim, "-o", "json", capture=True))
    # Pending is valid for storage classes using WaitForFirstConsumer.
    if ("ReadWriteMany" not in pvc["spec"]["accessModes"] or
            pvc["spec"].get("volumeMode") == "Block" or pvc["metadata"].get("deletionTimestamp") or
            pvc.get("status", {}).get("phase") == "Lost"):
        raise SystemExit("Provide a usable ReadWriteMany filesystem claim.")
    if data is not None:
        obj = {"apiVersion": "v1", "kind": "Secret", "type": "Opaque",
               "metadata": {"name": secret, "namespace": ns}, "data": data}
        k("apply", "--server-side", "-f", "-", data=json.dumps(obj), sensitive=True)


def terraform(tf, action, *, target=None):
    run(*tf, "init", "-input=false", *(["-backend=false"] if action == "check" else []))
    run(*tf, "validate")
    if action not in ("plan", "deploy"):
        return
    with tempfile.TemporaryDirectory() as temp:
        plan = Path(temp) / "release.plan"
        run(*tf, "plan", "-input=false", "-out=" + str(plan))
        if action == "deploy":
            changes = json.loads(run(*tf, "show", "-json", plan, capture=True))
            if target:
                cloud, account = target
                variables = changes["variables"]
                key = {"aws": "operator_role_arn", "azure": "subscription_id", "gcp": "project_id"}[cloud]
                value = variables[key]["value"]
                if cloud == "aws":
                    value = value.split(":")[4]
                if value.lower() != account.lower():
                    raise SystemExit("Terraform plan is for another account.")
            safe = (["no-op"], ["read"], ["create"], ["update"])
            if any(r["change"]["actions"] not in safe for r in changes["resource_changes"]):
                raise SystemExit("Plan includes deletion, replacement or unsupported actions. Review separately.")
            run(*tf, "apply", "-input=false", plan)


def rollback(client, k, ns, revision):
    def status(*flags):
        obj = json.loads(client("helm", "status", "loan", "-n", ns, "-o", "json",
                                *flags, capture=True, sensitive=True))
        if obj["name"] != "loan" or obj["namespace"] != ns:
            raise SystemExit("Unexpected Helm release or namespace.")
        return obj["version"], obj["info"]["status"]

    current, state = status()
    if state not in ("deployed", "failed") or revision >= current:
        raise SystemExit("Choose an earlier revision of a deployed or failed release.")
    version, state = status("--revision", str(revision))
    if version != revision or state not in ("superseded", "deployed"):
        raise SystemExit("Target revision was not successfully deployed.")
    client("helm", "rollback", "loan", str(revision), "-n", ns,
           "--wait", "--wait-for-jobs", "--timeout", "15m")
    if status() != (current + 1, "deployed"):
        raise SystemExit("Unexpected Helm revision or status after rollback.")
    for name in ("customer", "admin"):
        k("rollout", "status", f"deployment/{name}", "--timeout=5m")


def release(opts):
    cloud = ROOT / "infrastructure/cloud" / opts.cloud
    ns = opts.namespace
    action = opts.action
    if (not re.fullmatch("[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", ns)
            or ns == "default" or ns.startswith("kube-")):
        raise SystemExit("Use a dedicated lowercase namespace.")
    bounds = (opts.min_api, opts.max_api)
    if (any(n is not None and not 1 <= n <= 2147483647 for n in bounds)
            or (None not in bounds and opts.min_api > opts.max_api)):
        raise SystemExit("Check --min-api and --max-api.")
    revision = getattr(opts, "revision", None)
    account = getattr(opts, "account", None)
    if action == "rollback":
        if type(revision) is not int or not 1 <= revision <= 2147483647:
            raise SystemExit("Rollback requires a positive --revision.")
        if bounds != (None, None) or opts.values or opts.env_file or opts.storage_class or opts.storage_size:
            raise SystemExit("Rollback accepts only --namespace and --revision.")
    elif revision is not None:
        raise SystemExit("--revision requires rollback.")
    if account is not None and (action != "deploy" or not account.strip()):
        raise SystemExit("--account requires deploy and a nonempty account.")
    if opts.storage_size and not opts.storage_class:
        raise SystemExit("--storage-size requires --storage-class.")
    if action == "scale" and (bounds == (None, None) or opts.values or opts.env_file or opts.storage_class):
        raise SystemExit("Scale accepts replica bounds only. Specify --min-api and/or --max-api.")
    if action in ("plan", "deploy") and not (cloud / "terraform.tfvars").is_file():
        raise SystemExit("Configure provider terraform.tfvars first.")
    tools = ["terraform"]
    if action != "scale":
        tools.append("helm")
    if action not in ("check", "plan"):
        tools.extend(["kubectl", TOOLS[opts.cloud]])
    for tool in tools:
        if not shutil.which(tool):
            raise SystemExit(f"Missing executable {tool}")
    data = read_env(opts.env_file) if opts.env_file else None
    if action not in ("scale", "rollback"):
        args, pod = prepare_chart(opts, preflight=action in ("deploy","release"))
    tf = ["terraform", f"-chdir={cloud}"]
    terraform(tf, action, target=(opts.cloud, account) if account else None)
    if action in ("check", "plan"):
        return
    with tempfile.TemporaryDirectory() as directory:
        owner = getattr(opts, "expected_account", None) or account
        client = cluster_runner(opts.cloud, tf, directory, owner) if owner else cluster_runner(opts.cloud, tf, directory)
        k = partial(client, "kubectl", "-n", ns)
        hpa = get_hpa(k, ns)
        if action == "scale":
            low, high = scale(k, opts, hpa)
            k("get", "deployment/api", "hpa/api")
        else:
            if action == "rollback":
                if not hpa:
                    raise SystemExit("Missing loan API autoscaler in this namespace.")
                rollback(client, k, ns, revision)
            else:
                args, pod = prepare_chart(opts, hpa)
                check_worker_secrets(pod, data)
                prerequisites(client, k, opts, pod, data)
                client("helm", "upgrade", "--install", "loan", CHART, *args,
                       "--set-string", "rollout=" + uuid4().hex, "--atomic", "--timeout", "15m")
            k("get", "deploy,hpa,pvc,ingress")
            live = get_hpa(k, ns)
            if not live:
                raise SystemExit("Helm completed but the API autoscaler is missing.")
            low, high = live["spec"]["minReplicas"], live["spec"]["maxReplicas"]
        wait_for_capacity(k, "api", low, high)
        if action != "scale":
            # Helm readiness alone can succeed with one pod and an inactive HPA.
            autoscalers = json.loads(k("get", "hpa", "-o", "json", capture=True))
            for item in autoscalers["items"]:
                owner = item["metadata"].get("annotations", {})
                if (owner.get("meta.helm.sh/release-name") != "loan"
                        or owner.get("meta.helm.sh/release-namespace") != ns):
                    continue
                name = item["metadata"]["name"]
                if name == "api":
                    continue
                spec = item["spec"]
                if spec["scaleTargetRef"] != {"apiVersion": "apps/v1", "kind": "Deployment", "name": name}:
                    raise SystemExit(f"Unexpected autoscaler target for {name}.")
                wait_for_capacity(k, name, spec["minReplicas"], spec["maxReplicas"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cloud", choices=TOOLS)
    cli.add_argument("action", choices=["check", "plan", "deploy", "release", "scale", "rollback"])
    cli.add_argument("--revision", type=int, help="Earlier Helm revision for rollback")
    cli.add_argument("--account", help="Expected Terraform account, subscription or project for deploy")
    cli.add_argument("--namespace", default="loan-advisor")
    cli.add_argument("--values", type=Path)
    cli.add_argument("--env-file", type=Path)
    cli.add_argument("--storage-class")
    cli.add_argument("--storage-size", help="RWX claim size with --storage-class (default 100Gi)")
    cli.add_argument("--min-api", type=int)
    cli.add_argument("--max-api", type=int)
    try:
        release(cli.parse_args())
    except subprocess.CalledProcessError as error:
        sys.exit(f"{error.cmd[0]} failed with exit code {error.returncode}.")
    except (OSError, KeyError, ValueError) as error:
        sys.exit(f"Release stopped ({type(error).__name__}). Check input files and CLI responses.")
