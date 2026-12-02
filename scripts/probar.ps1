# =====================================================================
#  scripts\probar.ps1 · Windows (PowerShell)
#  Arranca el demostrador DESDE CERO y comprueba que todo funciona:
#  foto inicial, demo_changes.sql (INSERT, UPDATE, DELETE y ROLLBACK)
#  y que no se pierde nada si Debezium se cae.
#  Uso, desde la carpeta del proyecto:
#     powershell -ExecutionPolicy Bypass -File scripts\probar.ps1
#  Deja el resultado en prueba.log
# =====================================================================
Set-Location (Join-Path $PSScriptRoot "..")
Start-Transcript -Path (Join-Path (Get-Location) "prueba.log") -Force | Out-Null
$script:fallos = 0
function Ok($m)   { Write-Host "  [OK] $m" -ForegroundColor Green }
function Mal($m)  { Write-Host "  [X]  $m" -ForegroundColor Red; $script:fallos++ }
function Paso($m) { Write-Host ""; Write-Host "-- $m --" -ForegroundColor Cyan }
function Xlen {
    $salida = docker compose exec -T redis redis-cli --raw XLEN cdc.public.asignaturas 2>$null
    $n = 0; [int]::TryParse((($salida | Out-String).Trim()), [ref]$n) | Out-Null; return $n
}
function EsperarXlen($minimo, $segundos) {
    for ($i = 0; $i -lt $segundos; $i++) { if ((Xlen) -ge $minimo) { return $true }; Start-Sleep -Seconds 1 }
    return $false
}
function Sql($texto) {   # el SQL entra por la entrada estándar: así no hay problemas con las comillas
    $texto | docker compose exec -T postgres sh -c 'psql -U $POSTGRES_USER -d $POSTGRES_DB -v ON_ERROR_STOP=1'
}

Paso "Equipo"
Get-Date
docker version --format "Docker {{.Server.Version}}"
if ($LASTEXITCODE -ne 0) { Mal "Docker no responde: abre Docker Desktop y vuelve a lanzar el script"; Stop-Transcript | Out-Null; exit 1 }
if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "  creado .env a partir de .env.example" }

Paso "1 · Arrancar desde cero (down -v + up -d)"
docker compose -f compose.yaml -f extra/mercado/compose.mercado.yaml --profile tunel down -v --remove-orphans 2>$null | Out-Null
docker compose up -d --quiet-pull
if ($LASTEXITCODE -eq 0) { Ok "contenedores arrancados" } else { Mal "docker compose up -d ha fallado"; Stop-Transcript | Out-Null; exit 1 }

Paso "2 · Foto inicial: esperando 14 eventos en Redis (máx. 180 s)"
if (EsperarXlen 14 180) { Ok "XLEN = $(Xlen)" } else { Mal "solo hay $(Xlen) eventos. Mira: docker compose logs debezium" }

Paso "3 · demo_changes.sql"
docker compose exec -T postgres sh -c 'psql -U $POSTGRES_USER -d $POSTGRES_DB -v ON_ERROR_STOP=1 -f /sql/demo_changes.sql'
if (EsperarXlen 18 30) { Ok "XLEN = $(Xlen) (14 + 4 cambios)" } else { Mal "XLEN = $(Xlen), se esperaban 18" }
$eventos = docker compose exec -T redis redis-cli --raw XRANGE cdc.public.asignaturas - + | Out-String
$ops = ([regex]::Matches($eventos, '"op":"([a-z])"') | ForEach-Object { $_.Groups[1].Value }) | Select-Object -Last 4
if (($ops -join " ") -eq "c u u d") { Ok "llegan INSERT, UPDATE, UPDATE y DELETE" } else { Mal "ops inesperadas: $($ops -join ' ')" }
Start-Sleep -Seconds 2
if ((Xlen) -eq 18) { Ok "el ROLLBACK no se publica" } else { Mal "XLEN = $(Xlen) tras el ROLLBACK" }

Paso "4 · Debezium caído: stop -> cambio -> start"
docker compose stop debezium | Out-Null
Sql "UPDATE asignaturas SET precio = 19.99, modificado_por = 'prueba' WHERE nombre = 'MLOps';"
docker compose start debezium | Out-Null
if (EsperarXlen 19 120) { Ok "el cambio hecho con Debezium parado ha llegado" } else { Mal "XLEN = $(Xlen), se esperaba 19" }
Start-Sleep -Seconds 5
if ((Xlen) -eq 19) { Ok "no repite la foto inicial (offset guardado en Redis)" } else { Mal "XLEN = $(Xlen)" }

Paso "Resultado"
if ($script:fallos -eq 0) {
    Write-Host "  TODO OK. El entorno sigue en marcha." -ForegroundColor Green
    Write-Host "     Consumidor:         powershell -ExecutionPolicy Bypass -File scripts\consumidor.ps1"
    Write-Host "     Matricula en vivo:  powershell -ExecutionPolicy Bypass -File extra\mercado\arrancar.ps1 -Tunel"
} else {
    Write-Host "  $($script:fallos) comprobacion(es) fallida(s). Revisa prueba.log" -ForegroundColor Yellow
}
Stop-Transcript | Out-Null
