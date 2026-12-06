"""Tests de tools/alinear_hiperespectral.py.

Verifican que las dos etapas de alineación producen transformaciones válidas y
que la clasificación cuadrada sobre el DEM tiene las propiedades esperadas:
respeta la huella del escaneo, conserva los colores de especie que lee la API,
y deriva un fuel coherente.
"""
from __future__ import annotations

import numpy as np
import pytest

import alinear_hiperespectral as ali
from build_world import WIDTH_METROS, DEPTH_METROS

# Marco reducido para tests rápidos no aplica: la alineación trabaja sobre el
# DEM real. Cacheamos la clasificación una vez por módulo.


@pytest.fixture(scope="module")
def clasif():
    fuel, rgba = ali.clasificar(WIDTH_METROS, DEPTH_METROS)
    return fuel, rgba


def test_stage_a_alinea_siluetas():
    # La afín COMPLETA→DEM debe solapar bien ambas siluetas del escaneo.
    M = ali.afin_completa_a_dem(WIDTH_METROS, DEPTH_METROS)
    hc = ali._warp_afin(ali.huella_completa(), M, WIDTH_METROS, DEPTH_METROS)
    hd = ali.huella_dem(WIDTH_METROS, DEPTH_METROS).astype(bool)
    iou = (hc & hd).sum() / (hc | hd).sum()
    assert iou > 0.85, f"IoU silueta demasiado baja: {iou:.3f}"


def test_stage_b_homografia_valida():
    # La homografía recorte→COMPLETA es invertible (no degenerada).
    H = ali.homografia_crop_a_completa()
    assert H.shape == (3, 3)
    assert abs(np.linalg.det(H)) > 1e-6


def test_fuel_shape_y_rango(clasif):
    fuel, _ = clasif
    assert fuel.shape == (DEPTH_METROS, WIDTH_METROS)
    assert fuel.min() >= 0.0 and fuel.max() <= 1.0


def test_fuel_no_uniforme(clasif):
    fuel, _ = clasif
    assert len(np.unique(np.round(fuel, 2))) >= 3


def test_especies_conserva_colores_protegidos(clasif):
    # api/pathfinding.py lee la zona protegida por color exacto: el mapa debe
    # contener pinus (cian), encina (violeta) y quejigo (naranja).
    _, rgba = clasif
    rgb = rgba[..., :3]
    for color in [(0, 255, 255), (127, 0, 255), (255, 128, 0)]:
        presente = np.all(rgb == np.array(color), axis=-1).any()
        assert presente, f"falta la especie protegida RGB{color}"


def test_clasificacion_dentro_de_huella(clasif):
    # Lo clasificado debe caer mayoritariamente dentro de la huella del DEM
    # (no estirado por todo el frame como en el bug anterior).
    _, rgba = clasif
    clasificado = rgba[..., 3] > 0
    huella = ali.huella_dem(WIDTH_METROS, DEPTH_METROS).astype(bool)
    dentro = (clasificado & huella).sum() / max(1, clasificado.sum())
    assert dentro > 0.9, f"solo {dentro:.1%} de lo clasificado cae en la huella"
