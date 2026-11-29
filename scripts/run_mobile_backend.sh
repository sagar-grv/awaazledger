#!/usr/bin/env bash
set -euo pipefail

exec "${AWAAZ_SANDBOX_PYTHON:-python}" "$(dirname "$0")/run_mobile_backend.py" "$@"
