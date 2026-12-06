#!/bin/bash
# Compila el motor con símbolos de depuración para profiling con perf.
# -O2 mantiene optimizaciones realistas (release).
# -g añade información de línea/función para que perf resuelva nombres.
# -fno-omit-frame-pointer permite call-graphs fiables sin depender de DWARF.
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"
OUT="$DIR/motor_debug"

g++ -std=c++17 -Wall -Wextra -fopenmp -O2 -g -fno-omit-frame-pointer \
    "$DIR/main.cpp" -o "$OUT"

echo "[OK] $OUT"
