"""Tests del bench. Usan parámetros mínimos para no tardar.

El bench real con N alto tarda minutos por punto: aquí lo verificamos con
N pequeño y pocos ticks."""
from __future__ import annotations

import pytest

from bench_tick import (
    CELDAS_POR_CUADRANTE,
    MotorCliente,
    genera_igniciones,
    medir_punto,
)


def test_smoke_un_cuadrante():
    """Un punto, warmup mínimo, pocos ticks: el dict de salida tiene la forma esperada."""
    fila = medir_punto(n=1, warmup=1, ticks_medidos=2)
    assert fila["n"] == 1
    assert fila["n_cuadrantes_observado"] == 1
    assert fila["ticks_medidos"] == 2
    for clave in ("tick_medio_ms", "tick_p95_ms", "tick_min_ms", "tick_max_ms"):
        assert isinstance(fila[clave], (int, float))
        assert fila[clave] > 0


def test_aislamiento_dos_cuadrantes():
    """Con 2 igniciones en cuadrantes separados, el motor reporta exactamente 2 cuadrantes activos.

    Con ignición en el centro del cuadrante y ventana corta, no hay propagación
    a vecinos.
    """
    fila = medir_punto(n=2, warmup=1, ticks_medidos=2)
    assert fila["n_cuadrantes_observado"] == 2


def test_determinismo_estructural():
    """Dos ejecuciones consecutivas con los mismos parámetros activan el mismo número de cuadrantes.

    No comparamos tiempos (sensibles a la carga del sistema), solo la estructura
    determinista del motor.
    """
    a = medir_punto(n=1, warmup=1, ticks_medidos=2)
    b = medir_punto(n=1, warmup=1, ticks_medidos=2)
    assert a["n_cuadrantes_observado"] == b["n_cuadrantes_observado"]


def test_genera_igniciones_unicidad_de_cuadrante():
    """Cada par (wx, wz) cae en un cuadrante distinto (cuadrantes de 50 m)."""
    puntos = genera_igniciones(20)
    cuadrantes = {(wx // 50, wz // 50) for wx, wz in puntos}
    assert len(cuadrantes) == 20


def test_genera_igniciones_no_excede_mundo():
    """Pedir más puntos de los que caben en el mundo lanza ValueError."""
    with pytest.raises(ValueError):
        genera_igniciones(10000)


def test_motor_cliente_arranca_y_cierra():
    """Smoke del wrapper: arranca, hace un tick vacío, cierra limpiamente."""
    cliente = MotorCliente()
    try:
        dt_ms, total = cliente.tick()
        assert dt_ms > 0
        assert total == 0  # sin igniciones, no hay cuadrantes activos
    finally:
        cliente.quit()
    assert cliente.proc.poll() is not None


def test_celdas_por_cuadrante_constante():
    """Sanity check de la constante usada para inferir N a partir de TICK_DONE."""
    assert CELDAS_POR_CUADRANTE == 50 * 50 * 20
