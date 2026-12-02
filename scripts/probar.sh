#!/usr/bin/env bash
# =====================================================================
#  scripts/probar.sh · Mac y Linux
#  Arranca el demostrador DESDE CERO y comprueba que todo funciona:
#  foto inicial, demo_changes.sql (INSERT, UPDATE, DELETE y ROLLBACK)
#  y que no se pierde nada si Debezium se cae.
#  Uso, desde la carpeta del proyecto:   bash scripts/probar.sh
#  Deja el resultado en prueba.log
# =====================================================================
cd "$(dirname "$0")/.." || exit 1
exec > >(tee prueba.log) 2>&1

FALLOS=0
ok()   { echo "  ✅ $*"; }
mal()  { echo "  ❌ $*"; FALLOS=$((FALLOS+1)); }
paso() { echo; echo "── $* ──"; }
redis() { docker compose exec -T redis redis-cli "$@"; }
psql_() { docker compose exec -T postgres sh -c "psql -U \$POSTGRES_USER -d \$POSTGRES_DB -v ON_ERROR_STOP=1 $1"; }
xlen()  { redis --raw XLEN cdc.public.asignaturas | tr -d '\r'; }
esperar_xlen() { for _ in $(seq 1 "$2"); do [ "$(xlen)" -ge "$1" ] 2>/dev/null && return 0; sleep 1; done; return 1; }

paso "Equipo"
date; uname -sm
docker version --format 'Docker {{.Server.Version}}' || { mal "Docker no responde: abre Docker Desktop y vuelve a lanzar el script"; exit 1; }
[ -f .env ] || { cp .env.example .env; echo "  creado .env a partir de .env.example"; }

paso "1 · Arrancar desde cero (down -v + up -d)"
docker compose -f compose.yaml -f extra/mercado/compose.mercado.yaml --profile tunel down -v --remove-orphans >/dev/null 2>&1
if docker compose up -d --quiet-pull; then ok "contenedores arrancados"; else mal "docker compose up -d ha fallado"; exit 1; fi

paso "2 · Foto inicial: esperando 14 eventos en Redis (máx. 180 s)"
if esperar_xlen 14 180; then ok "XLEN = $(xlen)"; else mal "solo hay '$(xlen)' eventos. Mira: docker compose logs debezium"; fi

paso "3 · demo_changes.sql"
psql_ "-f /sql/demo_changes.sql"
if esperar_xlen 18 30; then ok "XLEN = $(xlen) (14 + 4 cambios)"; else mal "XLEN = $(xlen), se esperaban 18"; fi
OPS=$(redis --raw XRANGE cdc.public.asignaturas - + | grep -o '"op":"[a-z]"' | tail -4 | cut -d'"' -f4 | tr '\n' ' ')
[ "$OPS" = "c u u d " ] && ok "llegan INSERT, UPDATE, UPDATE y DELETE" || mal "ops inesperadas: $OPS"
sleep 2; [ "$(xlen)" = "18" ] && ok "el ROLLBACK no se publica" || mal "XLEN = $(xlen) tras el ROLLBACK"

paso "4 · Debezium caído: stop → cambio → start"
docker compose stop debezium >/dev/null
echo "UPDATE asignaturas SET precio = 19.99, modificado_por = 'prueba' WHERE nombre = 'MLOps';" | \
  docker compose exec -T postgres sh -c 'psql -U $POSTGRES_USER -d $POSTGRES_DB'
docker compose start debezium >/dev/null
if esperar_xlen 19 120; then ok "el cambio hecho con Debezium parado ha llegado"; else mal "XLEN = $(xlen), se esperaba 19"; fi
sleep 5; [ "$(xlen)" = "19" ] && ok "no repite la foto inicial (offset guardado en Redis)" || mal "XLEN = $(xlen)"

paso "Resultado"
if [ "$FALLOS" -eq 0 ]; then
  echo "  🎉 TODO OK. El entorno sigue en marcha."
  echo "     Consumidor:           bash scripts/consumidor.sh"
  echo "     Matrícula en vivo:    bash extra/mercado/arrancar.sh --tunel"
else
  echo "  ⚠️  $FALLOS comprobación(es) fallida(s). Revisa prueba.log"
fi
