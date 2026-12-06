"""Tests de api/motor.py — wrapper del proceso C++."""
import motor


def test_ignite_y_tick_devuelven_cambios():
    motor.ignite(275.0, 275.0)  # cuadrante (5, 5)
    cambios = motor.tick()
    assert len(cambios) > 0
    formatos_validos = all(
        {"x", "y", "z", "state", "temperature"}.issubset(c.keys())
        for c in cambios
    )
    assert formatos_validos


def test_tick_emite_celda_burning():
    motor.ignite(275.0, 275.0)
    cambios = motor.tick()
    estados = {c["state"] for c in cambios}
    assert "BURNING" in estados


def test_tick_coordenadas_en_rango():
    motor.ignite(275.0, 275.0)
    cambios = motor.tick()
    for c in cambios:
        assert 0 <= c["x"] < 1598
        assert 0 <= c["y"] < 20
        assert 0 <= c["z"] < 1393


def test_reset_limpia_estado_motor():
    motor.ignite(275.0, 275.0)
    motor.tick()
    motor.reset()
    cambios = motor.tick()
    # Tras RESET no debe haber cuadrantes activos, así que el siguiente TICK
    # no genera CHANGED.
    assert cambios == []


def test_shutdown_idempotente():
    motor.shutdown()
    motor.shutdown()  # no debe lanzar


# ─── modo de física ────────────────────────────────────────────────────

def test_get_physics_mode_default_sin_arrancar():
    # Sin arrancar el motor, get_physics_mode no fuerza arranque y devuelve el
    # default del binario.
    assert motor.get_physics_mode() == "surface"


def test_set_physics_mode_volumetric_persiste():
    assert motor.set_physics_mode("volumetric") == "volumetric"
    # El modo persiste en el proceso vivo hasta el próximo cambio.
    assert motor.get_physics_mode() == "volumetric"


def test_set_physics_mode_surface():
    motor.set_physics_mode("volumetric")
    assert motor.set_physics_mode("surface") == "surface"
    assert motor.get_physics_mode() == "surface"


# ─── parse_stats: función pura, no requiere motor arrancado ───────────────────

def test_parse_stats_linea_completa():
    linea = ("STATS ticks=3 buoyancy=10 presion=20 adveccion=30 "
             "reaccion=40 sostener=50 halos=60 desact=70 act=80")
    d = motor.parse_stats(linea)
    assert d == {
        "ticks": 3, "buoyancy": 10, "presion": 20, "adveccion": 30,
        "reaccion": 40, "sostener": 50, "halos": 60, "desact": 70, "act": 80,
    }


def test_parse_stats_ignora_campos_desconocidos():
    d = motor.parse_stats("STATS ticks=1 ruido=999 presion=5")
    assert d == {"ticks": 1, "presion": 5}


def test_parse_stats_falla_si_no_es_stats():
    import pytest
    with pytest.raises(ValueError):
        motor.parse_stats("TICK_DONE 42")


# ─── stats(): integración con el subproceso ───────────────────────────────────

def test_stats_sin_motor_arrancado_devuelve_ceros():
    # No se ha llamado a ignite/tick: el subproceso aún no existe.
    d = motor.stats()
    assert d["ticks"] == 0
    assert d["presion"] == 0


def test_stats_acumula_tras_ticks():
    motor.ignite(275.0, 275.0)
    motor.tick()
    motor.tick()
    motor.tick()
    d = motor.stats()
    assert d["ticks"] == 3
    # Cada fase del bucle sobre cuadrantes activos debe haber sumado tiempo.
    for campo in ("buoyancy", "presion", "adveccion", "reaccion"):
        assert d[campo] > 0, f"{campo} debería ser > 0 tras 3 ticks con un cuadrante activo"


def test_stats_se_resetea_con_reset():
    motor.ignite(275.0, 275.0)
    motor.tick()
    motor.reset()
    d = motor.stats()
    assert d["ticks"] == 0
    assert d["presion"] == 0


# ─── firebreak: wrappers del protocolo FIREBREAK_BATCH/UNDO ─────────────

def test_pintar_firebreak_devuelve_n_procesadas():
    n = motor.pintar_firebreak([(100, 100), (101, 100)], intensidad=1.0)
    assert n == 2


def test_pintar_firebreak_lote_vacio():
    n = motor.pintar_firebreak([], intensidad=1.0)
    assert n == 0


def test_pintar_firebreak_intensidad_default():
    # Sin intensidad explícita, el wrapper usa 1.0.
    n = motor.pintar_firebreak([(100, 100)])
    assert n == 1


def test_deshacer_firebreak_devuelve_n_procesadas():
    motor.pintar_firebreak([(100, 100), (101, 100)], intensidad=1.0)
    n = motor.deshacer_firebreak([(100, 100), (101, 100)])
    assert n == 2


def test_deshacer_firebreak_celda_nunca_pintada_no_crashea():
    # El motor lo trata como no-op silencioso; el wrapper devuelve N.
    n = motor.deshacer_firebreak([(500, 500)])
    assert n == 1


def test_firebreak_pintada_no_arde_tras_tick():
    # Validación funcional: pintar la celda de ignición a intensidad=1
    # antes del IGNITE significa que cuando IGNITE marque la celda como
    # BURNING y avance un tick, su VECINA pintada (también a 0 fuel) no
    # debería pasar a BURNING aunque le llegue calor — porque sin fuel
    # no hay reacción. Probamos eso con una celda contigua a la ignición.
    #
    # NOTA: la propia celda de ignición sí ardería porque IGNITE pone
    # state=BURNING directamente sin mirar fuel; usamos una vecina.
    motor.pintar_firebreak([(276, 275)], intensidad=1.0)
    motor.ignite(275.0, 275.0)
    cambios = motor.tick()
    burning_en_pintada = [
        c for c in cambios
        if c["x"] == 276 and c["z"] == 275 and c["state"] == "BURNING"
    ]
    assert burning_en_pintada == [], (
        f"celda pintada ardiendo: {burning_en_pintada}"
    )


# ─── viento: wrapper del protocolo WIND ─────────────────────────────────

def test_set_viento_no_crashea():
    # WIND es fire-and-forget: el motor no responde. El wrapper sólo
    # escribe la línea por stdin; basta con verificar que no crashea
    # y que el motor sigue respondiendo a comandos posteriores.
    motor.set_viento(10.0, 5.0)
    motor.ignite(275.0, 275.0)
    cambios = motor.tick()
    assert len(cambios) > 0, "el motor sigue funcionando tras WIND"


def test_set_viento_valores_extremos_no_crashean():
    # Magnitudes grandes y negativas: el motor las acepta. La API no
    # impone rango (decisión: el usuario decide la magnitud).
    motor.set_viento(100.0, -50.0)
    motor.set_viento(-25.5, 0.0)
    motor.set_viento(0.0, 0.0)  # viento nulo: válido (equivale a no haber configurado)


def test_set_viento_acumula_tiempo_en_profile():
    # Tras set_viento + ticks, profile_.viento del motor debe acumular.
    # Lo verificamos a través de motor.stats() (que lee STATS del motor).
    motor.set_viento(10.0, 0.0)
    motor.ignite(275.0, 275.0)
    motor.tick()
    motor.tick()
    d = motor.stats()
    assert "viento" in d, "STATS debería incluir el campo viento"
    assert d["viento"] > 0, f"viento debería acumular tiempo > 0 tras 2 ticks (got {d['viento']})"
