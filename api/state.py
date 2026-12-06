"""Estado de la simulación en memoria.

Acumula los CHANGED del motor pero solo retiene celdas BURNING/SMOKE — el
resto (AIR, FUEL) son invisibles para el cliente. update_from_changed
devuelve los diffs efectivos (transiciones que cambian el estado renderable);
los CHANGED que solo cambian temperatura sin cambiar estado se descartan.
"""
from __future__ import annotations

_RENDERABLES = ("BURNING", "SMOKE")

_celdas: dict[tuple[int, int, int], dict] = {}


def update_from_changed(cambios: list[dict]) -> list[dict]:
    """Aplica los CHANGED al estado y devuelve los diffs renderables.

    Un CHANGED se considera renderable (y se reenvía al cliente) iff cambia
    el estado visible de la celda — apariciones, desapariciones y transiciones
    BURNING↔SMOKE. Cambios de temperatura dentro del mismo estado se filtran.
    """
    diffs: list[dict] = []
    for c in cambios:
        clave = (c["x"], c["y"], c["z"])
        prev = _celdas.get(clave)
        prev_state = prev["state"] if prev else None
        new_state = c["state"] if c["state"] in _RENDERABLES else None
        if prev_state == new_state:
            continue
        if new_state is None:
            _celdas.pop(clave, None)
        else:
            _celdas[clave] = c
        diffs.append(c)
    return diffs


def active_cells() -> list[dict]:
    """Celdas BURNING o SMOKE (las que el cliente debe renderizar)."""
    return list(_celdas.values())


def clear() -> None:
    _celdas.clear()


def total_celdas() -> int:
    return len(_celdas)
