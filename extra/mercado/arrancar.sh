#!/usr/bin/env bash
# =====================================================================
#  Arranca el mercado interactivo (y, con --tunel, la URL pública).
#    bash extra/mercado/arrancar.sh            red local (mismo WiFi)
#    bash extra/mercado/arrancar.sh --tunel    URL pública https (datos móviles)
# =====================================================================
cd "$(dirname "$0")/../.." || exit 1
[ -f .env ] || cp .env.example .env
set -a; . ./.env; set +a
CLAVE="${MERCADO_CLAVE:-demo}"
PUERTO="${MERCADO_PORT:-8000}"
COMPOSE="docker compose -f compose.yaml -f extra/mercado/compose.mercado.yaml"

# IP del portátil en la red local, para el QR si no hay túnel
IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || hostname -I 2>/dev/null | awk '{print $1}')
export MERCADO_URL_LOCAL="http://${IP:-localhost}:${PUERTO}"

PERFIL=""
[ "$1" = "--tunel" ] && PERFIL="--profile tunel"
$COMPOSE $PERFIL up -d --build || exit 1

printf "Esperando al mercado"
until curl -s "http://localhost:${PUERTO}/api/yo" >/dev/null; do printf "."; sleep 1; done
echo " listo"

if [ -n "$PERFIL" ]; then
  printf "Esperando la URL pública del túnel"
  for _ in $(seq 1 40); do
    URL=$($COMPOSE --profile tunel logs tunel 2>/dev/null | grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' | tail -1)
    [ -n "$URL" ] && break
    printf "."; sleep 1
  done
  echo
  if [ -n "$URL" ]; then
    curl -s -X POST -H 'Content-Type: application/json' -d "{\"url\":\"$URL\"}" \
      "http://localhost:${PUERTO}/api/pantalla/control?clave=${CLAVE}" >/dev/null
    echo "URL pública (va en el QR): $URL"
  else
    echo "No ha salido la URL del túnel. Mira: $COMPOSE --profile tunel logs tunel"
  fi
fi

echo "Tienda en la red local:     $MERCADO_URL_LOCAL"
echo "Pantalla grande:            http://localhost:${PUERTO}/pantalla?clave=${CLAVE}"
open "http://localhost:${PUERTO}/pantalla?clave=${CLAVE}" 2>/dev/null || true
