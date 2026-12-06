"""Tests para los helpers puros de headless_bench.

El bucle principal de bench requiere la API arrancada y queda fuera del scope
de pytest. Aquí cubrimos `escribir_csv`: cabecera fija, manejo de None y
formato estable.
"""

import csv
import io

from headless_bench import escribir_csv, formatear_perfil, stats_celdas


def test_csv_cabecera_y_orden_columnas():
    buf = io.StringIO()
    escribir_csv([], buf)
    assert buf.getvalue().strip() == "tick,latency_ms,n_diffs,burning,smoke"


def test_csv_fila_completa():
    buf = io.StringIO()
    escribir_csv(
        [{"tick": 20, "latency_ms": "27.500", "n_diffs": 1500, "burning": 3, "smoke": 2}],
        buf,
    )
    filas = list(csv.DictReader(io.StringIO(buf.getvalue())))
    assert len(filas) == 1
    assert filas[0] == {
        "tick": "20",
        "latency_ms": "27.500",
        "n_diffs": "1500",
        "burning": "3",
        "smoke": "2",
    }


def test_csv_burning_smoke_none_se_serializa_como_vacio():
    buf = io.StringIO()
    escribir_csv(
        [{"tick": 1, "latency_ms": "12.400", "n_diffs": 3, "burning": None, "smoke": None}],
        buf,
    )
    filas = list(csv.DictReader(io.StringIO(buf.getvalue())))
    assert filas[0]["burning"] == ""
    assert filas[0]["smoke"] == ""


def test_csv_acepta_path(tmp_path):
    destino = tmp_path / "bench.csv"
    escribir_csv(
        [{"tick": 1, "latency_ms": "5.000", "n_diffs": 0, "burning": None, "smoke": None}],
        str(destino),
    )
    contenido = destino.read_text()
    assert "tick,latency_ms,n_diffs,burning,smoke" in contenido
    assert "1,5.000,0,," in contenido


def test_formatear_perfil_sin_ticks():
    out = formatear_perfil({"ticks": 0})
    assert "sin ticks" in out


def test_stats_celdas_bbox_burning_none_si_no_hay_burning():
    snap = {"cells": [
        {"x": 10, "y": 5, "z": 1, "state": "SMOKE", "temperature": 200.0},
        {"x": 11, "y": 5, "z": 1, "state": "FUEL",  "temperature":  20.0},
    ]}
    estados, _rango, bbox = stats_celdas(snap)
    assert estados == {"SMOKE": 1, "FUEL": 1}
    assert bbox is None


def test_stats_celdas_bbox_burning_cubre_solo_celdas_burning():
    snap = {"cells": [
        # BURNING cluster (con un par de outliers en cada eje)
        {"x":  5, "y":  3, "z": 0, "state": "BURNING", "temperature": 800.0},
        {"x": 12, "y": 10, "z": 4, "state": "BURNING", "temperature": 850.0},
        {"x":  8, "y":  6, "z": 2, "state": "BURNING", "temperature": 820.0},
        # SMOKE muy lejos: debe ser ignorado para el bbox
        {"x": 99, "y": 99, "z": 9, "state": "SMOKE",   "temperature": 100.0},
    ]}
    estados, _rango, bbox = stats_celdas(snap)
    assert estados == {"BURNING": 3, "SMOKE": 1}
    assert bbox == {"x": [5, 12], "y": [3, 10], "z": [0, 4]}


def test_formatear_perfil_calcula_ms_y_porcentajes():
    # 10 ticks. presion domina (50 ms/tick), buoyancy 5 ms/tick, resto 0.
    stats = {
        "ticks": 10,
        "buoyancy": 50_000_000,    # 50 ms total → 5 ms/tick
        "presion": 500_000_000,    # 500 ms total → 50 ms/tick
        "adveccion": 0, "reaccion": 0, "sostener": 0,
        "halos": 0, "desact": 0, "act": 0,
    }
    out = formatear_perfil(stats)
    # presion debe aparecer antes que buoyancy (orden por tiempo desc)
    assert out.index("presion") < out.index("buoyancy")
    assert "ticks medidos: 10" in out
    # 500/(500+50) ≈ 90.9%
    assert "90.9%" in out
    assert "9.1%" in out
    # presion: 50.00 ms/tick
    assert "50.00" in out
