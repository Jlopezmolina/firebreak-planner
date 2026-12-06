"""Tests del endpoint /evaluar — recolección de factores."""
from fastapi.testclient import TestClient

from main import app

FOCO = {"x": 825, "z": 560}
CLAVES = {"ticks", "area_quemada", "protegidas_total",
          "protegidas_quemadas", "contenido", "tick_primera_proteccion"}


def _anillo(cx: int, cz: int, r_in: int, r_out: int):
    """Anillo de celdas (cortafuegos) alrededor de (cx, cz)."""
    cells = []
    for dz in range(-r_out, r_out + 1):
        for dx in range(-r_out, r_out + 1):
            d2 = dx * dx + dz * dz
            if r_in * r_in <= d2 <= r_out * r_out:
                cells.append([cx + dx, cz + dz])
    return cells


def test_evaluar_devuelve_factores():
    with TestClient(app) as client:
        r = client.post("/evaluar", json={"focos": [FOCO], "ticks": 25})
        assert r.status_code == 200
        d = r.json()
        assert CLAVES <= set(d)
        assert d["area_quemada"] > 0          # el fuego se propaga
        assert d["protegidas_total"] > 0      # el mapa tiene especies valiosas


def test_evaluar_determinista():
    with TestClient(app) as client:
        a = client.post("/evaluar", json={"focos": [FOCO], "ticks": 20}).json()
        b = client.post("/evaluar", json={"focos": [FOCO], "ticks": 20}).json()
        assert a == b


def test_firebreak_reduce_area_quemada():
    # Un anillo de cortafuegos alrededor del foco debe contener el fuego →
    # menos área quemada que sin cortafuegos.
    anillo = _anillo(825, 560, 8, 13)
    with TestClient(app) as client:
        sin = client.post("/evaluar", json={"focos": [FOCO], "ticks": 25}).json()
        con = client.post("/evaluar", json={
            "focos": [FOCO], "firebreak_cells": anillo, "ticks": 25}).json()
        assert con["area_quemada"] < sin["area_quemada"], (
            f"el cortafuegos no redujo el área: sin={sin['area_quemada']}, "
            f"con={con['area_quemada']}"
        )


def test_evaluar_sin_focos_es_422():
    with TestClient(app) as client:
        assert client.post("/evaluar", json={"ticks": 10}).status_code == 422


def test_evaluar_ticks_fuera_de_rango_es_422():
    with TestClient(app) as client:
        r = client.post("/evaluar", json={"focos": [FOCO], "ticks": 0})
        assert r.status_code == 422


# ── Métrica compuesta (mayor = mejor) ───────────────────────────────────

def test_puntuar_funcion_pura():
    import evaluacion
    factores = {"ticks": 100, "area_quemada": 500, "protegidas_total": 1000,
                "protegidas_quemadas": 100, "contenido": False,
                "tick_primera_proteccion": 40}
    r = evaluacion.puntuar(factores, area_baseline=1000, coste_camino=300.0,
                           n_celdas_camino=50, ticks=100, pesos=evaluacion.PesosMetrica())
    assert "puntuacion" in r and "desglose" in r and "factores_crudos" in r
    assert 0.0 <= r["puntuacion"] <= 1.0   # pesos default suman 1, factores en [0,1]
    # Más zona protegida quemada → PEOR (menor) puntuación (mayor = mejor).
    peor = evaluacion.puntuar({**factores, "protegidas_quemadas": 500},
                              1000, 300.0, 50, 100, evaluacion.PesosMetrica())
    assert peor["puntuacion"] < r["puntuacion"]
    # Más área salvada (menos quemada) → MEJOR (mayor) puntuación.
    mejor = evaluacion.puntuar({**factores, "area_quemada": 100},
                               1000, 300.0, 50, 100, evaluacion.PesosMetrica())
    assert mejor["puntuacion"] > r["puntuacion"]


def test_puntuar_endpoint_estructura():
    anillo = _anillo(825, 560, 8, 13)
    with TestClient(app) as client:
        r = client.post("/puntuar", json={
            "focos": [FOCO], "firebreak_cells": anillo, "ticks": 20})
        assert r.status_code == 200
        d = r.json()
        assert "puntuacion" in d and "desglose" in d
        assert 0.0 <= d["puntuacion"] <= 1.0
        assert set(d["desglose"]) == {"eficacia", "proteccion", "tiempo", "coste_eficiencia"}


def test_puntuar_pesos_personalizados():
    anillo = _anillo(825, 560, 8, 13)
    with TestClient(app) as client:
        r = client.post("/puntuar", json={
            "focos": [FOCO], "firebreak_cells": anillo, "ticks": 20,
            "pesos": {"w_eficacia": 1.0, "w_proteccion": 0.0,
                      "w_tiempo": 0.0, "w_coste_eficiencia": 0.0}})
        assert r.status_code == 200
        # Solo eficacia: la puntuación = valor del factor eficacia.
        d = r.json()
        assert abs(d["puntuacion"] - d["desglose"]["eficacia"]["valor"]) < 1e-6


def test_puntuar_sin_camino_es_422():
    with TestClient(app) as client:
        assert client.post("/puntuar", json={"focos": [FOCO]}).status_code == 422


# ── Evaluación del incendio real (sesión en vivo) ───────────────────────

def test_resultado_acumula_factores_en_vivo():
    import resultado
    resultado.reset_sesion()
    # Antes de arder, un tick sin BURNING no cuenta.
    resultado.acumular_tick([{"x": 0, "y": 0, "z": 0, "state": "AIR", "temperature": 0.0}])
    assert resultado.factores()["ticks"] == 0
    # Un tick con BURNING empieza a contar y suma área.
    resultado.acumular_tick([{"x": 10, "y": 5, "z": 10, "state": "BURNING", "temperature": 800.0}])
    f = resultado.factores()
    assert f["ticks"] == 1 and f["area_quemada"] == 1


def test_resultado_endpoint_tras_sesion():
    with TestClient(app) as client:
        client.post("/reset")
        client.post("/ignite", json={"x": 825, "z": 560})
        for _ in range(25):
            client.post("/tick")
        r = client.post("/resultado")
        assert r.status_code == 200
        d = r.json()
        assert "puntuacion" in d and "desglose" in d
        assert d["factores_crudos"]["area_quemada"] > 0
        assert d["factores_crudos"]["ticks"] > 0


def test_resultado_sin_incendio_es_400():
    with TestClient(app) as client:
        client.post("/reset")
        assert client.post("/resultado").status_code == 400
