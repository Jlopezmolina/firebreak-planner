"""Configuración global de pytest para api/.

Antes de la sesión:
- Compila engine/motor si no existe o está desactualizado.
- Verifica que data/world.dat existe (lo genera tools/build_world.py).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MOTOR_BIN = ROOT / "engine" / "motor"
MAIN_CPP = ROOT / "engine" / "main.cpp"
WORLD_DAT = ROOT / "data" / "world.dat"


def _compilar_motor_si_hace_falta() -> None:
    fuentes = list((ROOT / "engine").glob("*.h")) + [MAIN_CPP]
    fuente_mas_reciente = max(f.stat().st_mtime for f in fuentes)
    if MOTOR_BIN.exists() and MOTOR_BIN.stat().st_mtime >= fuente_mas_reciente:
        return
    subprocess.run(
        ["g++", "-std=c++17", "-O2", "-fopenmp", str(MAIN_CPP), "-o", str(MOTOR_BIN)],
        check=True,
    )


def pytest_configure(config):
    if not MAIN_CPP.exists():
        pytest.exit(f"engine/main.cpp no encontrado en {MAIN_CPP}")
    if not WORLD_DAT.exists():
        pytest.exit(
            f"data/world.dat no existe. Genéralo con:\n"
            f"  {sys.executable} {ROOT/'tools'/'build_world.py'}"
        )
    _compilar_motor_si_hace_falta()


@pytest.fixture(autouse=True)
def _aislar_estado_motor():
    """Cada test arranca con motor cerrado y estado en memoria limpio."""
    import motor
    import resultado
    import state
    motor.shutdown()
    state.clear()
    resultado.reset_sesion()
    yield
    motor.shutdown()
    state.clear()
    resultado.reset_sesion()
