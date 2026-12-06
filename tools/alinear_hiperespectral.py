"""Alinea las capas hiperespectrales sobre el DEM.

Contexto del problema
---------------------
El pipeline anterior (`build_world.cargar_fuel_map`) cogía los recortes
PARCIALES `color-*.png` —que solo cubren una sub-región del escaneo— y los
ESTIRABA sobre el DEM completo sin preservar ratio. Doble descuadre: fuente
parcial + destino equivocado.

Solución (dos etapas encadenadas, todo offline)
------------------------------------------------
Las imágenes `COMPLETA-*` cubren todo el escaneo y comparten la huella
irregular del DEM (misma campaña de vuelo). Los `color-*` son un zoom de más
detalle de una parte, pintados sobre la ortofoto `imagen-terreno-real.png`.

  Stage A   COMPLETA → DEM
            Las siluetas del escaneo (zona con datos) coinciden al 92% de IoU.
            Basta una afín bbox→bbox de una huella sobre la otra.

  Stage B   color-* → COMPLETA  (→ DEM, encadenando con A)
            `imagen-terreno-real` es un recorte de la ortofoto completa. Una
            homografía ORB/SIFT + RANSAC entre ambas ortofotos (matching
            ortofoto↔ortofoto, ~99% inliers) coloca el recorte —y con él las
            máscaras `color-*` que comparten su marco— en el frame COMPLETA.

Composición
-----------
Base de cobertura completa desde COMPLETA (veg-alta/baja, terreno); encima, las
especies finas `color-*` (pinus/encina/quejigo) donde existan; y el camino al
final (máxima precedencia, cortafuegos natural). De ahí se derivan el
`fuel_coefficient` y `especies_map.png`, igual que antes pero ya cuadrados.

Las especies "nuevas" (berberis, echinospartum, erinacea, majuelo, stipa) NO
tienen máscara real pintada (≈0.1% de cobertura, solo ruido junto al fondo), así
que no se incluyen.

Dependencia: opencv (venv de tooling `tools/.venv`). Offline, no runtime.
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
REFERENCES_DIR = ROOT / "data" / "hyperspectral"
HEIGHTMAP_PATH = ROOT / "data" / "heightmap_16bit.png"

# Ortofotos de referencia para la alineación.
COMPLETA_ORTO = "COMPLETA-original-RGB.png"   # ortofoto completa (marco COMPLETA)
CROP_ORTO = "imagen-terreno-real.png"          # recorte sobre el que se pintaron los color-*

# Distancia euclídea RGB ≤ tolerancia → el píxel pertenece a esa categoría. Bajo
# (10) porque las máscaras llevan antialiasing pero el fondo gris/ortofoto tiene
# verdes y marrones que con tolerancia alta colisionarían con las categorías.
COLOR_TOLERANCIA = 12
FUEL_DEFAULT = 0.0

# ── Categorías (orden = precedencia; las últimas sobrescriben) ─────────────────
# Cada entrada: (archivo, color_rgb, fuel).
# Base: cobertura completa desde las COMPLETA.
CATEGORIAS_BASE: list[tuple[str, tuple[int, int, int], float]] = [
    ("COMPLETA-hiperespectral-terreno.png",        (  0, 255,   0), 0.00),  # suelo desnudo
    ("COMPLETA-hiperespectral-vegetacion-alta.png", (  0,   0, 255), 0.90),  # azul (mayoritario)
    ("COMPLETA-hiperespectral-vegetacion-baja.png", (255,   0,   0), 0.55),  # rojo (matorral)
]
# Especies finas: recortes color-* (sub-región, más detalle). Sobre-escriben la base.
CATEGORIAS_ESPECIE: list[tuple[str, tuple[int, int, int], float]] = [
    ("color-pinus-helepensis.png", (  0, 255, 255), 0.95),  # cian (pirofítico)
    ("color-encina.png",           (127,   0, 255), 0.40),  # violeta (resistente)
    ("color-quejigo.png",          (255, 128,   0), 0.50),  # naranja
]
# Camino al final: cobertura completa (COMPLETA), máxima precedencia.
CATEGORIA_CAMINO: tuple[str, tuple[int, int, int], float] = (
    "COMPLETA-hiperespectral-camino.png", (255, 0, 255), 0.00,
)


def _cargar_rgb(nombre: str) -> np.ndarray:
    """Carga data/hyperspectral/<nombre> como array RGB int32 (alto, ancho, 3)."""
    return np.asarray(Image.open(REFERENCES_DIR / nombre).convert("RGB"), dtype=np.int32)


def _mascara_color(rgb: np.ndarray, color: tuple[int, int, int]) -> np.ndarray:
    """Máscara uint8: 1 donde la distancia euclídea RGB ≤ COLOR_TOLERANCIA."""
    diff = rgb - np.array(color, dtype=np.int32)
    dist2 = diff[..., 0] ** 2 + diff[..., 1] ** 2 + diff[..., 2] ** 2
    return (dist2 <= COLOR_TOLERANCIA ** 2).astype(np.uint8)


def _huella_mayor(mask: np.ndarray) -> np.ndarray:
    """Cierra agujeros y se queda con la mayor componente conexa (silueta limpia)."""
    cerrada = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(cerrada)
    if n <= 1:
        return cerrada
    mayor = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    return (lab == mayor).astype(np.uint8)


def _bbox(mask: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.where(mask)
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def huella_completa() -> np.ndarray:
    """Silueta del escaneo en el marco COMPLETA: todo lo que NO es el fondo de
    cuadrícula gris pura (R==G==B)."""
    rgb = _cargar_rgb(COMPLETA_ORTO)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    no_gris = (~((r == g) & (g == b))).astype(np.uint8)
    return _huella_mayor(no_gris)


def huella_dem(width: int, depth: int) -> np.ndarray:
    """Silueta del escaneo en el marco DEM: celdas con elevación (heightmap > 0)."""
    dem = np.asarray(Image.open(HEIGHTMAP_PATH))
    if dem.shape != (depth, width):
        raise ValueError(f"heightmap {dem.shape} ≠ DEM esperado ({depth}, {width})")
    return _huella_mayor((dem > 0).astype(np.uint8))


def afin_completa_a_dem(width: int, depth: int) -> np.ndarray:
    """Stage A: afín 2×3 que mapea coords COMPLETA → coords DEM, ajustando el
    bounding-box de una silueta del escaneo sobre el de la otra."""
    x0c, y0c, x1c, y1c = _bbox(huella_completa())
    x0d, y0d, x1d, y1d = _bbox(huella_dem(width, depth))
    src = np.float32([[x0c, y0c], [x1c, y0c], [x0c, y1c]])
    dst = np.float32([[x0d, y0d], [x1d, y0d], [x0d, y1d]])
    return cv2.getAffineTransform(src, dst)


def homografia_crop_a_completa() -> np.ndarray:
    """Stage B: homografía 3×3 que mapea coords del recorte (marco color-*) →
    coords COMPLETA, por feature-matching SIFT/ORB + RANSAC entre las dos
    ortofotos. SIFT preferido (más inliers); ORB como fallback."""
    crop = cv2.cvtColor(np.asarray(Image.open(REFERENCES_DIR / CROP_ORTO).convert("RGB")), cv2.COLOR_RGB2GRAY)
    full = cv2.cvtColor(np.asarray(Image.open(REFERENCES_DIR / COMPLETA_ORTO).convert("RGB")), cv2.COLOR_RGB2GRAY)

    for nombre, detector, norm in (
        ("SIFT", cv2.SIFT_create(), cv2.NORM_L2),
        ("ORB", cv2.ORB_create(5000), cv2.NORM_HAMMING),
    ):
        k1, d1 = detector.detectAndCompute(crop, None)
        k2, d2 = detector.detectAndCompute(full, None)
        if d1 is None or d2 is None:
            continue
        matches = cv2.BFMatcher(norm).knnMatch(d1, d2, k=2)
        good = [m for m, n in matches if m.distance < 0.75 * n.distance]
        if len(good) < 10:
            continue
        src = np.float32([k1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
        dst = np.float32([k2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
        H, inliers = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
        if H is None:
            continue
        print(f"[ALINEAR] Stage B ({nombre}): {int(inliers.sum())}/{len(good)} inliers")
        return H
    raise RuntimeError("No se pudo estimar la homografía recorte→COMPLETA (sin matches).")


def _warp_afin(mask: np.ndarray, M: np.ndarray, width: int, depth: int) -> np.ndarray:
    return cv2.warpAffine(mask, M, (width, depth), flags=cv2.INTER_NEAREST) > 0


def _warp_perspectiva(mask: np.ndarray, H: np.ndarray, width: int, depth: int) -> np.ndarray:
    return cv2.warpPerspective(mask, H, (width, depth), flags=cv2.INTER_NEAREST) > 0


def clasificar(width: int, depth: int) -> tuple[np.ndarray, np.ndarray]:
    """Devuelve (fuel_map, especies_rgba) en el marco del DEM (depth × width).

    - fuel_map: float32 (depth, width), fuel_coefficient por celda.
    - especies_rgba: uint8 (depth, width, 4), color de la categoría (alpha 255)
      donde clasificada; alpha 0 en celdas sin clasificar (el shader cae al
      tinte por fuel). Conserva los colores que lee api/pathfinding.py.
    """
    M_A = afin_completa_a_dem(width, depth)              # COMPLETA → DEM (2×3)
    H_B = homografia_crop_a_completa()                    # recorte → COMPLETA (3×3)
    # recorte → DEM = (COMPLETA→DEM) ∘ (recorte→COMPLETA)
    M_A3 = np.vstack([M_A, [0, 0, 1]]).astype(np.float64)
    H_crop_dem = M_A3 @ H_B

    fuel = np.full((depth, width), FUEL_DEFAULT, dtype=np.float32)
    rgba = np.zeros((depth, width, 4), dtype=np.uint8)

    def _aplicar(mascara_dem: np.ndarray, color: tuple[int, int, int], valor_fuel: float, etiqueta: str):
        n = int(mascara_dem.sum())
        fuel[mascara_dem] = valor_fuel
        rgba[mascara_dem, :3] = color
        rgba[mascara_dem, 3] = 255
        print(f"[ALINEAR] {etiqueta:36s} RGB{color}  fuel={valor_fuel:.2f}  "
              f"{n:>8} celdas ({100.0 * n / fuel.size:.1f}%)")

    # Base (COMPLETA → DEM por afín)
    for archivo, color, valor_fuel in CATEGORIAS_BASE:
        m = _mascara_color(_cargar_rgb(archivo), color)
        _aplicar(_warp_afin(m, M_A, width, depth), color, valor_fuel, archivo)

    # Especies finas (recorte → DEM por homografía encadenada), sobre-escriben base
    for archivo, color, valor_fuel in CATEGORIAS_ESPECIE:
        m = _mascara_color(_cargar_rgb(archivo), color)
        _aplicar(_warp_perspectiva(m, H_crop_dem, width, depth), color, valor_fuel, archivo)

    # Camino al final (COMPLETA → DEM), máxima precedencia
    archivo, color, valor_fuel = CATEGORIA_CAMINO
    m = _mascara_color(_cargar_rgb(archivo), color)
    _aplicar(_warp_afin(m, M_A, width, depth), color, valor_fuel, archivo)

    pct_zero = 100.0 * (fuel == 0.0).sum() / fuel.size
    pct_alto = 100.0 * (fuel >= 0.8).sum() / fuel.size
    pct_clasif = 100.0 * (rgba[..., 3] > 0).sum() / fuel.size
    print(f"[ALINEAR] resumen: {pct_clasif:.1f}% clasificado, "
          f"{pct_zero:.1f}% fuel=0, {pct_alto:.1f}% fuel≥0.8")
    return fuel, rgba


def main() -> None:
    """Genera overlays de diagnóstico para verificar la alineación a ojo."""
    from build_world import WIDTH_METROS, DEPTH_METROS

    out = ROOT / "tools" / "_debug_alineacion"
    out.mkdir(exist_ok=True)

    # IoU de la silueta COMPLETA warpeada sobre la del DEM (validación Stage A).
    M_A = afin_completa_a_dem(WIDTH_METROS, DEPTH_METROS)
    hc = _warp_afin(huella_completa(), M_A, WIDTH_METROS, DEPTH_METROS)
    hd = huella_dem(WIDTH_METROS, DEPTH_METROS).astype(bool)
    iou = (hc & hd).sum() / (hc | hd).sum()
    print(f"[ALINEAR] Stage A IoU(silueta COMPLETA→DEM vs DEM) = {iou:.3f}")
    ov = np.zeros((DEPTH_METROS, WIDTH_METROS, 3), np.uint8)
    ov[..., 0] = hc * 255
    ov[..., 1] = hd * 255
    Image.fromarray(ov).save(out / "siluetas_dem.png")

    _, rgba = clasificar(WIDTH_METROS, DEPTH_METROS)
    Image.fromarray(rgba, mode="RGBA").save(out / "especies_alineado.png")
    print(f"[ALINEAR] overlays en {out}")


if __name__ == "__main__":
    main()
