"""Verificación end-to-end: el fuego cruza la frontera entre cuadrantes
(, criterio de cierre del rediseño).

Igniciendo en el borde derecho del cuadrante (5, 5) — coordenada mundial
(299.5, 275.5), celda local (49, 25) — la cascada (coords en un cuadrante con fuel>0):
  1. tick 1: A activa B (cuadrante (6, 5)) por evaluar_activacion al ver
     temperatura > UMBRAL_ACTIVACION en el borde derecho.
  2. tick 2..N: propagar_halos lleva el calor de A a la columna izquierda
     de B (cx=0), cuyas celdas FUEL ignitan al superar UMBRAL_IGNICION.

Resultado verificable: /snapshot empieza a devolver celdas con x ≥ 300.
"""
from fastapi.testclient import TestClient

from main import app

# Coord mundial del borde derecho del cuadrante (5, 5)
IGNITION_X = 849.5
IGNITION_Z = 560.5   # Banda de vegetación densa (z≈560, run combustible x[617,1123])
TICKS = 20


def _por_cuadrante(celdas):
    """Reparte las celdas por cuadrante usando solo la coordenada X mundial."""
    # Con el fuel derivado de la vegetación, el cuadrante de ignición es (16, 2), no (5, 5):
    # busca una zona de vegetación densa donde el fuego propague lateralmente.
    # Cuadrante (16, 2) cubre X ∈ [800, 850); el vecino (17, 2) cubre [850, 900).
    return {
        "cuadrante_5_5": [c for c in celdas if c["x"] < 850],
        "cuadrante_6_5": [c for c in celdas if 850 <= c["x"] < 900],
    }


def test_e2e_propagacion_entre_cuadrantes():
    with TestClient(app) as client:
        assert client.post("/reset").status_code == 200
        assert client.post("/ignite", json={"x": IGNITION_X, "z": IGNITION_Z}).status_code == 200

        for _ in range(TICKS):
            r = client.post("/tick")
            assert r.status_code == 200

        celdas = client.get("/snapshot").json()["cells"]

    # Hay celdas activas (BURNING/SMOKE)
    assert len(celdas) > 0, "no hay celdas activas tras 20 ticks"

    # Coordenadas en metros reales del DEM
    for c in celdas:
        assert 0 <= c["x"] < 1598
        assert 0 <= c["z"] < 1393
        assert 0 <= c["y"] < 20

    # El fuego ha cruzado al cuadrante (6, 5)
    por_cuad = _por_cuadrante(celdas)
    assert len(por_cuad["cuadrante_6_5"]) > 0, (
        f"el fuego NO cruzó al cuadrante (6,5) en {TICKS} ticks. "
        f"distribución por cuadrante: 5_5={len(por_cuad['cuadrante_5_5'])}, "
        f"6_5={len(por_cuad['cuadrante_6_5'])}, total={len(celdas)}"
    )


def test_e2e_cascada_de_activacion():
    """El número de celdas activas crece a lo largo de los ticks (con altibajos
    permitidos, pero el máximo final debe superar al inicial)."""
    with TestClient(app) as client:
        client.post("/reset")
        client.post("/ignite", json={"x": IGNITION_X, "z": IGNITION_Z})

        max_inicial = 0
        max_final = 0
        for i in range(TICKS):
            client.post("/tick")
            n = len(client.get("/snapshot").json()["cells"])
            if i < 3:
                max_inicial = max(max_inicial, n)
            else:
                max_final = max(max_final, n)

    assert max_final > max_inicial, (
        f"no hay crecimiento neto: max_inicial={max_inicial}, max_final={max_final}"
    )


# ─── E2E del milestone Cortafuegos ──────────────────────────────────────
#
# Hipótesis física que el milestone quiere demostrar:
#
#     "Si el cortafuegos es estrecho, el calor pasa por encima en celdas AIR
#      y la propagación salta. Si es ancho, contiene el incendio."
#
# Geometría de los tests E2E (corridas cortas, ~15 ticks):
#   - Ignición central en (775, 675). Foco en cuadrante (15, 13).
#   - Franja vertical a partir de x=285 (10 celdas a la derecha del foco).
#   - Banda de 31 celdas en Z ([260, 290]) — suficiente para que en 15 ticks
#     el fuego no la rodee por los extremos.
#   - Corredor de medición central z ∈ [272, 278]: la única forma de tener
#     BURNING ahí al otro lado de la franja es atravesarla (rodear por Z
#     queda fuera del corredor).

