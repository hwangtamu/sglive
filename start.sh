#!/bin/bash
# Start SGLive gateway. ASR: Voxt's supervised ASR if running, else Voxt's bundled
# qwen3_asr_server on a fixed port (Voxt unloads its own after 10 min idle).
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p logs
FALLBACK_PORT=28902
VOXT_BIN="/Applications/Voxt.app/Contents/Resources/omni/bin/qwen3_asr_server"
MODEL_ROOT="$HOME/Library/Application Support/SGLang Omni/models/models--mlx-community--Qwen3-ASR-1.7B-8bit/snapshots"

VOXT_PID=$(pgrep -f 'qwen3_asr_server.*--supervised' | head -1 || true)
if [ -n "${VOXT_PID:-}" ]; then
  ASR_PORT=$(lsof -nP -a -p "$VOXT_PID" -iTCP -sTCP:LISTEN -Fn 2>/dev/null | grep '^n' | head -1 | cut -d: -f2)
  echo "Using Voxt ASR server (pid $VOXT_PID) on :$ASR_PORT"
else
  if ! curl -sf -m 2 "http://127.0.0.1:$FALLBACK_PORT/v1/models" >/dev/null 2>&1; then
    MODEL_DIR=$(ls -d "$MODEL_ROOT"/* 2>/dev/null | head -1 || true)
    if [ -z "${MODEL_DIR:-}" ] || [ ! -x "$VOXT_BIN" ]; then
      echo "ERROR: Voxt ASR model/binary not found. Open Voxt and enable local ASR first." >&2
      exit 1
    fi
    nohup "$VOXT_BIN" --host 127.0.0.1 --port "$FALLBACK_PORT" \
      --model-directory "$MODEL_DIR" --startup-timeout-s 180 --model-kind qwen3_asr \
      --first-decode-ms 100 --decode-interval-ms 1000 --max-segment-seconds 30 --cache-limit-mb 512 \
      > logs/voxt_asr.log 2>&1 &
    echo $! > logs/voxt_asr.pid
    for i in $(seq 1 60); do
      curl -sf -m 2 "http://127.0.0.1:$FALLBACK_PORT/v1/models" >/dev/null 2>&1 && break
      sleep 0.5
    done
  fi
  ASR_PORT=$FALLBACK_PORT
  echo "Using bundled Voxt qwen3_asr_server on :$ASR_PORT"
fi
ASR_MODEL=$(curl -s -m 5 "http://127.0.0.1:$ASR_PORT/v1/models" | .venv/bin/python -c "import sys,json; print(json.load(sys.stdin)['data'][0]['id'])")
echo "Voxt ASR: http://127.0.0.1:$ASR_PORT/v1 (model $ASR_MODEL)"

if ! kill -0 "$(cat logs/gateway.pid 2>/dev/null)" 2>/dev/null; then
  nohup .venv/bin/python -m gateway --config sglive.yaml \
    --asr-base-url "http://127.0.0.1:$ASR_PORT/v1" --asr-model "$ASR_MODEL" "$@" \
    > logs/gateway.log 2>&1 &
  echo $! > logs/gateway.pid
  echo "Gateway started (pid $(cat logs/gateway.pid)) on http://127.0.0.1:8900"
else
  echo "Gateway already running (pid $(cat logs/gateway.pid)); run ./stop.sh first to restart"
fi
