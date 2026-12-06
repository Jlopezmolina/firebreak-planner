"""Tests de los endpoints FastAPI con TestClient."""
from fastapi.testclient import TestClient

from main import app


def test_health_check():
    with TestClient(app) as client:
        r = client.get("/")
        assert r.status_code == 200
        assert r.json() == {"status": "ok"}


def test_tick_devuelve_lista_de_changed():
    with TestClient(app) as client:
        client.post("/ignite", json={"x": 275.0, "z": 275.0})
        r = client.post("/tick")
        assert r.status_code == 200
        cambios = r.json()["changed"]
        assert isinstance(cambios, list)
        assert len(cambios) > 0
        claves = {"x", "y", "z", "state", "temperature"}
        for c in cambios:
            assert set(c.keys()) == claves
            assert c["state"] in {"AIR", "FUEL", "BURNING", "SMOKE"}
            assert isinstance(c["x"], int) and isinstance(c["y"], int) and isinstance(c["z"], int)
            assert isinstance(c["temperature"], float)


def test_tick_sin_ignite_no_devuelve_cambios():
    with TestClient(app) as client:
        r = client.post("/tick")
        assert r.status_code == 200
        assert r.json() == {"changed": []}


def test_tick_segundo_devuelve_solo_diffs_del_paso():
    with TestClient(app) as client:
        client.post("/ignite", json={"x": 275.0, "z": 275.0})
        primero = client.post("/tick").json()["changed"]
        segundo = client.post("/tick").json()["changed"]
        # Cada respuesta es independiente: el segundo no incluye los del primero.
        # El motor solo emite CHANGED para celdas que cambiaron en ese tick.
        ids_primero = {(c["x"], c["y"], c["z"], c["state"], c["temperature"]) for c in primero}
        ids_segundo = {(c["x"], c["y"], c["z"], c["state"], c["temperature"]) for c in segundo}
        # No exigimos disjuntos (una celda puede cambiar en ambos ticks con valores
        # distintos), pero sí que cada lista refleje SOLO el delta de su tick.
        assert isinstance(primero, list) and isinstance(segundo, list)
        # La forma mínima de garantizar "solo diffs" es comprobar que el set de
        # tuplas no es idéntico entre ticks (la temperatura evoluciona).
        assert ids_primero != ids_segundo


def test_snapshot_arranca_vacio():
    with TestClient(app) as client:
        r = client.get("/snapshot")
        assert r.status_code == 200
        assert r.json() == {"cells": []}


def test_snapshot_tras_ignite_y_ticks():
    with TestClient(app) as client:
        client.post("/ignite", json={"x": 275.0, "z": 275.0})
        for _ in range(3):
            client.post("/tick")
        celdas = client.get("/snapshot").json()["cells"]
        assert len(celdas) > 0
        for c in celdas:
            assert c["state"] in {"BURNING", "SMOKE"}
            assert 0 <= c["x"] < 1598
            assert 0 <= c["z"] < 1393
            assert 0 <= c["y"] < 20


def test_snapshot_tras_reset_vuelve_vacio():
    with TestClient(app) as client:
        client.post("/ignite", json={"x": 275.0, "z": 275.0})
        client.post("/tick")
        client.post("/reset")
        assert client.get("/snapshot").json() == {"cells": []}


def test_reset_limpia_estado():
    with TestClient(app) as client:
        client.post("/ignite", json={"x": 275.0, "z": 275.0})
        client.post("/tick")
        assert client.post("/reset").status_code == 200
        celdas = client.get("/snapshot").json()["cells"]
        assert celdas == []


def test_stats_sin_actividad_devuelve_ceros():
    with TestClient(app) as client:
        r = client.get("/stats")
        assert r.status_code == 200
        d = r.json()
        for campo in ("ticks", "viento", "buoyancy", "presion", "adveccion",
                      "reaccion", "sostener", "halos", "desact", "act"):
            assert d[campo] == 0


def test_stats_acumula_tras_ticks():
    with TestClient(app) as client:
        client.post("/ignite", json={"x": 275.0, "z": 275.0})
        client.post("/tick")
        client.post("/tick")
        d = client.get("/stats").json()
        assert d["ticks"] == 2
        # Algún tiempo de presión debe haberse acumulado tras 2 ticks de un
        # cuadrante activo con BURNING.
        assert d["presion"] > 0


# ─── /firebreak: POST y DELETE ──────────────────────────────────────────

def test_firebreak_post_acepta_payload_completo():
    with TestClient(app) as client:
        r = client.post("/firebreak", json={
            "cells": [[100, 100], [101, 100]],
            "intensidad": 1.0,
        })
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "painted": 2}


def test_firebreak_post_intensidad_default_es_1():
    # Sin intensidad explícita, default 1.0.
    with TestClient(app) as client:
        r = client.post("/firebreak", json={"cells": [[100, 100]]})
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "painted": 1}


