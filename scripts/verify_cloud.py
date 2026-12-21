"""Private deployment smoke checks using kubectl's current context and KUBECONFIG."""
import argparse
import json
import queue
import re
import subprocess
import threading
from contextlib import contextmanager
from http.client import HTTPConnection

HOST = "127.0.0.1"
PORTALS = {
    "customer": (b"<title>LoanAdvisor", "/api/user/me"),
    "admin": (b"<title>LoanAdmin", "/api/admin/profile"),
}


class Failure(Exception):
    """Only static check names may be displayed."""


def require(ok, check):
    if not ok:
        raise Failure(check)


def fetch(cmd, *args):
    result = subprocess.run([*cmd, "get", *args, "-o", "json"], timeout=30,
                            capture_output=True, check=True)
    return json.loads(result.stdout)


def healthy(resource, condition):
    return any(c["type"] == condition and c["status"] == "True"
               for c in resource["status"].get("conditions", []))


WORKERS = {"prediction": "PREDICTION_SERVICE_URL", "ocr": "OCR_SERVICE_URL",
           "pdf": "PDF_WORKER_URL", "reminders": None}


def rollout(resource, label):
    metadata = resource["metadata"]
    status = resource.get("status", {})
    desired = resource["spec"]["replicas"]
    require(not metadata.get("deletionTimestamp") and desired > 0
            and status.get("observedGeneration") == metadata["generation"]
            and all(status.get(key) == desired for key in
                    ("replicas", "updatedReplicas", "readyReplicas", "availableReplicas")),
            label + " rollout")
    return desired


def cluster(cmd, required=(), autoscaled=()):
    deployments = {d["metadata"]["name"]: d for d in fetch(cmd, "deployments")["items"]}
    hpas = {h["metadata"]["name"]: h for h in fetch(cmd, "hpa")["items"]}
    api = deployments["api"]
    release = api["metadata"]["annotations"]["meta.helm.sh/release-name"]
    containers = api["spec"]["template"]["spec"]["containers"]
    env = {e["name"] for c in containers if c["name"] == "api" for e in c.get("env", [])}
    core = ("api", *PORTALS)
    pods = fetch(cmd, "pods", "-l", "app in (api,customer,admin)")["items"]
    checks = [(name, name, True) for name in core]
    for role, key in WORKERS.items():
        name = release + "-" + role
        if (name in deployments or name in hpas or key in env
                or role in required or role in autoscaled):
            checks.append((name, role, name in hpas or role in autoscaled))

    for name, label, scaling in checks:
        require(name in deployments, label + " deployment")
        desired = rollout(deployments[name], label)
        if scaling:
            require(name in hpas, label + " autoscaling")
            hpa = hpas[name]
            spec = hpa["spec"]
            target = spec["scaleTargetRef"]
            require(not hpa["metadata"].get("deletionTimestamp")
                    and target["kind"] == "Deployment" and target["name"] == name
                    and 1 <= spec.get("minReplicas", 1) <= desired <= spec["maxReplicas"]
                    and healthy(hpa, "AbleToScale") and healthy(hpa, "ScalingActive"),
                    label + " autoscaling")
        if name in core:
            active = [p for p in pods if p["metadata"]["labels"]["app"] == name
                      and not p["metadata"].get("deletionTimestamp")]
            require(len(active) >= desired
                    and all(p["status"]["phase"] == "Running" and healthy(p, "Ready")
                            for p in active), label + " pods")


@contextmanager
def forward(cmd, name):
    # Let kubectl allocate a port atomically. Drain output without logging it.
    ports = queue.Queue()

    def read_port(stream):
        for line in stream:
            match = re.match(rb"Forwarding from 127\.0\.0\.1:(\d+) ->", line)
            if match:
                ports.put(int(match[1]))
        ports.put(None)

    with subprocess.Popen([*cmd, "port-forward", "--address", HOST,
                           "service/" + name, ":8080"], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL) as proc:
        try:
            threading.Thread(target=read_port, args=(proc.stdout,), daemon=True).start()
            port = ports.get(timeout=30)
            require(port and 0 < port <= 65535 and proc.poll() is None, name + " port-forward")
            yield port
            require(proc.poll() is None, name + " port-forward")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def request(port, path, payload=None):
    # Direct connections bypass ambient proxies, cookies and redirect handling.
    conn = HTTPConnection(HOST, port, timeout=20)
    try:
        headers = {"X-Forwarded-Proto": "https"}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload)
        conn.request("POST" if body else "GET", path, body, headers)
        response = conn.getresponse()
        return response.status, response.read(262144) if response.status == 200 else b""
    finally:
        conn.close()


def portal(port, name, ml):
    title, protected = PORTALS[name]
    require(request(port, "/healthz")[0] == 204, name + " nginx")
    status, body = request(port, "/")
    require(status == 200 and title in body, name + " HTML")
    status, body = request(port, "/api/readyz")
    ready = json.loads(body) if status == 200 else {}
    require(ready.get("status") == "ready" and ready.get("database") == "connected",
            name + " readiness")
    require(request(port, protected)[0] in (401, 403), name + " anonymous denial")
    if ml:
        status, body = request(port, "/api/predict-loan",
                               {"applicant_income": 60000, "loan_amount": 100, "loan_term": 24})
        result = json.loads(body) if status == 200 else {}
        require(result.get("status") == "PENDING_REVIEW"
                and type(result.get("confidence")) in (float, int)
                and 0 <= result["confidence"] <= 100, "synthetic prediction")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--namespace", default="loan-advisor")
    parser.add_argument("--ml", "--synthetic-ml", action="store_true",
                        help="Run one synthetic prediction via the customer portal")
    parser.add_argument("--context", help="Use this kubectl context without changing the default")
    parser.add_argument("--require-worker", action="append", choices=WORKERS, default=[])
    parser.add_argument("--require-worker-hpa", action="append", default=[],
                        choices=[role for role, key in WORKERS.items() if key])
    args = parser.parse_args(argv)
    cmd = ["kubectl", "--namespace=" + args.namespace]
    if args.context is not None:
        if not args.context.strip():
            parser.error("context cannot be empty")
        cmd.append("--context=" + args.context)
    stage = "Kubernetes"
    try:
        cluster(cmd, args.require_worker, args.require_worker_hpa)
        for stage in PORTALS:
            with forward(cmd, stage) as port:
                portal(port, stage, args.ml and stage == "customer")
    except Failure as exc:
        print("FAIL", exc)
        return 1
    except Exception:
        # Never expose subprocess diagnostics, HTTP content or parser errors.
        print("FAIL", stage)
        return 1
    print("PASS deployments, pods, autoscaling, both portals, readiness, anonymous denial"
          + (", synthetic ML" if args.ml else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
