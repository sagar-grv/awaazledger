#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../backend"
export DEMO_MODE=true
export WHATSAPP_MODE=simulator
export VOICE_CALL_MODE=simulator
export ENABLE_EVOLUTION_LIVE=false
export ENABLE_SARVAM_REAL=false
export ENABLE_OCR_REAL=false

tls=()
port=8011
if [[ -n ${AWAAZ_SANDBOX_TLS_CERT:-} || -n ${AWAAZ_SANDBOX_TLS_KEY:-} ]]; then
    : "${AWAAZ_SANDBOX_TLS_CERT:?Set the path to the localhost TLS certificate}"
    : "${AWAAZ_SANDBOX_TLS_KEY:?Set the path to the localhost TLS key}"
    tls=(--ssl-certfile "$AWAAZ_SANDBOX_TLS_CERT" --ssl-keyfile "$AWAAZ_SANDBOX_TLS_KEY")
    port=8443
fi

exec "${AWAAZ_SANDBOX_PYTHON:-python}" -m uvicorn app.sandbox_main:app \
    --host 127.0.0.1 --port "$port" --no-proxy-headers --no-access-log "${tls[@]}"
