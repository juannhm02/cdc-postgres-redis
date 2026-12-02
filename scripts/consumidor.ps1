# scripts\consumidor.ps1 · Windows. Prepara el entorno de Python (la primera vez) y arranca consumer.py.
#   powershell -ExecutionPolicy Bypass -File scripts\consumidor.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\consumidor.ps1 --solo-cambios
Set-Location (Join-Path $PSScriptRoot "..\consumer")
$env:PYTHONIOENCODING = "utf-8"          # para que los recuadros y las tildes se vean bien
$python = Join-Path ".venv" "Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "Preparando el entorno de Python (solo la primera vez)..."
    if (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv .venv } else { python -m venv .venv }
    & $python -m pip install -q -r requirements.txt
    if ($LASTEXITCODE -ne 0) { Write-Host "No se ha podido instalar: revisa que tienes Python 3.10 o superior" -ForegroundColor Red; exit 1 }
}
& $python consumer.py @args
