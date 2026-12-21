"""Single-command provider rollout. Offline preview never loads credentials."""
import argparse
import base64
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from check_cloud_access import TARGETS
from uuid import uuid4

import yaml
import deploy

ROOT = deploy.ROOT
INFRA = ROOT / "infrastructure"
SCRIPTS = ROOT / "scripts"


def load_profile(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    allowed = {"account", "namespace", "registry", "storage_class", "storage_size", "min_api", "max_api"}
    if not isinstance(data, dict) or set(data) - allowed:
        raise ValueError("Invalid deployment profile")
    ns = data.get("namespace", "loan-advisor")
    if not re.fullmatch(r"[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", ns) or ns == "default" or ns.startswith("kube-"):
        raise ValueError("Invalid namespace")
    low, high = data["min_api"], data["max_api"]
    if type(low) != int or type(high) != int or not 1 <= low <= high <= 2147483647:
        raise ValueError("Invalid replica bounds")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{4,62}", data["account"]):
        raise ValueError("Invalid account")
    if data.get("storage_size") and not re.fullmatch(r"[1-9][0-9]*(Gi|Ti)", data["storage_size"]):
        raise ValueError("Use a positive Gi or Ti storage size")
    return dict(data, namespace=ns)


def options(cloud, action, cfg, values=None, runtime=None):
    return argparse.Namespace(cloud=cloud, action=action, namespace=cfg["namespace"], expected_account=cfg["account"],
                              min_api=cfg["min_api"], max_api=cfg["max_api"],
                              values=values, env_file=runtime,
                              storage_class=cfg.get("storage_class") if action == "release" else None,
                              storage_size=cfg.get("storage_size") if action == "release" else None)


def verify(cloud, tf, cfg):
    with tempfile.TemporaryDirectory() as tmp:
        client = deploy.cluster_runner(cloud, tf, tmp, cfg["account"])
        client(sys.executable, SCRIPTS / "verify_cloud.py", "--namespace", cfg["namespace"])


def enabled_config(cloud, cfg):
    root = INFRA / "cloud" / cloud
    if not (root / "terraform.tfvars").is_file():
        raise SystemExit("Configure the selected cloud's terraform.tfvars.")
    for tool in ("terraform", "helm", "kubectl", deploy.TOOLS[cloud]):
        if not shutil.which(tool):
            raise SystemExit("Missing executable " + tool)
    deploy.run(sys.executable, SCRIPTS / "check_cloud_access.py", cloud, "--account", cfg["account"])


def provision_storage(cloud, tf, cfg, manifest):
    if not manifest:
        return
    obj = yaml.safe_load(manifest)
    if (cloud != "gcp" or not isinstance(obj, dict) or obj.get("kind") != "StorageClass"
            or obj.get("apiVersion") != "storage.k8s.io/v1"
            or obj.get("provisioner") != "filestore.csi.storage.gke.io"
            or obj.get("metadata", {}).get("name") != cfg["storage_class"]
            or obj.get("reclaimPolicy") != "Retain"):
        raise SystemExit("Unexpected storage class from Terraform.")
    with tempfile.TemporaryDirectory() as tmp:
        client = deploy.cluster_runner(cloud, tf, tmp, cfg["account"])
        client("kubectl", "apply", "--server-side", "-f", "-", data=json.dumps(obj))


def configure(folder):
    files = {"launch.json": folder / "launch.json.example",
             "terraform.tfvars": folder / "terraform.tfvars.example",
             "release.yaml": INFRA / "release.example.yaml",
             "runtime.env": INFRA / "runtime.env.example"}
    for name, example in files.items():
        path = folder / name
        if not path.exists():
            with path.open("xb") as stream:
                path.chmod(0o600)
                stream.write(example.read_bytes())
    print(f"Review the four private settings files in {folder}. Existing files were preserved.")


def launch(cloud, action, minimum=None, maximum=None, revision=None):
    folder = INFRA / "cloud" / cloud
    profile = folder / "launch.json"
    example = INFRA / "release.example.yaml"
    if action not in ("configure", "check", "plan", "provision", "deploy", "scale", "verify", "rollback"):
        raise SystemExit("Unknown action.")
    if action == "configure":
        return configure(folder)
    if action == "check":
        cfg = load_profile(folder / "launch.json.example")
        deploy.release(options(cloud, "check", cfg, example))
        return
    if not profile.is_file():
        raise SystemExit(f"Configure {profile} from its example first.")
    cfg = load_profile(profile)
    if minimum is not None or maximum is not None:
        if action != "scale" or minimum is None or maximum is None or not 1 <= minimum <= maximum <= 2147483647:
            raise SystemExit("Supply both positive API bounds in increasing order for scale.")
        cfg.update(min_api=minimum, max_api=maximum)
    if not re.fullmatch(TARGETS[cloud], cfg["account"]):
        raise SystemExit("Invalid account ID for the selected cloud.")
    enabled_config(cloud, cfg)
    tf = ["terraform", f"-chdir={folder}"]
    if action == "provision":
        deploy.terraform(tf, "deploy", target=(cloud, cfg["account"]))
        return
    if action == "rollback":
        opts = options(cloud, "rollback", cfg)
        opts.revision = revision
        opts.min_api = opts.max_api = None
        deploy.release(opts)
        return verify(cloud, tf, cfg)
    if action in ("scale", "verify"):
        if action == "scale":
            deploy.release(options(cloud, "scale", cfg))
        else:
            deploy.terraform(tf, "verify")
        verify(cloud, tf, cfg)
        return

    values = folder / "release.yaml"
    runtime = folder / "runtime.env"
    if not values.is_file() or not runtime.is_file():
        raise SystemExit("Configure release.yaml and runtime.env in the selected provider directory.")
    data = deploy.read_env(runtime)
    chart = yaml.safe_load(values.read_text(encoding="utf-8-sig"))
    _, pod = deploy.prepare_chart(options(cloud, "check", cfg, values))
    deploy.check_worker_secrets(pod, data)
    url = base64.b64decode(data["DATABASE_URL"]).decode()
    db = urlsplit(url)
    if db.scheme != "postgresql+asyncpg" or not db.hostname or not db.username or not db.password or len(db.path) <= 1:
        raise SystemExit("Use a complete postgresql+asyncpg application URL.")
    if action == "plan":
        deploy.terraform(tf, "plan")
        return
    deploy.run("docker", "info", "--format", "{{.ServerVersion}}", capture=True)
    deploy.terraform(tf, "deploy", target=(cloud, cfg["account"]))
    outputs = json.loads(deploy.run(*tf, "output", "-json", capture=True, sensitive=True))

    def output(key):
        return outputs.get(key, {}).get("value")

    registry = cfg.get("registry") or output("image_registry")
    use_managed_class = not cfg.get("storage_class")
    cfg["storage_class"] = cfg.get("storage_class") or output("storage_class")
    if not registry or not cfg["storage_class"]:
        raise SystemExit("Set registry and storage_class or enable the corresponding Terraform resources.")
    if use_managed_class and cloud == "gcp" and output("storage_class_manifest"):
        size = cfg.setdefault("storage_size", "1Ti")
        if size.endswith("Gi") and int(size[:-2]) < 1024:
            raise SystemExit("Provision at least 1Ti for the standard Filestore class.")
    if use_managed_class:
        provision_storage(cloud, tf, cfg, output("storage_class_manifest"))
    if db.hostname == "database.internal.invalid":
        host = output("database_host")
        if not host or not re.fullmatch(r"[A-Za-z0-9.-]+", host):
            raise SystemExit("Missing managed database_host output.")
        url = url.replace("@database.internal.invalid", "@" + host, 1)
        if urlsplit(url).hostname != host.lower():
            raise SystemExit("Database host substitution failed.")
        data["DATABASE_URL"] = base64.b64encode(url.encode()).decode()
    if cloud == "aws" and registry.split(".")[0] != cfg["account"]:
        raise SystemExit("ECR registry does not match the selected AWS account.")
    if cloud == "gcp" and registry.split("/")[1:2] != [cfg["account"]]:
        raise SystemExit("Artifact Registry does not match the selected project.")
    with tempfile.TemporaryDirectory() as temp:
        image_file = Path(temp) / "images.yaml"
        tag = "release-" + uuid4().hex
        deploy.run(sys.executable, SCRIPTS / "publish_images.py", cloud, "--registry", registry,
                   "--tag", tag, "--output", image_file)
        chart["images"] = yaml.safe_load(image_file.read_text(encoding="utf-8"))["images"]
        generated = Path(temp) / "release.yaml"
        generated.write_text(yaml.safe_dump(chart), encoding="utf-8")
        secret = Path(temp) / "runtime.env"
        with secret.open("x", encoding="utf-8") as stream:
            secret.chmod(0o600)
            for key, value in data.items():
                stream.write(key + "=" + base64.b64decode(value).decode() + "\n")
        deploy.release(options(cloud, "release", cfg, generated, secret))
    verify(cloud, tf, cfg)


def panel():
    """Small local launcher. Credentials stay in the provider CLI and private files."""
    import tkinter as tk
    from tkinter import ttk, messagebox
    root = tk.Tk()
    root.title("Loan Advisor | Cloud deployment")
    frame = ttk.Frame(root, padding=22)
    frame.grid()
    provider = tk.StringVar(value="aws")
    status = tk.StringVar(value="Select a cloud. Commands run in the launching terminal.")
    identity = tk.StringVar()
    bounds = [tk.StringVar(), tk.StringVar()]
    controls = []

    def refresh(*_):
        try:
            config = load_profile(INFRA / "cloud" / provider.get() / "launch.json")
            identity.set(config["account"] + "  /  " + config["namespace"])
            for var, key in zip(bounds, ("min_api", "max_api")):
                var.set(str(config[key]))
        except (KeyError, ValueError, OSError, TypeError):
            identity.set("No valid launch.json. Configure the selected cloud first.")
            for var in bounds:
                var.set("")

    def start(action):
        cmd = [sys.executable, str(Path(__file__).resolve()), provider.get(), action]
        if action == "scale":
            try:
                lo, hi = [int(var.get()) for var in bounds]
                if not 1 <= lo <= hi <= 2147483647:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Invalid range", "Enter positive API replica counts in ascending order.")
                return
            cmd.extend(["--min-api", str(lo), "--max-api", str(hi)])
        if action in ("deploy", "scale", "provision"):
            if not messagebox.askyesno("Confirm cloud change", f"{action.upper()} on {provider.get()} - {identity.get()}?\nThis can incur charges."):
                return
        job = subprocess.Popen(cmd, cwd=ROOT)
        for item in controls:
            item.state(["disabled"])
        status.set(f"Running {action} on {provider.get()}...")
        def poll():
            if job.poll() is None:
                root.after(350, poll)
                return
            for item in controls:
                item.state(["!disabled"])
            status.set(f"{action.capitalize()} finished." if job.returncode == 0 else "Stopped. See terminal for details.")
            if action == "configure":
                refresh()
        poll()

    ttk.Label(frame, text="Loan Advisor", font=("Arial", 18, "bold")).grid(row=0, columnspan=4, sticky="w")
    for i, cloud in enumerate(("aws", "gcp", "azure")):
        r = ttk.Radiobutton(frame, text=cloud.upper(), variable=provider, value=cloud)
        r.grid(row=1, column=i, pady=10, sticky="w")
        controls.append(r)
    ttk.Label(frame, textvariable=identity).grid(row=2, columnspan=4, sticky="w", pady=6)
    for i, name in enumerate(("configure", "check", "plan", "provision", "deploy", "verify")):
        button = ttk.Button(frame, text=name.capitalize(), command=lambda a=name: start(a))
        button.grid(row=3+i//3, column=i%3, sticky="ew", padx=3, pady=4)
        controls.append(button)
    for i, (var, title) in enumerate(zip(bounds, ("Minimum API pods", "Maximum API pods"))):
        ttk.Label(frame, text=title).grid(row=5, column=i, padx=4, pady=4)
        entry = ttk.Entry(frame, textvariable=var, width=15)
        entry.grid(row=6, column=i)
        controls.append(entry)
    scale = ttk.Button(frame, text="Scale API", command=lambda: start("scale"))
    scale.grid(row=6, column=2)
    controls.append(scale)
    ttk.Label(frame, textvariable=status).grid(row=7, columnspan=4, sticky="w", pady=14)
    provider.trace_add("write", refresh)
    refresh()
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) == 1:
        panel()
        sys.exit(0)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cloud", choices=deploy.TOOLS)
    cli.add_argument("action", choices=("configure", "check", "plan", "provision", "deploy", "scale", "verify", "rollback"))
    cli.add_argument("--min-api", type=int)
    cli.add_argument("--max-api", type=int)
    cli.add_argument("--revision", type=int)
    args = cli.parse_args()
    if (args.action == "rollback") != (args.revision is not None):
        cli.error("--revision is required exclusively for rollback")
    try:
        launch(args.cloud, args.action, args.min_api, args.max_api, args.revision)
    except subprocess.CalledProcessError as exc:
        sys.exit(f"Cloud operation failed with exit code {exc.returncode}.")
    except (KeyError, TypeError, ValueError, OSError, yaml.YAMLError) as exc:
        sys.exit(f"Invalid or missing cloud input ({type(exc).__name__}). Check the provider profile and tools.")
