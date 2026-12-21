$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    if (!(Test-Path .venv/Scripts/python.exe)) {
        python -m venv .venv
        if ($LASTEXITCODE) { throw 'Virtual environment creation failed' }
    }
    & ./.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
    if ($LASTEXITCODE) { throw 'Backend dependency installation failed' }
    foreach ($portal in 'customer','admin') {
        npm.cmd ci --prefix "frontend/$portal"
        if ($LASTEXITCODE) { throw "Installation failed for $portal" }
    }
    if (!(Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
    foreach ($folder in 'uploads','reports','logs') {
        New-Item -ItemType Directory -Path "storage/$folder" -Force | Out-Null
    }
} finally { Pop-Location }
