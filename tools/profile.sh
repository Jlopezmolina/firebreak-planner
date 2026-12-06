#!/bin/bash
# Profiling del motor con perf.
#
# Genera tres artefactos en tools/profile-output/ (no versionado):
#   - perf-stat.txt    contadores hardware (cycles, instructions, IPC,
#                      cache-misses, cache-references, branch-misses).
#   - perf.data        muestreo con call-graph para `perf report`.
#   - perf-report.txt  top de funciones por tiempo (vista plana, sin
#                      acumulado de hijos).
#
# Requiere kernel.perf_event_paranoid <= 2. El script avisa si está más
# alto y aborta sin tocar nada del sistema.
set -e

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MOTOR_DEBUG="$ROOT/engine/motor_debug"
WORLD="$ROOT/data/world.dat"
INPUT="$ROOT/engine/perf_input.txt"
OUT_DIR="$ROOT/tools/profile-output"

if [ ! -x "$MOTOR_DEBUG" ]; then
    echo "[FAIL] no existe $MOTOR_DEBUG"
    echo "       compílalo con: bash engine/build_motor_debug.sh  (o: make -C engine motor_debug)"
    exit 1
fi
if [ ! -f "$WORLD" ]; then
    echo "[FAIL] no existe $WORLD"
    echo "       genéralo con: cd tools && .venv/bin/python build_world.py"
    exit 1
fi
if [ ! -f "$INPUT" ]; then
    echo "[FAIL] no existe $INPUT"
    exit 1
fi

PARANOID=$(cat /proc/sys/kernel/perf_event_paranoid)
if [ "$PARANOID" -gt 2 ]; then
    echo "[FAIL] kernel.perf_event_paranoid=$PARANOID — perf record no podrá usar call-graph."
    echo "       baja el ajuste con (vuelve a su valor al reiniciar):"
    echo "           sudo sysctl kernel.perf_event_paranoid=2"
    exit 1
fi

mkdir -p "$OUT_DIR"
cd "$OUT_DIR"

EVENTS="cycles,instructions,cache-misses,cache-references,branch-misses,branch-instructions"

echo "[1/3] perf stat ($EVENTS)..."
perf stat -e "$EVENTS" -o perf-stat.txt -- \
    "$MOTOR_DEBUG" "$WORLD" < "$INPUT" > /dev/null

echo "[2/3] perf record (call-graph dwarf)..."
perf record --call-graph dwarf -o perf.data -- \
    "$MOTOR_DEBUG" "$WORLD" < "$INPUT" > /dev/null

echo "[3/3] perf report (top funciones)..."
perf report -i perf.data --stdio --no-children --percent-limit 0.5 > perf-report.txt 2>/dev/null

echo
echo "[OK] artefactos en $OUT_DIR"
echo "     - perf-stat.txt"
echo "     - perf.data"
echo "     - perf-report.txt"
echo
echo "Para vista interactiva:  perf report -i $OUT_DIR/perf.data"
