#!/bin/bash
# Real-app launch on WSLg (Wayland). Login shells don't export these.
export WAYLAND_DISPLAY=wayland-0
export XDG_RUNTIME_DIR=/mnt/wslg/runtime-dir
export DISPLAY=:0
export QT_QPA_PLATFORM=wayland
cd /home/ashhal_kaleem/VFS

echo "=== 1. launch the real app (main.py) for 8s ==="
timeout 8 .venv/bin/python main.py 2>&1 | tail -15
echo "main.py exit code: ${PIPESTATUS[0]} (124 = still running when stopped = booted fine)"

echo "=== 2. walkthrough harness ==="
.venv/bin/python tools/wslg_walkthrough.py 2>&1 | tail -80
echo "harness exit: ${PIPESTATUS[0]}"
