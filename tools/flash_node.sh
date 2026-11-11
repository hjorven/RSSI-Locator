#!/usr/bin/env bash
# Copy the firmware to a Pico 2 W and show its start-up log.
#
#   bash tools/flash_node.sh                 # find the board, check it, copy
#   bash tools/flash_node.sh /dev/ttyACM0    # explicit port
#
# Needs MicroPython on the board (see docs/hardware.md) and mpremote.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="${ROOT}/firmware/common/config.py"
MAIN="${ROOT}/firmware/node/main.py"

command -v mpremote >/dev/null || { echo "ERROR: mpremote missing (pip install mpremote)"; exit 1; }
[ -f "$CONFIG" ] || { echo "ERROR: ${CONFIG} missing, copy config.example.py first"; exit 1; }
if grep -q '"YOUR_PASSWORD"' "$CONFIG"; then
  echo "ERROR: ${CONFIG} still has the example Wi-Fi password"
  exit 1
fi

if [ $# -ge 1 ]; then
  PORT="$1"
else
  # `|| true`: grep exits 1 without a match, which set -e would turn into a silent exit.
  PORT="$(mpremote connect list 2>/dev/null | grep -m1 '2e8a:' | cut -d' ' -f1 || true)"
fi
[ -n "$PORT" ] || { echo "ERROR: no board found. Plug it in or pass the port."; exit 1; }

echo ">> board on $PORT"
mpremote connect "$PORT" exec "import os; print(os.uname().machine, os.uname().release)" 2>&1 | tail -1

if ! mpremote connect "$PORT" exec "import network" >/dev/null 2>&1; then
  cat >&2 <<'MSG'
ERROR: the board has no network module.
  Either it is a Pico 2 without "W" or the firmware build has no radio
  (for example RPI_PICO2 instead of RPI_PICO2_W). See docs/hardware.md.
MSG
  exit 1
fi
mpremote connect "$PORT" exec "import bluetooth" >/dev/null 2>&1 ||
  echo "WARNING: no bluetooth module, the node will only scan Wi-Fi"

echo ">> copy config.py and main.py"
mpremote connect "$PORT" fs cp "$CONFIG" :config.py + fs cp "$MAIN" :main.py

echo ">> restart, start-up log for 15 s"
# pyserial comes with mpremote. Ctrl-D in the friendly REPL soft-resets the
# board and runs main.py, whose output is then read for a while.
python3 - "$PORT" <<'PY' || true
import sys, time
import serial
with serial.Serial(sys.argv[1], 115200, timeout=0.5) as s:
    s.write(b"\x03\x03\x04")
    end = time.time() + 15
    while time.time() < end:
        chunk = s.read(256)
        if chunk:
            sys.stdout.write(chunk.decode("utf-8", "replace"))
            sys.stdout.flush()
PY
echo
echo "Expected: 'beacon on', 'Wi-Fi up', then a status line every LOG_EVERY cycles."