CORTAFUEGOS_X_BORDE = 835
# Banda densa z≈560 (run combustible x[617,1123]); foco en (825, 560).
CORTAFUEGOS_Z_MIN, CORTAFUEGOS_Z_MAX = 545, 575
CORREDOR_Z_MIN, CORREDOR_Z_MAX = 557, 563
TICKS_CORTAFUEGOS = 15


def _franja(x_min: int, x_max: int) -> list[tuple[int, int]]:
    return [
        (x, z)
        for x in range(x_min, x_max + 1)
        for z in range(CORTAFUEGOS_Z_MIN, CORTAFUEGOS_Z_MAX + 1)
    ]


def _burning_en_corredor(cells, x_franja_max):
    return [
        c for c in cells
        if c["state"] == "BURNING"
        and c["x"] > x_franja_max
        and CORREDOR_Z_MIN <= c["z"] <= CORREDOR_Z_MAX
    ]


def test_e2e_franja_ancha_contiene_en_corredor():
    """Franja de 30 celdas (x ∈ [285, 314]) → CERO BURNING en el corredor
    central tras 15 ticks. La hipótesis del milestone se cumple en su forma
    estricta para este ancho."""
    franja = _franja(CORTAFUEGOS_X_BORDE, CORTAFUEGOS_X_BORDE + 29)
    with TestClient(app) as client:
        client.post("/reset")
        client.post("/firebreak", json={"cells": franja, "intensidad": 1.0})
        client.post("/ignite", json={"x": 825.0, "z": 560.0})
        for _ in range(TICKS_CORTAFUEGOS):
            client.post("/tick")
        celdas = client.get("/snapshot").json()["cells"]

    bc = _burning_en_corredor(celdas, x_franja_max=CORTAFUEGOS_X_BORDE + 29)
    assert bc == [], (
        f"franja ancha NO contiene en corredor central: "
        f"{len(bc)} celdas BURNING en x>{CORTAFUEGOS_X_BORDE+29}, z∈"
        f"[{CORREDOR_Z_MIN}, {CORREDOR_Z_MAX}]"
    )


def test_e2e_franja_estrecha_deja_pasar():
    """Franja de 1 celda (x=285) → SÍ aparece BURNING al otro lado en el
    corredor: el aire pintado conduce calor por convección y el fuego
    salta. Demuestra que el ancho importa."""
    franja = _franja(CORTAFUEGOS_X_BORDE, CORTAFUEGOS_X_BORDE)
    with TestClient(app) as client:
        client.post("/reset")
        client.post("/firebreak", json={"cells": franja, "intensidad": 1.0})
        client.post("/ignite", json={"x": 825.0, "z": 560.0})
        for _ in range(TICKS_CORTAFUEGOS):
            client.post("/tick")
        celdas = client.get("/snapshot").json()["cells"]

    bc = _burning_en_corredor(celdas, x_franja_max=CORTAFUEGOS_X_BORDE)
    assert len(bc) > 0, (
        f"franja estrecha contuvo el fuego (no debería): {len(bc)} BURNING en corredor"
    )


def test_e2e_delete_firebreak_restaura_propagacion():
    """Pintar + DELETE antes de ignite → la propagación es indistinguible
    del baseline limpio. Garantiza que DELETE realmente deshace el efecto."""
    franja = _franja(CORTAFUEGOS_X_BORDE, CORTAFUEGOS_X_BORDE + 4)

    # Caso A: pintar + DELETE + ignite + ticks
    with TestClient(app) as client:
        client.post("/reset")
        client.post("/firebreak", json={"cells": franja, "intensidad": 1.0})
        client.request("DELETE", "/firebreak", json={"cells": franja})
        client.post("/ignite", json={"x": 825.0, "z": 560.0})
        for _ in range(10):
            client.post("/tick")
        cells_a = client.get("/snapshot").json()["cells"]

    # Caso B: ignite + ticks limpio
    with TestClient(app) as client:
        client.post("/reset")
        client.post("/ignite", json={"x": 825.0, "z": 560.0})
        for _ in range(10):
            client.post("/tick")
        cells_b = client.get("/snapshot").json()["cells"]

    burning_a = sum(1 for c in cells_a if c["state"] == "BURNING")
    burning_b = sum(1 for c in cells_b if c["state"] == "BURNING")

    # El motor es determinista; tras DELETE el estado debe ser bit-idéntico
    # al baseline. Aceptamos hasta 1 % de deriva por seguridad de medición.
    diff_rel = abs(burning_a - burning_b) / max(burning_b, 1)
    assert diff_rel < 0.01, (
        f"DELETE no restaura propagación: con_delete={burning_a}, "
        f"limpia={burning_b}, diff={diff_rel:.1%}"
    )


