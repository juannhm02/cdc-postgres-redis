# =====================================================================
#  extra\mercado\arrancar.ps1 · Windows (PowerShell)
#  Arranca la matrícula en vivo (y, con -Tunel, la URL pública).
#    powershell -ExecutionPolicy Bypass -File extra\mercado\arrancar.ps1          misma red WiFi
#    powershell -ExecutionPolicy Bypass -File extra\mercado\arrancar.ps1 -Tunel   URL pública https
# =====================================================================
param([switch]$Tunel)
Set-Location (Join-Path $PSScriptRoot "..\..")
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
Get-Content .env | Where-Object { $_ -match '^\s*([A-Za-z_]+)\s*=\s*(.*)$' } |
    ForEach-Object { Set-Item -Path "env:$($matches[1])" -Value $matches[2].Trim() }
$clave  = if ($env:MERCADO_CLAVE) { $env:MERCADO_CLAVE } else { "demo" }
$puerto = if ($env:MERCADO_PORT)  { $env:MERCADO_PORT }  else { "8000" }

# IP del ordenador en la red local, para el QR si no hay túnel
$ip = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
      Where-Object { $_.InterfaceAlias -notmatch 'Loopback|vEthernet|WSL|Docker|VirtualBox|VMware' -and
                     $_.IPAddress -notlike '169.254*' -and $_.IPAddress -ne '127.0.0.1' } |
      Select-Object -First 1 -ExpandProperty IPAddress
if (-not $ip) { $ip = "localhost" }
$env:MERCADO_URL_LOCAL = "http://${ip}:${puerto}"

$compose = @("compose", "-f", "compose.yaml", "-f", "extra/mercado/compose.mercado.yaml")
if ($Tunel) { $compose += @("--profile", "tunel") }
& docker @compose up -d --build
if ($LASTEXITCODE -ne 0) { exit 1 }

Write-Host -NoNewline "Esperando al mercado"
while ($true) {
    try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "http://localhost:${puerto}/api/yo" | Out-Null; break }
    catch { Write-Host -NoNewline "."; Start-Sleep -Seconds 1 }
}
Write-Host " listo"

if ($Tunel) {
    Write-Host -NoNewline "Esperando la URL pública del túnel"
    $url = $null
    for ($i = 0; $i -lt 40 -and -not $url; $i++) {
        $logs = & docker @compose logs tunel 2>&1 | Out-String
        $m = [regex]::Matches($logs, 'https://[a-z0-9-]+\.trycloudflare\.com')
        if ($m.Count -gt 0) { $url = $m[$m.Count - 1].Value } else { Write-Host -NoNewline "."; Start-Sleep -Seconds 1 }
    }
    Write-Host ""
    if ($url) {
        Invoke-RestMethod -Method Post -ContentType "application/json" -Body (@{ url = $url } | ConvertTo-Json) `
            -Uri "http://localhost:${puerto}/api/pantalla/control?clave=${clave}" | Out-Null
        Write-Host "URL pública (va en el QR): $url" -ForegroundColor Green
    } else {
        Write-Host "No ha salido la URL del túnel. Mira: docker $($compose -join ' ') logs tunel" -ForegroundColor Yellow
    }
}

Write-Host "Tienda en la red local:  $env:MERCADO_URL_LOCAL"
Write-Host "Pantalla grande:         http://localhost:${puerto}/pantalla?clave=${clave}"
Start-Process "http://localhost:${puerto}/pantalla?clave=${clave}"
