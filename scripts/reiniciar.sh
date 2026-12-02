#!/usr/bin/env bash
# =====================================================================
#  scripts/reiniciar.sh · Mac y Linux
#  Deja todo LIMPIO para presentar: borra los datos de las pruebas y
#  arranca de nuevo con las 14 asignaturas originales (foto inicial).
#  No ejecuta demo_changes.sql: eso se hace en directo en clase.
#    bash scripts/reiniciar.sh            solo la parte obligatoria
#    bash scripts/reiniciar.sh --tunel    y además la matrícula en vivo con túnel
# =====================================================================
cd "$(dirname "$0")/.." || exit 1
[ -f .env ] || cp .env.example .env
echo "Borrando los datos anteriores…"
docker compose -f compose.yaml -f extra/mercado/compose.mercado.yaml --profile tunel down -v --remove-orphans
docker compose up -d || exit 1
printf "Esperando la foto inicial (14 asignaturas)"
for _ in $(seq 1 180); do
  n=$(docker compose exec -T redis redis-cli --raw XLEN cdc.public.asignaturas 2>/dev/null | tr -d '\r')
  [ "${n:-0}" -ge 14 ] 2>/dev/null && break; printf "."; sleep 1
done
echo " listo: $n eventos en el Stream"
if [ "$1" = "--tunel" ]; then bash extra/mercado/arrancar.sh --tunel; fi
echo "Todo limpio. Consumidor: bash scripts/consumidor.sh --solo-cambios"
