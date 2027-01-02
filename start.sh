#!/bin/bash
# Start SGLive gateway. ASR: Voxt's supervised ASR if running, else Voxt's bundled
# qwen3_asr_server on a fixed port (Voxt unloads its own after 10 min idle).
# ./start.sh companion [check | report] starts the Path of Exile co-pilot instead.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p logs
PROGRAM=gateway
TITLE=Gateway
if [ "${1:-}" = companion ]; then
  PROGRAM=companion
  TITLE=Companion
  shift
  if [ "${1:-}" = report ]; then
    exec .venv/bin/python -m companion "$@" --config sglive.yaml
  fi
fi
FALLBACK_PORT=28902
VOXT_BIN="/Applications/Voxt.app/Contents/Resources/omni/bin/qwen3_asr_server"
MODEL_ROOT="$HOME/Library/Application Support/SGLang Omni/models/models--mlx-community--Qwen3-ASR-1.7B-8bit/snapshots"

VOXT_PID=""
# Two questions of an evening of maps can be further apart than Voxt keeps its own server.
if [ "$PROGRAM" = gateway ]; then
  VOXT_PID=$(pgrep -f 'qwen3_asr_server.*--supervised' | head -1 || true)
fi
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

if [ "$PROGRAM" = companion ] && [ "${1:-}" = check ]; then
  exec .venv/bin/python -m companion "$@" --config sglive.yaml \
    --asr-base-url "http://127.0.0.1:$ASR_PORT/v1" --asr-model "$ASR_MODEL"
fi
if [ "$PROGRAM" = companion ] && kill -0 "$(cat logs/gateway.pid 2>/dev/null)" 2>/dev/null; then
  echo "WARNING: the gateway is running too, and it can control this computer. Run ./stop.sh first when you play." >&2
fi
if ! kill -0 "$(cat logs/$PROGRAM.pid 2>/dev/null)" 2>/dev/null; then
  # The last five logs stay, because a restart often follows what went wrong.
  for i in 4 3 2 1 0; do
    old="logs/$PROGRAM.$i.log"
    if [ "$i" = 0 ]; then old="logs/$PROGRAM.log"; fi
    if [ -f "$old" ]; then mv "$old" "logs/$PROGRAM.$((i + 1)).log"; fi
  done
  nohup .venv/bin/python -m $PROGRAM --config sglive.yaml \
    --asr-base-url "http://127.0.0.1:$ASR_PORT/v1" --asr-model "$ASR_MODEL" "$@" \
    > logs/$PROGRAM.log 2>&1 &
  echo $! > logs/$PROGRAM.pid
  if [ "$PROGRAM" = gateway ]; then
    echo "Gateway started (pid $(cat logs/gateway.pid)) on http://127.0.0.1:8900"
  else
    # The first start builds the microphone component and reads the whole log of the game.
    for i in $(seq 1 120); do
      if grep -qE "就绪|麦克风断开" logs/companion.log || ! kill -0 "$(cat logs/companion.pid)" 2>/dev/null; then break; fi
      sleep 0.5
    done
    cat logs/companion.log
    echo "Companion log: logs/companion.log"
  fi
else
  echo "$TITLE already running (pid $(cat logs/$PROGRAM.pid)); run ./stop.sh first to restart"
fi
