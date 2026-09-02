#!/bin/sh
# Probe the model provider directly, bypassing the lab entirely.
# Usage: sh provider_probe.sh [attempt-count]
# Requires SAIA_API_KEY in the environment.

set -u

ATTEMPTS="${1:-10}"
ENDPOINT="https://chat-ai.academiccloud.de/v1/chat/completions"
MODEL="qwen3-30b-a3b-instruct-2507"

if [ -z "${SAIA_API_KEY:-}" ]; then
  echo "SAIA_API_KEY tanimli degil." >&2
  exit 2
fi

ok=0
bad=0
codes=""

i=1
while [ "$i" -le "$ATTEMPTS" ]; do
  code=$(curl -s -o /dev/null -w "%{http_code}" \
    --max-time 30 \
    -X POST "$ENDPOINT" \
    -H "Authorization: Bearer $SAIA_API_KEY" \
    -H "Content-Type: application/json" \
    -d "{\"model\":\"$MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}],\"max_tokens\":1}")
  codes="$codes $code"
  case "$code" in
    200) ok=$((ok + 1)) ;;
    *)   bad=$((bad + 1)) ;;
  esac
  i=$((i + 1))
done

echo "kodlar:$codes"
echo "basarili: $ok / $ATTEMPTS"

if [ "$bad" -eq 0 ]; then
  echo "SAGLAYICI SAGLIKLI - kosum almaya uygun"
  exit 0
fi

rate=$((bad * 100 / ATTEMPTS))
echo "hata orani: %$rate"
if [ "$rate" -ge 50 ]; then
  echo "SAGLAYICI BOZUK - eligible pair yakalamak zor, beklemek mantikli"
else
  echo "SAGLAYICI KARARSIZ - kosum alinabilir ama pair dusebilir"
fi
exit 1
