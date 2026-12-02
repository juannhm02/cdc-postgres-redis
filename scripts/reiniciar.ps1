# =====================================================================
#  scripts\reiniciar.ps1 · Windows (PowerShell)
#  Deja todo LIMPIO para presentar: borra los datos de las pruebas y
#  arranca de nuevo con las 14 asignaturas originales (foto inicial).
#  No ejecuta demo_changes.sql: eso se hace en directo en clase.
#    powershell -ExecutionPolicy Bypass -File scripts\reiniciar.ps1          solo la parte obligatoria
#    powershell -ExecutionPolicy Bypass -File scripts\reiniciar.ps1 -Tunel   y la matrícula en vivo con túnel
# =====================================================================
param([switch]$Tunel)
Set-Location (Join-Path $PSScriptRoot "..")
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
Write-Host "Borrando los datos anteriores..."
docker compose -f compose.yaml -f extra/mercado/compose.mercado.yaml --profile tunel down -v --remove-orphans
docker compose up -d
if ($LASTEXITCODE -ne 0) { exit 1 }
Write-Host -NoNewline "Esperando la foto inicial (14 asignaturas)"
$n = 0
for ($i = 0; $i -lt 180; $i++) {
    $salida = docker compose exec -T redis redis-cli --raw XLEN cdc.public.asignaturas 2>$null
    [int]::TryParse((($salida | Out-String).Trim()), [ref]$n) | Out-Null
    if ($n -ge 14) { break }
    Write-Host -NoNewline "."; Start-Sleep -Seconds 1
}
Write-Host " listo: $n eventos en el Stream"
if ($Tunel) { & (Join-Path $PSScriptRoot "..\extra\mercado\arrancar.ps1") -Tunel }
Write-Host "Todo limpio. Consumidor: powershell -ExecutionPolicy Bypass -File scripts\consumidor.ps1 --solo-cambios"
