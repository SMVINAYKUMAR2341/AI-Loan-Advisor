"""Package only deployment sources. Excludes credentials, Git data, test material and user uploads."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
import sys

root = Path(__file__).resolve().parents[1]
out = Path(sys.argv[1]) if len(sys.argv)>1 else root.parent/"Loan-Advisor-Release.zip"
patterns = [
    "README.md", "LICENSE", "Dockerfile", ".dockerignore", "compose.yaml", ".gitignore", ".gitattributes",
    "database/migrations/repayment_receipts.sql", "database/migrations/financial_audit_events.sql",
    "database/scripts/reconcile_financial_events.py", "scripts/*.py", "scripts/setup.ps1", "scripts/start-dev.ps1",
    "infrastructure/chart/**/*.yaml", "infrastructure/chart/values.schema.json", "infrastructure/cloud/*/*.tf",
    "infrastructure/cloud/*/.terraform.lock.hcl", "infrastructure/cloud/*/*.example",
    "infrastructure/cloud/*/*.example.yaml", "infrastructure/cloud/aws/efs-class/**/*.yaml", "infrastructure/*.example*", "backend/*.py",
    "backend/requirements.txt", "backend/mock_bank_transactions.json", "backend/.env.example",
    "backend/app/**/*.py", "backend/app/services/catalog_seed.json",
    "backend/app/ml/artifacts/loan_*.joblib", "backend/app/services/fonts/*.ttf",
    "backend/app/services/fonts/LICENSE.txt", "backend/scripts/migrate.py",
    "frontend/Dockerfile*", "frontend/nginx.conf", "frontend/nginx-start.sh", "frontend/shared/*.ts*",
    "frontend/shared/*.css", "tools/preview_agreement.py", "tools/report_qa.py", 
]
for portal in ("admin","customer"):
    patterns.extend(f"frontend/{portal}/{p}" for p in [
        "package.json", "package-lock.json", "index.html", "tsconfig*.json", "vite.config.ts",
        "tailwind.config.ts", "postcss.config.js", "src/**/*", "public/**/*"
    ])
files = {p.relative_to(root).as_posix():p for pattern in patterns for p in root.glob(pattern)
         if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root)
         and not set(p.relative_to(root).parts).intersection({"__pycache__","node_modules","uploads",".git"})}
for name in files:
    if (name.endswith((".env",".pem",".key",".p12",".tfvars",".pyc",".pdf",".zip"))
            or "/.env." in name and not name.endswith(".example")):
        raise SystemExit(f"Unexpected release member {name}")
with ZipFile(out,"x",compression=ZIP_DEFLATED) as archive:
    for name in sorted(files):
        archive.write(files[name], name)
with ZipFile(out) as archive:
    corrupt = archive.testzip()
    if corrupt:
        raise SystemExit(f"Archive verification failed at {corrupt}")
print(f"Verified {len(files)} files in {out}")