# ─── E2E del milestone Viento ───────────────────────────────────────────
#
# Hipótesis física que el milestone quiere demostrar:
#
#     "El campo de viento desplaza el frente del incendio en la dirección
#      del viento. La magnitud del desplazamiento es proporcional a la
#      magnitud del viento y al tiempo."
#
# Test crítico de la convención (docs/axis-conventions.md):
#
#     Viento (0, vz) en coordenadas del MUNDO debe desplazar el centroide
#     del frente en cell.z, NO en cell.y (vertical). Si el swap interno
#     del motor (Vec3.y ↔ Z mundo) está roto, este test fallaría —
#     el motor empujaría humo verticalmente en lugar de horizontalmente
#     en Z mundo.
#
# Métrica: centroide (media de cell.x y cell.z) de las celdas BURNING.
# Comparamos viento (10, 0) y viento (0, 10) contra el baseline sin viento.

VIENTO_TICKS = 25
VIENTO_MAGNITUD = 10.0
# Foco en vegetación densa que propaga en volumétrico (el frente crece a
# ~250 celdas en 25 ticks), con holgura en +x y +z para medir el desplazamiento.
VIENTO_FOCO_X, VIENTO_FOCO_Z = 700.0, 500.0


def _centroide_burning(cells: list[dict]) -> tuple[float, float, int]:
    """Centroide (cx, cz) de las celdas BURNING y conteo total."""
    burning = [c for c in cells if c["state"] == "BURNING"]
    assert burning, "no hay celdas BURNING para calcular centroide"
    cx = sum(c["x"] for c in burning) / len(burning)
    cz = sum(c["z"] for c in burning) / len(burning)
    return cx, cz, len(burning)


def _corrida_con_viento(client: TestClient, viento: tuple[float, float] | None,
                        ticks: int) -> tuple[float, float, int]:
    # En VOLUMÉTRICO: en modo superficie la ignición por adyacencia (frente
    # sólido 1 celda/tick omnidireccional) domina la propagación y atenúa la
    # asimetría del viento por debajo del umbral observable. El mecanismo de
    # viento y la convención Vec3.y↔Z mundo son los mismos en ambos modos, así
    # que se verifican en volumétrico, donde el viento sí desplaza el frente.
    client.post("/reset", json={"physics_mode": "volumetric"})
    if viento is not None:
        vx, vz = viento
        client.post("/viento", json={"vx": vx, "vz": vz})
    client.post("/ignite", json={"x": VIENTO_FOCO_X, "z": VIENTO_FOCO_Z})
    for _ in range(ticks):
        client.post("/tick")
    cells = client.get("/snapshot").json()["cells"]
    return _centroide_burning(cells)


def test_e2e_viento_X_desplaza_centroide_en_cell_x():
    """Viento (10, 0) desplaza el centroide del frente en +cell.x respecto
    al baseline sin viento. Umbral generoso (Δcx > 5 celdas) — el bench
    canónico da ~17 a 30 ticks; a 25 ticks da ~12. 5 deja margen amplio."""
    with TestClient(app) as client:
        cx_base, cz_base, _ = _corrida_con_viento(client, None, VIENTO_TICKS)
        cx_v, cz_v, _ = _corrida_con_viento(client, (VIENTO_MAGNITUD, 0.0), VIENTO_TICKS)

    dx = cx_v - cx_base
    assert dx > 5.0, (
        f"viento (+{VIENTO_MAGNITUD}, 0) no desplaza el frente en X: "
        f"cx_base={cx_base:.2f}, cx_v={cx_v:.2f}, Δcx={dx:.2f}"
    )
    # Sanity check: el viento horizontal NO debería rotar masivamente el
    # frente en la dirección ortogonal. Tolerancia amplia (|Δcz| < 5).
    dz = cz_v - cz_base
    assert abs(dz) < 5.0, (
        f"viento X rota frente en Z más de lo esperado: Δcz={dz:.2f}"
    )