def test_firebreak_post_lote_vacio():
    with TestClient(app) as client:
        r = client.post("/firebreak", json={"cells": [], "intensidad": 1.0})
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "painted": 0}


def test_firebreak_post_intensidad_fuera_de_rango_rechaza():
    with TestClient(app) as client:
        # > 1.0
        r = client.post("/firebreak", json={"cells": [[100, 100]], "intensidad": 1.5})
        assert r.status_code == 422
        # < 0.0
        r = client.post("/firebreak", json={"cells": [[100, 100]], "intensidad": -0.1})
        assert r.status_code == 422


def test_firebreak_post_cells_malformado_rechaza():
    with TestClient(app) as client:
        # No lista
        r = client.post("/firebreak", json={"cells": "no-es-lista"})
        assert r.status_code == 422
        # Pares de longitud incorrecta
        r = client.post("/firebreak", json={"cells": [[1, 2, 3]]})
        assert r.status_code == 422
        # Coordenadas no enteras
        r = client.post("/firebreak", json={"cells": [["a", "b"]]})
        assert r.status_code == 422


def test_firebreak_delete_devuelve_undone():
    with TestClient(app) as client:
        client.post("/firebreak", json={"cells": [[100, 100]]})
        r = client.request("DELETE", "/firebreak", json={"cells": [[100, 100]]})
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "undone": 1}


def test_firebreak_delete_celda_nunca_pintada_es_200():
    with TestClient(app) as client:
        # Sin pintar antes — el motor lo trata como no-op silencioso.
        r = client.request("DELETE", "/firebreak", json={"cells": [[200, 200]]})
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "undone": 1}


def test_firebreak_paint_then_reset_tick_no_burning_en_pintada():
    # Pintar una celda vecina al foco antes de ignite + tick → la celda
    # pintada no debería aparecer como BURNING en los diffs del tick.
    with TestClient(app) as client:
        client.post("/firebreak", json={"cells": [[276, 275]], "intensidad": 1.0})
        client.post("/ignite", json={"x": 275.0, "z": 275.0})
        cambios = client.post("/tick").json()["changed"]
        ardiendo_pintada = [
            c for c in cambios
            if c["x"] == 276 and c["z"] == 275 and c["state"] == "BURNING"
        ]
        assert ardiendo_pintada == [], f"celda pintada ardiendo: {ardiendo_pintada}"


# ─── /viento: POST ──────────────────────────────────────────────────────

def test_viento_post_payload_valido():
    with TestClient(app) as client:
        r = client.post("/viento", json={"vx": 10.0, "vz": 5.0})
        assert r.status_code == 200
        assert r.json() == {"status": "ok"}


def test_viento_post_valor_cero():
    # Viento nulo: equivalente a no haber configurado nada. Válido.
    with TestClient(app) as client:
        r = client.post("/viento", json={"vx": 0.0, "vz": 0.0})
        assert r.status_code == 200


def test_viento_post_valores_negativos_y_grandes():
    # Sin rango duro: el usuario decide. La API acepta.
    with TestClient(app) as client:
        r = client.post("/viento", json={"vx": -25.5, "vz": 100.0})
        assert r.status_code == 200


def test_viento_post_payload_malformado_rechaza():
    with TestClient(app) as client:
        # Falta vz
        r = client.post("/viento", json={"vx": 10.0})
        assert r.status_code == 422
        # Falta vx
        r = client.post("/viento", json={"vz": 5.0})
        assert r.status_code == 422
        # No numérico
        r = client.post("/viento", json={"vx": "norte", "vz": 5.0})
        assert r.status_code == 422


def test_viento_post_efecto_en_stats():
    # Tras POST /viento + ticks, /stats.viento debe ser > 0.
    with TestClient(app) as client:
        client.post("/viento", json={"vx": 10.0, "vz": 0.0})
        client.post("/ignite", json={"x": 275.0, "z": 275.0})
        client.post("/tick")
        client.post("/tick")
        d = client.get("/stats").json()
        assert d["viento"] > 0, f"viento debería acumular tiempo (got {d['viento']})"


def test_viento_post_funciona_sin_ignite_previo():
    # Orden libre: el usuario puede fijar viento antes o después de ignite.
    with TestClient(app) as client:
        r = client.post("/viento", json={"vx": 5.0, "vz": 0.0})
        assert r.status_code == 200
        # Y después igniciar sin problemas
        r = client.post("/ignite", json={"x": 275.0, "z": 275.0})
        assert r.status_code == 200


