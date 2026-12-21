"""Build and push a matching release of all three images."""
import argparse
from pathlib import Path
import re
import subprocess

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("registry",help="Registry and project path, without a URL scheme")
parser.add_argument("tag",help="Unique release tag")
parser.add_argument("--push",action="store_true")
args = parser.parse_args()
if not re.fullmatch(r"[a-z0-9][a-z0-9:/_.-]+",args.registry) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}",args.tag):
    parser.error("Invalid image registry or tag")
images = {}
for name in ("api","customer","admin"):
    image = f"{args.registry.rstrip('/')}/loan-{name}:{args.tag}"
    images[name] = image
    flags = [] if name=="api" else ["-f","frontend/Dockerfile","--build-arg","PORTAL="+name]
    subprocess.run(["docker","build","--platform","linux/amd64",*flags,"-t",image,"."],check=True,cwd=root)
if args.push:
    for image in images.values():
        subprocess.run(["docker","push",image],check=True)
print("images:")
for name,image in images.items():
    print(f"  {name}: {image}")
