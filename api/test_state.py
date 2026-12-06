"""Tests del acumulador de estado en memoria."""
import state


def _celda(x, y, z, st, temp=100.0):
    return {"x": x, "y": y, "z": z, "state": st, "temperature": temp}


def test_estado_arranca_vacio():
    assert state.active_cells() == []
    assert state.total_celdas() == 0


def test_update_solo_almacena_renderables():
    diffs = state.update_from_changed([
        _celda(10, 5, 20, "FUEL", 25.0),
        _celda(11, 5, 20, "BURNING", 800.0),
    ])
    # FUEL no se almacena (no es renderable); BURNING sí
    assert state.total_celdas() == 1
    assert len(state.active_cells()) == 1
    # Solo el BURNING se reenvía como diff (FUEL es invisible y no había prev)
    assert len(diffs) == 1
    assert diffs[0]["state"] == "BURNING"


def test_update_a_air_elimina_y_se_reenvia():
    state.update_from_changed([_celda(10, 5, 20, "BURNING", 800.0)])
    assert state.total_celdas() == 1
    diffs = state.update_from_changed([_celda(10, 5, 20, "AIR", 0.0)])
    assert state.total_celdas() == 0
    assert len(diffs) == 1
    assert diffs[0]["state"] == "AIR"


def test_solo_cambio_de_temperatura_no_se_reenvia():
    state.update_from_changed([_celda(10, 5, 20, "BURNING", 500.0)])
    diffs = state.update_from_changed([_celda(10, 5, 20, "BURNING", 510.0)])
    assert diffs == []
    # El estado interno conserva la celda (la temp se actualiza solo en transiciones)
    assert state.total_celdas() == 1


def test_transicion_burning_a_smoke_se_reenvia():
    state.update_from_changed([_celda(10, 5, 20, "BURNING", 800.0)])
    diffs = state.update_from_changed([_celda(10, 5, 20, "SMOKE", 200.0)])
    assert len(diffs) == 1
    assert diffs[0]["state"] == "SMOKE"
    assert state.active_cells()[0]["state"] == "SMOKE"


def test_fuel_a_burning_se_reenvia():
    state.update_from_changed([_celda(10, 5, 20, "FUEL", 25.0)])
    diffs = state.update_from_changed([_celda(10, 5, 20, "BURNING", 800.0)])
    assert len(diffs) == 1
    assert diffs[0]["state"] == "BURNING"


def test_fuel_a_fuel_no_se_reenvia():
    state.update_from_changed([_celda(10, 5, 20, "FUEL", 25.0)])
    diffs = state.update_from_changed([_celda(10, 5, 20, "FUEL", 30.0)])
    assert diffs == []
    assert state.total_celdas() == 0


def test_air_a_fuel_no_se_reenvia():
    diffs = state.update_from_changed([_celda(10, 5, 20, "FUEL", 25.0)])
    assert diffs == []
    assert state.total_celdas() == 0


def test_lote_mixto_filtra_solo_renderables():
    state.update_from_changed([_celda(1, 1, 1, "BURNING", 500.0)])
    diffs = state.update_from_changed([
        _celda(1, 1, 1, "BURNING", 505.0),   # solo temp → filtrado
        _celda(2, 2, 2, "BURNING", 800.0),   # nueva → reenviada
        _celda(3, 3, 3, "FUEL", 25.0),        # invisible → filtrado
        _celda(1, 1, 1, "SMOKE", 200.0),     # transición renderable → reenviada
    ])
    estados = [d["state"] for d in diffs]
    assert estados == ["BURNING", "SMOKE"]


def test_active_cells_solo_burning_y_smoke():
    state.update_from_changed([
        _celda(1, 1, 1, "FUEL", 25.0),
        _celda(2, 2, 2, "SMOKE", 200.0),
        _celda(3, 3, 3, "BURNING", 800.0),
    ])
    activas = state.active_cells()
    estados = sorted(c["state"] for c in activas)
    assert estados == ["BURNING", "SMOKE"]


def test_clear():
    state.update_from_changed([_celda(1, 1, 1, "BURNING", 800.0)])
    state.clear()
    assert state.total_celdas() == 0
