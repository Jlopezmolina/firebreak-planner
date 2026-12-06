#!/bin/bash
# Compila y ejecuta el test de carga de data/world.dat.
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"
BIN="/tmp/test_world_loader"

g++ -std=c++17 -Wall -Wextra "$DIR/test_world_loader.cpp" -o "$BIN"
"$BIN" "$DIR/../data/world.dat"
