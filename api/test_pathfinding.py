"""Tests de api/pathfinding.py — A* del trazado automático."""
import numpy as np

import pathfinding
from pathfinding import CosteParams, Pathfinder


def _grid(w, h):
    """Grid plano: pendiente 0, fuel 0, sin especies penalizadas."""
    z = np.zeros((h, w), dtype=np.float32)
    return Pathfinder(z.copy(), z.copy(), np.zeros((h, w), dtype=bool))


def _es_contiguo(camino):
    for (x0, z0), (x1, z1) in zip(camino, camino[1:]):
        if max(abs(x1 - x0), abs(z1 - z0)) != 1:
            return False
    return True


def test_camino_conecta_origen_y_destino():
    pf = _grid(10, 10)
    camino = pf.buscar((0, 0), (9, 9))
    assert camino, "debe encontrar camino en grid plano"
    assert camino[0] == [0, 0] and camino[-1] == [9, 9]
    assert _es_contiguo(camino)


def test_origen_igual_destino():
    pf = _grid(10, 10)
    assert pf.buscar((3, 3), (3, 3)) == [[3, 3]]


def test_fuera_de_rango_devuelve_vacio():
    pf = _grid(10, 10)
    assert pf.buscar((-1, 0), (9, 9)) == []
    assert pf.buscar((0, 0), (10, 10)) == []


def test_determinista():
    pf = _grid(12, 12)
    a = pf.buscar((0, 0), (11, 5))
    b = pf.buscar((0, 0), (11, 5))
    assert a == b


def test_evita_celdas_penalizadas():
    # Muro de especie penalizada en la columna x=2 salvo un hueco en z=4.
    w, h = 6, 6
    penal = np.zeros((h, w), dtype=bool)
    penal[:, 2] = True
    penal[4, 2] = False  # hueco
    z = np.zeros((h, w), dtype=np.float32)
    # w_especies alto fuerza a rodear por el hueco.
    pf = Pathfinder(z.copy(), z.copy(), penal)
    camino = pf.buscar((0, 0), (5, 0), CosteParams(w_especies=1000.0))
    assert camino and camino[0] == [0, 0] and camino[-1] == [5, 0]
    # Ninguna celda del camino cae en el muro (salvo el hueco permitido).
    for x, zc in camino:
        assert not (x == 2 and zc != 4), f"el camino cruza el muro en ({x},{zc})"


def test_evita_pendiente_alta():
    # Banda de pendiente alta en x=2 salvo hueco en z=0 → el camino la rodea.
    w, h = 6, 4
    slope = np.zeros((h, w), dtype=np.float32)
    slope[:, 2] = 50.0
    slope[0, 2] = 0.0  # hueco sin pendiente
    z = np.zeros((h, w), dtype=np.float32)
    pf = Pathfinder(slope, z.copy(), np.zeros((h, w), dtype=bool))
    camino = pf.buscar((0, 3), (5, 3), CosteParams(w_pendiente=100.0))
    assert camino
    for x, zc in camino:
        assert not (x == 2 and zc != 0), "el camino cruza la banda de pendiente"


# ── Datos reales ──────────────────────────────────────────────────────────────

def test_cargar_fuel_forma_y_rango():
    fuel = pathfinding.cargar_fuel()
    assert fuel.shape == (pathfinding.dem.DEPTH, pathfinding.dem.WIDTH)
    assert 0.0 <= float(fuel.min()) and float(fuel.max()) <= 1.0


def test_pathfinder_real_encuentra_camino_cercano():
    pf = Pathfinder.desde_archivos()
    # Dos puntos cercanos en metros → camino corto, rápido de calcular.
    camino = pf.buscar((799, 696), (820, 710))
    assert camino, "debe encontrar camino entre puntos cercanos reales"
    assert camino[0] == [799, 696] and camino[-1] == [820, 710]
    assert _es_contiguo(camino)
