"""Factores de evaluación de un cortafuegos.

Tras simular el fuego (focos + N ticks) con un cortafuegos puesto, mide cómo se
comportó. Los factores crudos los combina `puntuar()` en una puntuación ponderada
**mayor = mejor**: premia área salvada, zona valiosa protegida, retraso en
alcanzar lo protegido y coste-eficiencia del camino.

**Zona protegida** = especies valiosas, leídas de especies_map.png. Por decisión
con el usuario se reutiliza el mismo conjunto que penaliza el A* (pino carrasco,
encina, quejigo). Es configurable (cargar_especies_penal acepta otros colores).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

import pathfinding

_protegidas: np.ndarray | None = None

# Coste-eficiencia: área salvada por unidad de coste del camino que otorga
# MEDIA puntuación al factor (normalización suave x/(x+M), acotada a [0,1) sin
# saturar). Tunable — calibrar con corridas reales. Un cortafuegos que salva
# EFICIENCIA_MEDIA celdas por unidad de coste puntúa 0.5 en ese factor.
EFICIENCIA_MEDIA = 20.0


def protegidas() -> np.ndarray:
    """Máscara (DEPTH, WIDTH) bool: True en celdas de zona protegida (especies
    valiosas). Cacheada: se carga una vez."""
    global _protegidas
    if _protegidas is None:
        _protegidas = pathfinding.cargar_especies_penal()
    return _protegidas


@dataclass
class PesosMetrica:
    """Pesos de la métrica compuesta. Suman 1; mayor peso = más influye.
    Ajustables → variarlos es el análisis de sensibilidad."""
    w_eficacia: float = 0.35
    w_proteccion: float = 0.25
    w_tiempo: float = 0.15
    w_coste_eficiencia: float = 0.25


def puntuar(factores: dict, area_baseline: int, coste_camino: float,
            n_celdas_camino: int, ticks: int, pesos: PesosMetrica) -> dict:
    """Combina los factores del incendio + el coste del camino en
    una puntuación **mayor = mejor** en [0,1]. Cada factor vale [0,1] (1 = ideal)
    para que los pesos sean comparables. Devuelve puntuación + desglose.

    Diseño (un buen cortafuegos debe puntuar ALTO):
    - eficacia:         área SALVADA / baseline = (baseline − quemada)/baseline.
                        Mide el beneficio directo (terreno que se libró de arder).
    - proteccion:       fracción de zona valiosa salvada = 1 − quemadas/total.
    - tiempo:           1 si el fuego no llega a zona protegida; si llega, cuánto
                        TARDA (tick_primera/ticks) — llegar más tarde es mejor.
    - coste_eficiencia: beneficio/coste = área salvada / coste_camino, normalizado
                        suave a [0,1) por EFICIENCIA_MEDIA. Premia salvar mucho con
                        poco camino; un camino caro se justifica si salva mucho.
    """
    salvada = max(0, area_baseline - factores["area_quemada"])
    f_eficacia = min(1.0, salvada / max(1, area_baseline))
    f_proteccion = 1.0 - factores["protegidas_quemadas"] / max(1, factores["protegidas_total"])
    if factores["contenido"]:
        f_tiempo = 1.0
    else:
        f_tiempo = factores["tick_primera_proteccion"] / max(1, ticks)
    eficiencia = salvada / max(1.0, coste_camino)
    f_coste_eficiencia = eficiencia / (eficiencia + EFICIENCIA_MEDIA)

    puntuacion = (pesos.w_eficacia * f_eficacia
                  + pesos.w_proteccion * f_proteccion
                  + pesos.w_tiempo * f_tiempo
                  + pesos.w_coste_eficiencia * f_coste_eficiencia)

    return {
        "puntuacion": puntuacion,   # mayor = mejor, [0,1]
        "desglose": {
            "eficacia":         {"valor": f_eficacia,         "peso": pesos.w_eficacia},
            "proteccion":       {"valor": f_proteccion,       "peso": pesos.w_proteccion},
            "tiempo":           {"valor": f_tiempo,           "peso": pesos.w_tiempo},
            "coste_eficiencia": {"valor": f_coste_eficiencia, "peso": pesos.w_coste_eficiencia},
        },
        "factores_crudos": {
            **factores,
            "area_baseline": area_baseline,
            "area_salvada": salvada,
            "coste_camino": coste_camino,
            "celdas_camino": n_celdas_camino,
        },
    }