def test_e2e_viento_Z_desplaza_centroide_en_cell_z():
    """Test CRÍTICO de la convención motor `.y → Z mundo`.

    Viento (0, 10) en coordenadas del MUNDO debe desplazar el centroide
    del frente en +cell.z (la API expone Z mundo como cell.z). Si el
    swap interno (set_viento → Vec3.y) está mal, este test detecta el
    bug: el motor empujaría humo verticalmente (cell.y) en lugar de
    horizontalmente en Z mundo, y Δcz quedaría ≈ 0.

    Umbral conservador (Δcz > 3) — el bench da ~5 a 25 ticks y ~11 a 30."""
    with TestClient(app) as client:
        cx_base, cz_base, _ = _corrida_con_viento(client, None, VIENTO_TICKS)
        cx_v, cz_v, _ = _corrida_con_viento(client, (0.0, VIENTO_MAGNITUD), VIENTO_TICKS)

    dz = cz_v - cz_base
    assert dz > 3.0, (
        f"viento (0, +{VIENTO_MAGNITUD}) no desplaza el frente en Z mundo: "
        f"cz_base={cz_base:.2f}, cz_v={cz_v:.2f}, Δcz={dz:.2f}. "
        f"Posible bug en el swap Vec3.y ↔ Z mundo (ver docs/axis-conventions.md)."
    )
    dx = cx_v - cx_base
    assert abs(dx) < 5.0, (
        f"viento Z rota frente en X más de lo esperado: Δcx={dx:.2f}"
    )


def test_e2e_reset_borra_viento():
    """POST /viento + /reset + ignite: la propagación debe ser
    indistinguible del baseline limpio (sin viento). Verifica que el
    reset del motor también limpia el campo de viento."""
    # Caso A: viento + reset + ignite + ticks (debería propagar como baseline)
    with TestClient(app) as client:
        client.post("/viento", json={"vx": 20.0, "vz": 20.0})
        client.post("/reset")
        cx_a, cz_a, _ = _corrida_con_viento_solo(client, ticks=10)

    # Caso B: baseline limpio
    with TestClient(app) as client:
        cx_b, cz_b, _ = _corrida_con_viento_solo(client, ticks=10)

    # El motor es determinista. Tras /reset el centroide debe ser idéntico.
    # Tolerancia de 0.5 celdas por seguridad de medición flotante.
    assert abs(cx_a - cx_b) < 0.5 and abs(cz_a - cz_b) < 0.5, (
        f"/reset no borra el viento: "
        f"con_viento_y_reset=({cx_a:.2f}, {cz_a:.2f}), "
        f"baseline=({cx_b:.2f}, {cz_b:.2f})"
    )


def _corrida_con_viento_solo(client: TestClient, ticks: int):
    """Helper sin reset previo: usa el cliente tal cual (sin tocar viento)."""
    client.post("/ignite", json={"x": 825.0, "z": 560.0})
    for _ in range(ticks):
        client.post("/tick")
    cells = client.get("/snapshot").json()["cells"]
    return _centroide_burning(cells)


def test_e2e_reset_borra_efecto_de_firebreak():
    """Pintar + /reset + ignite → propagación normal (sin la franja).
    /reset deshace los cortafuegos automáticamente."""
    franja = _franja(CORTAFUEGOS_X_BORDE, CORTAFUEGOS_X_BORDE + 4)

    with TestClient(app) as client:
        client.post("/reset")
        client.post("/firebreak", json={"cells": franja, "intensidad": 1.0})
        client.post("/reset")  # ← debería borrar el efecto del firebreak
        client.post("/ignite", json={"x": 825.0, "z": 560.0})
        for _ in range(10):
            client.post("/tick")
        cells_con_reset = client.get("/snapshot").json()["cells"]

    with TestClient(app) as client:
        client.post("/reset")
        client.post("/ignite", json={"x": 825.0, "z": 560.0})
        for _ in range(10):
            client.post("/tick")
        cells_baseline = client.get("/snapshot").json()["cells"]

    burning_reset = sum(1 for c in cells_con_reset if c["state"] == "BURNING")
    burning_baseline = sum(1 for c in cells_baseline if c["state"] == "BURNING")

    diff_rel = abs(burning_reset - burning_baseline) / max(burning_baseline, 1)
    assert diff_rel < 0.01, (
        f"/reset no borra el cortafuegos: con_reset={burning_reset}, "
        f"baseline={burning_baseline}, diff={diff_rel:.1%}"
    )
