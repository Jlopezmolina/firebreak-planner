# Makefile mínimo del motor.
# - `make motor`        binario release usado por la API y el bench.
# - `make motor_debug`  binario con símbolos para profiling con perf.
# - `make clean`        elimina ambos.
#
# La suite de tests sigue ejecutándose por los scripts test_*.sh; aún no se
# ha automatizado aquí.

CXX      ?= g++
# -fopenmp: paralelización del bucle de cuadrantes activos en
# Simulacion::tick(). Con g++ activa tanto el compilador
# como el linker para libgomp.
CXXFLAGS ?= -std=c++17 -Wall -Wextra -fopenmp
RELEASE_FLAGS = -O2
DEBUG_FLAGS   = -O2 -g -fno-omit-frame-pointer

SRC = main.cpp

.PHONY: all motor motor_debug clean

all: motor

motor: $(SRC)
	$(CXX) $(CXXFLAGS) $(RELEASE_FLAGS) $(SRC) -o motor

motor_debug: $(SRC)
	$(CXX) $(CXXFLAGS) $(DEBUG_FLAGS) $(SRC) -o motor_debug

clean:
	rm -f motor motor_debug
