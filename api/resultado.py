"""Sesión de evaluación en vivo.

En el flujo de 3 fases (pintar → quemar → evaluar) la puntuación debe reflejar el
incendio REAL que el usuario vio, no una re-simulación. Por eso la API acumula los
factores a medida que ocurren:

- focos: puntos de ignición (de /ignite), para correr la baseline al final.
- cortafuegos: celdas pintadas (de /firebreak), para el coste del camino.
- por tick (/tick): celdas quemadas, celdas de zona protegida quemadas, y el
  primer tick en que el fuego entra en zona protegida.

Todo se reinicia en /reset. El tick solo cuenta desde que empieza a arder (los
ticks ociosos de la fase de pintado no inflan la duración del incendio).
"""
from __future__ import annotations

import evaluacion

_focos: list[tuple[float, float]] = []      # metros (para re-ignitar la baseline)
_firebreak: set[tuple[int, int]] = set()
_quemadas: set[tuple[int, int]] = set()
_protegidas_quemadas: set[tuple[int, int]] = set()
_tick_proteccion: int | None = None
_ticks: int = 0
_ardiendo: bool = False


def reset_sesion() -> None:
    global _focos, _firebreak, _quemadas, _protegidas_quemadas
    global _tick_proteccion, _ticks, _ardiendo
    _focos = []
    _firebreak = set()
    _quemadas = set()
    _protegidas_quemadas = set()
    _tick_proteccion = None
    _ticks = 0
    _ardiendo = False


def registrar_foco(wx: float, wz: float) -> None:
    _focos.append((wx, wz))


def registrar_firebreak(cells) -> None:
    for x, z in cells:
        _firebreak.add((int(x), int(z)))


def acumular_tick(cambios) -> None:
    """Acumula los factores de un tick a partir de los diffs del motor. Solo
    cuenta una vez ha empezado a arder (ignora los ticks ociosos previos)."""
    global _ticks, _tick_proteccion, _ardiendo
    hay_burning = any(c["state"] == "BURNING" for c in cambios)
    if not _ardiendo and not hay_burning:
        return
    _ardiendo = True
    _ticks += 1
    mask = evaluacion.protegidas()
    for c in cambios:
        if c["state"] != "BURNING":
            continue
        x, z = c["x"], c["z"]
        _quemadas.add((x, z))
        if mask[z, x]:
            _protegidas_quemadas.add((x, z))
            if _tick_proteccion is None:
                _tick_proteccion = _ticks


def factores() -> dict:
    return {
        "ticks": _ticks,
        "area_quemada": len(_quemadas),
        "protegidas_total": int(evaluacion.protegidas().sum()),
        "protegidas_quemadas": len(_protegidas_quemadas),
        "contenido": _tick_proteccion is None,
        "tick_primera_proteccion": _tick_proteccion,
    }


def focos() -> list[tuple[float, float]]:
    return list(_focos)


def firebreak_cells() -> list[tuple[int, int]]:
    return list(_firebreak)
