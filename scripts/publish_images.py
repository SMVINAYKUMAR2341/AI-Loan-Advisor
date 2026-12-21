"""Publish a linux/amd64 release using an authenticated provider CLI."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PART = r"[a-z0-9]+(?:[._-][a-z0-9]+)*"
PREFIXES = {
    "aws": rf"[0-9]{{12}}\.dkr\.ecr\.(?P<region>[a-z]{{2}}(?:-[a-z]+)+-[0-9]+)\.amazonaws\.com(?:\.cn)?(?:/{PART})*",
    "azure": rf"(?P<acr>[a-z0-9]{{5,50}})(?:-[a-z0-9]+)?\.azurecr\.io(?:/{PART})*",
    "gcp": rf"[a-z]+(?:-[a-z0-9]+)*-docker\.pkg\.dev/[a-z][a-z0-9-]{{4,28}}[a-z0-9]/{PART}(?:/{PART})*",
}


def credentials(cloud, match):
    if cloud == "aws":
        return "AWS", ["aws", "ecr", "get-login-password", "--region", match["region"]]
    if cloud == "azure":
        return "00000000-0000-0000-0000-000000000000", [
            "az", "acr", "login", "--name", match["acr"], "--expose-token",
            "--output", "json", "--only-show-errors",
        ]
    return "oauth2accesstoken", ["gcloud", "auth", "print-access-token"]


def run(command, **kwargs):
    executable = shutil.which(command[0])
    if not executable:
        raise OSError(f"Missing required executable {command[0]}")
    return subprocess.run([executable, *command[1:]], cwd=ROOT, check=True, **kwargs)


def publish(images, host, username, command, dry):
    builds = []
    for name, image in images.items():
        flags = ["-f", "Dockerfile"] if name == "api" else [
            "-f", "frontend/Dockerfile", "--build-arg", f"PORTAL={name}",
        ]
        build = ["docker", "build", "--platform", "linux/amd64", *flags, "-t", image, "."]
        builds.append(build)

    if dry:
        for build in builds:
            print(*build)
        print(*command, "-> docker login", host, "--username", username, "--password-stdin")
        for image in images.values():
            print("docker push", image)
        return

    with tempfile.TemporaryDirectory() as config:
        # A nonempty auth map prevents Docker auto-selecting a persistent OS keychain.
        Path(config, "config.json").write_text('{"auths":{"unused.invalid":{}}}', encoding="ascii")
        env = dict(os.environ, DOCKER_CONFIG=config)
        for build in builds:
            run(build, env=env)
        token = run(command, capture_output=True, env=env).stdout.strip()
        if command[0] == "az":
            try:
                result = json.loads(token)
                if result["loginServer"].lower() != host:
                    raise ValueError
                token = result["accessToken"].encode("ascii")
            except (ValueError, TypeError, KeyError, AttributeError):
                raise ValueError("Invalid Azure registry or token response") from None
        if not re.fullmatch(rb"[!-~]+", token):
            raise ValueError("Provider returned an invalid token")
        run(["docker", "login", host, "--username", username, "--password-stdin"],
            input=token + b"\n", env=env, capture_output=True)
        for image in images.values():
            run(["docker", "push", image], env=env)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cloud", choices=PREFIXES)
    parser.add_argument("--registry", required=True, help="Provider registry prefix without scheme")
    parser.add_argument("--tag", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true", help="Print plan and write preview values offline")
    args = parser.parse_args(argv)
    prefix = args.registry.removesuffix("/")
    match = re.fullmatch(PREFIXES[args.cloud], prefix)
    if not match or args.tag == "latest" or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", args.tag):
        parser.error("Invalid provider registry prefix or Docker tag")
    images = {name: f"{prefix}/loan-{name}:{args.tag}" for name in ("api", "customer", "admin")}
    values = "images:\n" + "".join(f"  {key}: {image}\n" for key, image in images.items())
    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=args.output.parent) as staging:
            pending = Path(staging, "values.yaml")
            pending.write_text(values, encoding="utf-8")
            publish(images, prefix.split("/")[0], *credentials(args.cloud, match), args.dry_run)
            pending.replace(args.output)
    except subprocess.CalledProcessError as exc:
        parser.exit(1, f"{Path(exc.cmd[0]).name} {exc.cmd[1]} failed (exit {exc.returncode})\n")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
