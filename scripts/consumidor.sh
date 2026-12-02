#!/usr/bin/env bash
# scripts/consumidor.sh · Mac y Linux. Prepara el entorno de Python (la primera vez) y arranca consumer.py.
#   bash scripts/consumidor.sh                  todo, con la foto inicial
#   bash scripts/consumidor.sh --solo-cambios   solo los cambios
cd "$(dirname "$0")/../consumer" || exit 1
if [ ! -d .venv ]; then
  echo "Preparando el entorno de Python (solo la primera vez)…"
  python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt || exit 1
fi
exec .venv/bin/python consumer.py "$@"
