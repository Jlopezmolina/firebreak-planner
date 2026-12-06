"""Tests de tools/build_world.py.

Genera data/world.dat (si no existe) y verifica el formato binario y los
invariantes geométricos del rediseño de cuadrantes.
"""
from __future__ import annotations

import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "build_world.py"
WORLD_DAT = ROOT / "data" / "world.dat"

EXPECTED_MAGIC = b"WLD1"
EXPECTED_WIDTH = 1598
EXPECTED_DEPTH = 1393
EXPECTED_QX = 32
EXPECTED_QZ = 28
EXPECTED_CELLS_X = 50
EXPECTED_CELLS_Z = 50
EXPECTED_LEVELS_Y = 20

HEADER_FMT = "<4sHHBBBBB"
QUAD_HEADER_FMT = "<Ifffff"
CELL_FMT = "<Bf"


def _parse_world(data: bytes) -> dict:
    magic, w, d, qx, qz, cx, cz, ny = struct.unpack_from(HEADER_FMT, data, 0)
    offset = struct.calcsize(HEADER_FMT)
    quad_hdr_size = struct.calcsize(QUAD_HEADER_FMT)
    cell_size = struct.calcsize(CELL_FMT)

    cuadrantes = []
    n_total = qx * qz
    for _ in range(n_total):
        c_id, ox, oz, pm, pdx, pdz = struct.unpack_from(QUAD_HEADER_FMT, data, offset)
        offset += quad_hdr_size
        (n_vec,) = struct.unpack_from("<B", data, offset)
        offset += 1
        vecinos = list(struct.unpack_from(f"<{n_vec}I", data, offset)) if n_vec else []
        offset += 4 * n_vec
        celdas = []
        for _i in range(cx * cz):
            ys, fc = struct.unpack_from(CELL_FMT, data, offset)
            celdas.append((ys, fc))
            offset += cell_size
        cuadrantes.append({
            "id": c_id,
            "origen": (ox, oz),
            "pendiente_media": pm,
            "pendiente_dir": (pdx, pdz),
            "vecinos": vecinos,
            "celdas": celdas,
        })

    return {
        "magic": magic, "width": w, "depth": d,
        "qx": qx, "qz": qz, "cx": cx, "cz": cz, "ny": ny,
        "cuadrantes": cuadrantes,
        "bytes_consumed": offset,
        "total_bytes": len(data),
    }


@pytest.fixture(scope="module")
def parsed():
    if not WORLD_DAT.exists():
        subprocess.run([sys.executable, str(SCRIPT)], check=True, cwd=ROOT)
    return _parse_world(WORLD_DAT.read_bytes())


def test_header(parsed):
    assert parsed["magic"] == EXPECTED_MAGIC
    assert parsed["width"] == EXPECTED_WIDTH
    assert parsed["depth"] == EXPECTED_DEPTH
    assert parsed["qx"] == EXPECTED_QX
    assert parsed["qz"] == EXPECTED_QZ
    assert parsed["cx"] == EXPECTED_CELLS_X
    assert parsed["cz"] == EXPECTED_CELLS_Z
    assert parsed["ny"] == EXPECTED_LEVELS_Y


def test_total_cuadrantes(parsed):
    assert len(parsed["cuadrantes"]) == EXPECTED_QX * EXPECTED_QZ == 896


def test_fichero_consumido_completamente(parsed):
    assert parsed["bytes_consumed"] == parsed["total_bytes"]


def test_ids_secuenciales(parsed):
    for i, c in enumerate(parsed["cuadrantes"]):
        assert c["id"] == i


def test_origen_de_cuadrante(parsed):
    n_qx = parsed["qx"]
    for c in parsed["cuadrantes"]:
        qx = c["id"] % n_qx
        qz = c["id"] // n_qx
        assert c["origen"] == (float(qx * 50), float(qz * 50))


def test_vecinos_esquina_superior_izquierda(parsed):
    assert len(parsed["cuadrantes"][0]["vecinos"]) == 3


def test_vecinos_esquina_inferior_derecha(parsed):
    n_qx, n_qz = parsed["qx"], parsed["qz"]
    idx = (n_qz - 1) * n_qx + (n_qx - 1)
    assert len(parsed["cuadrantes"][idx]["vecinos"]) == 3


def test_vecinos_borde_no_esquina(parsed):
    # qx=5, qz=0 (borde superior, no esquina)
    assert len(parsed["cuadrantes"][5]["vecinos"]) == 5


def test_vecinos_interior(parsed):
    # qx=5, qz=5 (interior)
    n_qx = parsed["qx"]
    cuad = parsed["cuadrantes"][5 * n_qx + 5]
    assert len(cuad["vecinos"]) == 8


def test_vecinos_son_validos(parsed):
    n_total = len(parsed["cuadrantes"])
    for c in parsed["cuadrantes"]:
        assert len(c["vecinos"]) == len(set(c["vecinos"]))
        for v in c["vecinos"]:
            assert 0 <= v < n_total
            assert v != c["id"]


def test_y_superficie_en_rango(parsed):
    for c in parsed["cuadrantes"]:
        for ys, _ in c["celdas"]:
            assert 0 <= ys < EXPECTED_LEVELS_Y


# El fuel ya no es uniforme: se deriva de la clasificación
# hiperespectral, y cuadrada sobre el DEM. Los valores válidos son
# los fuel de las categorías de alinear_hiperespectral (+ 0.0 sin clasificar).
FUEL_VALIDOS = {0.0, 0.40, 0.50, 0.55, 0.90, 0.95}


def _todos_los_fuel(parsed) -> list[float]:
    return [round(fc, 2) for c in parsed["cuadrantes"] for _, fc in c["celdas"]]


def test_fuel_valores_de_categorias(parsed):
    # Todo fuel cae en el conjunto de categorías (ninguna interpolación espuria).
    distintos = {round(v, 2) for v in _todos_los_fuel(parsed)}
    assert distintos <= FUEL_VALIDOS, f"fuel inesperados: {distintos - FUEL_VALIDOS}"
    for v in _todos_los_fuel(parsed):
        assert 0.0 <= v <= 1.0


def test_fuel_no_uniforme(parsed):
    # La clasificación hiperespectral produce varios valores, no un fuel plano.
    distintos = {round(v, 2) for v in _todos_los_fuel(parsed)}
    assert len(distintos) >= 3, f"fuel casi uniforme: {distintos}"


def test_fuel_hay_combustible_alto(parsed):
    # Existe vegetación alta / pinus (fuel ≥ 0.9): el mapa puede arder.
    altos = sum(1 for v in _todos_los_fuel(parsed) if v >= 0.9)
    assert altos > 0
