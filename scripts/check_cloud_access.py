"""Read-only cloud identity checks for the current CLI configuration."""

import argparse
import re
import shutil
import subprocess

TOOLS = {"aws": "aws", "azure": "az", "gcp": "gcloud"}


TARGETS = {
    "aws": r"[0-9]{12}",
    "azure": r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}",
    "gcp": r"[a-z][a-z0-9-]{4,28}[a-z0-9]",
}
PLUGINS = {"azure": ("kubelogin",), "gcp": ("gke-gcloud-auth-plugin",)}


def check_executables(cloud):
    if cloud not in TOOLS:
        raise SystemExit("Unsupported cloud.")
    paths = {}
    # Bare names let which resolve Windows PATHEXT wrappers and POSIX binaries.
    for name in (TOOLS[cloud], *PLUGINS.get(cloud, ())):
        path = shutil.which(name)
        if not path:
            raise SystemExit(f"Missing executable {name} on PATH.")
        paths[name] = path
    return paths


def check_access(cloud, account):
    if cloud not in TARGETS or not isinstance(account, str) or not re.fullmatch(TARGETS[cloud], account):
        raise SystemExit("Invalid target ID.")
    tool = TOOLS[cloud]
    executable = check_executables(cloud)[tool]

    def query(*args):
        try:
            result = subprocess.run(
                [executable, *args], stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=30, check=True,
            )
            value = result.stdout.decode("utf-8").strip()
        except (OSError, subprocess.SubprocessError, UnicodeError):
            raise SystemExit(f"{tool} authentication or access check failed.") from None
        if not value or value.lower() in {"none", "null", "(unset)"} or len(value.splitlines()) != 1:
            raise SystemExit(f"{tool} returned no unambiguous identity.")
        return value

    if cloud == "aws":
        current = query("sts", "get-caller-identity", "--query", "Account",
                        "--output", "text", "--no-cli-pager", "--no-cli-auto-prompt")
    elif cloud == "azure":
        # Validate credentials and select only the subscription field inside az.
        current = query("account", "get-access-token", "--query", "subscription",
                        "--output", "tsv", "--only-show-errors").lower()
        account = account.lower()
    else:
        query("auth", "list", "--filter=status:ACTIVE", "--format=value(account)", "--quiet")
        current = query("config", "get-value", "project", "--quiet")

    if current != account:
        raise SystemExit(f"Active {cloud} target does not match --account.")
    if cloud == "gcp":
        # A cached active account alone does not prove credentials still work.
        # Keep user input out of Windows command wrappers.
        if query("projects", "describe", current, "--format=value(projectId)", "--quiet") != account:
            raise SystemExit("GCP project verification failed.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cloud", choices=TOOLS)
    parser.add_argument("--account", required=True, help="AWS account ID, Azure subscription ID or GCP project ID")
    args = parser.parse_args(argv)
    check_access(args.cloud, args.account)
    print(f"{args.cloud} account preflight passed.")


if __name__ == "__main__":
    main()
