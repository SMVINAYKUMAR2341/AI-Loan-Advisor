param([int]$ApiPort = 8000)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv/Scripts/python.exe'
if (!(Test-Path $python)) { $python = (Get-Command python).Source }
$node = (Get-Command node).Source
$previousApi = $env:VITE_API_URL
$env:VITE_API_URL = "http://127.0.0.1:$ApiPort"
$servers = @()
try {
    $servers += Start-Process -FilePath $python -WorkingDirectory $root -ArgumentList "-m uvicorn backend.main:app --host 127.0.0.1 --port $ApiPort" -WindowStyle Hidden -PassThru
    $port = 8080
    foreach ($portal in 'customer','admin') {
        $dir = Join-Path $root "frontend/$portal"
        $servers += Start-Process -FilePath $node -WorkingDirectory $dir -ArgumentList "node_modules/vite/bin/vite.js --host 127.0.0.1 --port $port --strictPort" -WindowStyle Hidden -PassThru
        Write-Host "$portal http://127.0.0.1:$port"
        $port++
    }
    Write-Host "API $env:VITE_API_URL/docs - Ctrl+C to stop"
    while ($true) {
        foreach ($server in $servers) {
            if ($server.HasExited) { throw "Server $($server.Id) exited with code $($server.ExitCode). Check dependencies, ports and backend/.env." }
        }
        Start-Sleep -Seconds 1
    }
} finally {
    $env:VITE_API_URL = $previousApi
    foreach ($server in $servers) {
        if (!$server.HasExited) { Stop-Process -InputObject $server -ErrorAction SilentlyContinue }
    }
}
