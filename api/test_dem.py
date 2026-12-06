"""Tests de api/dem.py — altura fina por celda desde el heightmap."""
import dem
from dem import DEM


def test_dem_carga_y_forma():
    d = DEM()
    assert d.elev.shape == (dem.DEPTH, dem.WIDTH)
    assert d.slope.shape == (dem.DEPTH, dem.WIDTH)


def test_elevacion_en_rango_fisico():
    d = DEM()
    # Toda celda debe caer dentro de [ELEV_MIN, ELEV_MAX] (con margen de coma flotante).
    assert d.elev.min() >= dem.ELEV_MIN - 0.01
    assert d.elev.max() <= dem.ELEV_MAX + 0.01


def test_terreno_tiene_relieve():
    d = DEM()
    # No es un plano: hay variación de elevación y pendientes > 0.
    assert d.elev.max() - d.elev.min() > 1.0
    assert d.slope.max() > 0.0


def test_elevacion_y_pendiente_devuelven_float():
    d = DEM()
    e = d.elevacion(799, 696)  # ignición central de los benchmarks
    p = d.pendiente(799, 696)
    assert isinstance(e, float) and dem.ELEV_MIN - 0.01 <= e <= dem.ELEV_MAX + 0.01
    assert isinstance(p, float) and p >= 0.0


def test_clamp_fuera_de_rango():
    d = DEM()
    # Fuera de rango → clamp al borde, sin excepción y mismo valor que el borde.
    assert d.elevacion(-5, -5) == d.elevacion(0, 0)
    assert d.elevacion(dem.WIDTH + 100, dem.DEPTH + 100) == d.elevacion(dem.WIDTH - 1, dem.DEPTH - 1)


def test_en_rango():
    assert DEM.en_rango(0, 0)
    assert DEM.en_rango(dem.WIDTH - 1, dem.DEPTH - 1)
    assert not DEM.en_rango(-1, 0)
    assert not DEM.en_rango(dem.WIDTH, 0)
    assert not DEM.en_rango(0, dem.DEPTH)
