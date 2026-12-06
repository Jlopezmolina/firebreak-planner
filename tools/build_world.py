"""Genera data/world.dat a partir de data/heightmap_16bit.png.

El terreno es estático: todo lo calculable offline se calcula aquí una vez y
nunca se vuelve a tocar en runtime.

Formato binario (little-endian, sin padding):

  HEADER (13 bytes):
    4s  magic = b"WLD1"
    H   width_metros
    H   depth_metros
    B   cuadrantes_x
    B   cuadrantes_z
    B   celdas_por_cuadrante_x
    B   celdas_por_cuadrante_z
    B   niveles_y

  Por cada cuadrante (en orden id ascendente):
    I   id
    f   origen_x
    f   origen_z
    f   pendiente_media
    f   pendiente_dir_x
    f   pendiente_dir_z
    B   num_vecinos
    I × num_vecinos     vecinos (ids)
    Por cada celda (cz outer, cx inner):
      B   y_superficie       (0..niveles_y-1)
      f   fuel_coefficient   (0.0 .. 1.0, derivado de la clasificación
                              hiperespectral; ver MAPEO_ESPECIES)

Fase 2: el fuel_coefficient ya no es 1.0 uniforme. Se deriva
de la clasificación hiperespectral.

Alineación sobre el DEM: la derivación del fuel y de especies_map.png
se delega en `alinear_hiperespectral.clasificar()`, que cuadra las capas
hiperespectrales sobre el DEM (silueta del escaneo + homografía SIFT) en vez
del estirado naive anterior. Las correspondencias color→fuel viven allí. Ver
ese módulo para el detalle del pipeline de alineación.
"""
from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
from PIL import Image

import alinear_hiperespectral as ali

WIDTH_METROS = 1598
DEPTH_METROS = 1393
CELDA_TAM_M = 50
CELLS_PER_QUAD_X = 50
CELLS_PER_QUAD_Z = 50
NIVELES_Y = 20
ELEV_MIN = 1597.0
ELEV_MAX = 1743.0
MAGIC = b"WLD1"

ROOT = Path(__file__).resolve().parents[1]
HEIGHTMAP_PATH = ROOT / "data" / "heightmap_16bit.png"
REFERENCES_DIR = ROOT / "data" / "hyperspectral"
OUTPUT_PATH = ROOT / "data" / "world.dat"

HEADER_FMT = "<4sHHBBBBB"
QUAD_HEADER_FMT = "<Ifffff"
CELL_FMT = "<Bf"


def cargar_elevacion(path: Path) -> np.ndarray:
    """Devuelve elevación en metros como float32, shape (depth, width)."""
    img = Image.open(path)
    if img.mode != "I;16":
        img = img.convert("I;16")
    raw = np.array(img, dtype=np.uint16)
    return ELEV_MIN + (raw.astype(np.float32) / 65535.0) * (ELEV_MAX - ELEV_MIN)


def vecinos_moore(qx: int, qz: int, n_qx: int, n_qz: int) -> list[int]:
    out: list[int] = []
    for dz in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dx == 0 and dz == 0:
                continue
            nx, nz = qx + dx, qz + dz
            if 0 <= nx < n_qx and 0 <= nz < n_qz:
                out.append(nz * n_qx + nx)
    return out


def elevacion_a_y(elev_m: float) -> int:
    t = (elev_m - ELEV_MIN) / (ELEV_MAX - ELEV_MIN)
    t = max(0.0, min(1.0, t))
    return min(NIVELES_Y - 1, int(round(t * (NIVELES_Y - 1))))


def construir_world(elev: np.ndarray, fuel_map: np.ndarray) -> bytes:
    depth_real, width_real = elev.shape
    if width_real != WIDTH_METROS or depth_real != DEPTH_METROS:
        raise ValueError(
            f"heightmap esperado {WIDTH_METROS}×{DEPTH_METROS}, "
            f"recibido {width_real}×{depth_real}"
        )
    if fuel_map.shape != elev.shape:
        raise ValueError(
            f"fuel_map shape {fuel_map.shape} ≠ elev shape {elev.shape}"
        )

    n_qx = (WIDTH_METROS + CELDA_TAM_M - 1) // CELDA_TAM_M
    n_qz = (DEPTH_METROS + CELDA_TAM_M - 1) // CELDA_TAM_M

    out = bytearray()
    out += struct.pack(
        HEADER_FMT,
        MAGIC, WIDTH_METROS, DEPTH_METROS,
        n_qx, n_qz, CELLS_PER_QUAD_X, CELLS_PER_QUAD_Z, NIVELES_Y,
    )

    for qz in range(n_qz):
        for qx in range(n_qx):
            cuad_id = qz * n_qx + qx
            origen_x = float(qx * CELDA_TAM_M)
            origen_z = float(qz * CELDA_TAM_M)

            x0 = qx * CELDA_TAM_M
            x1 = min(x0 + CELDA_TAM_M, WIDTH_METROS)
            z0 = qz * CELDA_TAM_M
            z1 = min(z0 + CELDA_TAM_M, DEPTH_METROS)
            bloque = elev[z0:z1, x0:x1]

            if bloque.shape[0] >= 2 and bloque.shape[1] >= 2:
                gz, gx = np.gradient(bloque)
                pendiente_dir_x = float(gx.mean())
                pendiente_dir_z = float(gz.mean())
                pendiente_media = float(np.sqrt(gx * gx + gz * gz).mean())
            else:
                pendiente_dir_x = pendiente_dir_z = pendiente_media = 0.0

            vecinos = vecinos_moore(qx, qz, n_qx, n_qz)

            out += struct.pack(
                QUAD_HEADER_FMT,
                cuad_id, origen_x, origen_z,
                pendiente_media, pendiente_dir_x, pendiente_dir_z,
            )
            out += struct.pack("<B", len(vecinos))
            if vecinos:
                out += struct.pack(f"<{len(vecinos)}I", *vecinos)

            valid_w = x1 - x0
            valid_d = z1 - z0
            for cz in range(CELLS_PER_QUAD_Z):
                for cx in range(CELLS_PER_QUAD_X):
                    if cx < valid_w and cz < valid_d:
                        y_sup = elevacion_a_y(float(bloque[cz, cx]))
                        # fuel_map está en coordenadas mundo (depth, width).
                        # La celda local (cz, cx) del cuadrante (qz, qx)
                        # corresponde a (z0+cz, x0+cx) del DEM.
                        fuel = float(fuel_map[z0 + cz, x0 + cx])
                    else:
                        y_sup = 0
                        fuel = 0.0
                    out += struct.pack(CELL_FMT, y_sup, fuel)

    return bytes(out)


def main() -> None:
    elev = cargar_elevacion(HEIGHTMAP_PATH)
    # Fuel y especies_map se derivan de la clasificación ya cuadrada
    # sobre el DEM (silueta + homografía SIFT), no del estirado naive.
    fuel_map, especies_rgba = ali.clasificar(WIDTH_METROS, DEPTH_METROS)
    data = construir_world(elev, fuel_map)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_bytes(data)
    print(f"Escrito {OUTPUT_PATH} ({len(data):,} bytes)")

    # PNG RGBA con los colores hiperespectrales por especie.
    # Lo consume el shader del terreno (godotUI/testing-shader-1.gdshader)
    # como uniform `especies_map`, y api/pathfinding.py para la zona protegida.
    # Estático, generado offline una vez por cada cambio de entrada/mapeo.
    especies_path = OUTPUT_PATH.parent / "especies_map.png"
    Image.fromarray(especies_rgba, mode="RGBA").save(especies_path)
    print(f"Escrito {especies_path} ({especies_path.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
