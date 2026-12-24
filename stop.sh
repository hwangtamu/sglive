#!/bin/bash
cd "$(dirname "$0")"
for name in companion gateway voxt_asr; do
  if [ -f "logs/$name.pid" ] && kill -0 "$(cat logs/$name.pid)" 2>/dev/null; then
    kill "$(cat logs/$name.pid)" && echo "Stopped $name ($(cat logs/$name.pid))"
  fi
  rm -f "logs/$name.pid"
done
