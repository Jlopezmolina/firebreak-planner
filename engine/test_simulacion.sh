#!/bin/bash
# Compila y ejecuta el test del bucle de cuadrantes activos.
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"
BIN="/tmp/test_simulacion"

g++ -std=c++17 -Wall -Wextra -fopenmp "$DIR/test_simulacion.cpp" -o "$BIN"
"$BIN" "$DIR/../data/world.dat"
