#!/usr/bin/env bash
set -euo pipefail

for _ in $(seq 1 30); do
    code="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:4188/mirror/ || true)"
    if [[ "${code}" == "200" ]]; then
        break
    fi
    sleep 1
done

curl -sf -X POST http://127.0.0.1:4188/preview/daily/preset \
    -H "Content-Type: application/json" \
    -d '{"preset_id":"daily_sun_cleansing","user_id":"default","force_refresh":true}' >/dev/null
