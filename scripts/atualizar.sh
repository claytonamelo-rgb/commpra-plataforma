#!/bin/zsh
# Executa a rotina de atualização e guarda o log do dia. Chamado pelo launchd (ops/launchd).
cd "$(dirname "$0")/.." || exit 1
mkdir -p logs
./.venv/bin/python -m commpra.atualizar "$@" >> "logs/atualizar-$(date +%Y-%m).log" 2>&1