def test_firebreak_reset_borra_efecto():
    # Pintar + reset + ignite + tick: la celda pintada vuelve a su estado
    # natural (FUEL), así que puede arder por convección como en el
    # baseline. Verificamos que /reset deshace el cortafuegos sin tener
    # que hacer DELETE explícito.
    with TestClient(app) as client:
        client.post("/firebreak", json={"cells": [[276, 275]], "intensidad": 1.0})
        client.post("/reset")
        client.post("/ignite", json={"x": 275.0, "z": 275.0})
        cambios = client.post("/tick").json()["changed"]
        # No verificamos que (276,275) arda en este tick concreto (puede
        # tardar más); sólo que /reset + ignite produce una corrida normal
        # con BURNING en general (no hay nada bloqueado).
        burning_total = [c for c in cambios if c["state"] == "BURNING"]
        assert len(burning_total) > 0, "tras /reset + ignite, debería haber BURNING"


# ─── /humo_virtual: POST ────────────────────────────────────────────────

def test_humo_virtual_post_activo_true():
    with TestClient(app) as client:
        r = client.post("/humo_virtual", json={"activo": True})
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "activo": True}


def test_humo_virtual_post_activo_false():
    with TestClient(app) as client:
        r = client.post("/humo_virtual", json={"activo": False})
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "activo": False}


def test_humo_virtual_post_payload_malformado_rechaza():
    with TestClient(app) as client:
        # Falta el campo
        r = client.post("/humo_virtual", json={})
        assert r.status_code == 422
        # Tipo incorrecto: pydantic acepta "true"/"false" como string? no
        # con bool estricto. Lo verificamos.
        r = client.post("/humo_virtual", json={"activo": "quizás"})
        assert r.status_code == 422


def test_humo_virtual_off_corta_columna():
    # Con humo OFF + ignición + tick, los diffs no deben contener SMOKE
    # en niveles muy altos (la columna virtual desaparece). El SMOKE real
    # en y_superficie sigue saliendo cuando arde algo, pero aquí solo
    # comprobamos lo aéreo.
    with TestClient(app) as client:
        client.post("/reset")
        client.post("/humo_virtual", json={"activo": False})
        client.post("/ignite", json={"x": 799.0, "z": 696.0})
        # Algunos ticks para que la advección caliente celdas AIR.
        for _ in range(15):
            client.post("/tick")
        cambios_finales = client.post("/tick").json()["changed"]
        # y_superficie está en torno a 10-11 en esta zona. Cualquier SMOKE
        # con y >= 14 sería columna virtual, que debe estar apagada.
        smoke_aereo = [c for c in cambios_finales
                       if c["state"] == "SMOKE" and c["y"] >= 14]
        assert smoke_aereo == [], (
            f"humo OFF debería bloquear SMOKE aéreo, llegaron: {smoke_aereo[:3]}"
        )


# ─── /fuel_map: GET ─────────────────────────────────────────────────────

def test_fuel_map_get_dimensiones_correctas():
    # El world.dat actual es 1598×1393. El endpoint debe devolver
    # exactamente W*H bytes con esos headers.
    with TestClient(app) as client:
        r = client.get("/fuel_map")
        assert r.status_code == 200
        assert r.headers["X-Width"] == "1598"
        assert r.headers["X-Height"] == "1393"
        assert len(r.content) == 1598 * 1393


def test_fuel_map_get_no_uniforme_y_en_rango():
    # El world.dat tiene fuel derivado de la
    # clasificación hiperespectral en data/hyperspectral/. Verificamos:
    #   - Tamaño correcto del payload.
    #   - Al menos 2 bytes distintos (variación efectiva).
    #   - Todos los bytes en [0, 255] (siempre cierto para `bytes`,
    #     pero protege contra encoding accidental que devolviera str).
    with TestClient(app) as client:
        r = client.get("/fuel_map")
        assert r.status_code == 200
        assert len(r.content) == 1598 * 1393
        # Muestrear todo el mapa: la clasificación respeta la huella
        # del escaneo, así que las filas superiores (sobre la huella) son fuel=0;
        # un muestreo solo del inicio daría un único valor.
        distintos = set(r.content)
        assert len(distintos) >= 2, (
            "fuel_map uniforme — ¿build_world.py no aplicó hiperespectrales?"
        )
        assert all(0 <= b <= 255 for b in r.content[:1000])


def test_fuel_map_get_idempotente():
    # Llamadas sucesivas devuelven el mismo contenido (mapa estático).
    with TestClient(app) as client:
        r1 = client.get("/fuel_map").content
        r2 = client.get("/fuel_map").content
        assert r1 == r2


# ─── /quadrants: GET ────────────────────────────────────────────────────

def test_quadrants_get_motor_frio():
    # Sin arrancar el motor: shape (0,0) y activos vacío. No fuerza el
    # subproceso.
    with TestClient(app) as client:
        r = client.get("/quadrants")
        assert r.status_code == 200
        d = r.json()
        assert d["shape"] == [0, 0]
        assert d["activos"] == []


def test_quadrants_get_tras_ignite():
    with TestClient(app) as client:
        client.post("/reset")
        client.post("/ignite", json={"x": 275.0, "z": 275.0})
        client.post("/tick")
        d = client.get("/quadrants").json()
        # Shape coherente con el world: 32×28 con CELDAS_QUAD = 50.
        assert d["shape"] == [32, 28], f"shape inesperada: {d['shape']}"
        assert d["tamano_celdas"] == [50, 50]
        # Hay al menos un cuadrante activo
        assert len(d["activos"]) > 0, "tras IGNITE+TICK no hay activos"
        # Todos los ids están en rango
        qx, qz = d["shape"]
        total = qx * qz
        for qid in d["activos"]:
            assert 0 <= qid < total, f"id fuera de rango: {qid}"


def test_quadrants_get_tras_reset():
    with TestClient(app) as client:
        client.post("/ignite", json={"x": 275.0, "z": 275.0})
        client.post("/tick")
        client.post("/reset")
        d = client.get("/quadrants").json()
        assert d["activos"] == [], (
            f"tras /reset debería haber 0 activos, hay: {d['activos']}"
        )


def test_humo_virtual_toggle_idempotente():
    # Llamar dos veces con el mismo valor no rompe nada.
    with TestClient(app) as client:
        r1 = client.post("/humo_virtual", json={"activo": True})
        r2 = client.post("/humo_virtual", json={"activo": True})
        assert r1.status_code == 200 and r2.status_code == 200
        r3 = client.post("/humo_virtual", json={"activo": False})
        r4 = client.post("/humo_virtual", json={"activo": False})
        assert r3.status_code == 200 and r4.status_code == 200


# ─── modo de física: /status y /reset con physics_mode ─────────────────

def test_status_default_surface():
    with TestClient(app) as client:
        r = client.get("/status")
        assert r.status_code == 200
        assert r.json() == {"physics_mode": "surface"}


def test_reset_sin_body_no_cambia_modo():
    with TestClient(app) as client:
        r = client.post("/reset")
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "physics_mode": "surface"}


def test_reset_conmuta_a_volumetric():
    with TestClient(app) as client:
        r = client.post("/reset", json={"physics_mode": "volumetric"})
        assert r.status_code == 200
        assert r.json() == {"status": "ok", "physics_mode": "volumetric"}
        # El modo persiste: una consulta posterior lo refleja.
        assert client.get("/status").json() == {"physics_mode": "volumetric"}


def test_reset_modo_invalido_es_422():
    with TestClient(app) as client:
        r = client.post("/reset", json={"physics_mode": "turbo"})
        assert r.status_code == 422


# ── Trazado automático: /trazar ────────────────────────────────────────

def test_trazar_devuelve_camino_entre_puntos_cercanos():
    with TestClient(app) as client:
        r = client.post("/trazar", json={
            "origen": {"x": 799, "z": 696},
            "destino": {"x": 820, "z": 710},
        })
        assert r.status_code == 200
        cells = r.json()["cells"]
        assert len(cells) > 0
        assert cells[0] == [799, 696] and cells[-1] == [820, 710]
        # Contiguo: cada paso a una celda vecina (8-conexa).
        for (x0, z0), (x1, z1) in zip(cells, cells[1:]):
            assert max(abs(x1 - x0), abs(z1 - z0)) == 1


def test_trazar_acepta_pesos_personalizados():
    with TestClient(app) as client:
        r = client.post("/trazar", json={
            "origen": {"x": 799, "z": 696},
            "destino": {"x": 815, "z": 700},
            "pesos": {"w_pendiente": 50.0},
        })
        assert r.status_code == 200
        assert len(r.json()["cells"]) > 0


def test_trazar_defaults_coincide_con_costeparams():
    # El endpoint debe reflejar los defaults de CosteParams (única fuente de verdad
    # que consume el HUD), no números hardcodeados. Si cambian en pathfinding.py,
    # este test sigue pasando y el HUD se entera.
    from pathfinding import CosteParams
    p = CosteParams()
    with TestClient(app) as client:
        r = client.get("/trazar/defaults")
        assert r.status_code == 200
        assert r.json() == {
            "w_longitud": p.w_longitud,
            "w_pendiente": p.w_pendiente,
            "w_biomasa": p.w_biomasa,
            "w_especies": p.w_especies,
        }


def test_trazar_fuera_de_rango_devuelve_vacio():
    with TestClient(app) as client:
        r = client.post("/trazar", json={
            "origen": {"x": -5, "z": -5},
            "destino": {"x": 800, "z": 700},
        })
        assert r.status_code == 200
        assert r.json()["cells"] == []


def test_trazar_falta_campo_es_422():
    with TestClient(app) as client:
        r = client.post("/trazar", json={"origen": {"x": 1, "z": 2}})
        assert r.status_code == 422
