#!/usr/bin/env python3
"""Validación narrativa del milestone "Cortafuegos pintables desde Godot".

Demuestra la hipótesis física del milestone:

> Si el cortafuegos es estrecho, el calor pasa por encima en celdas AIR
> y la propagación salta. Si es ancho, contiene el incendio.

Geometría:
    Ignición central en (275, 275). Cuadrante (5, 5).
    Franja vertical perpendicular al eje X, entre el foco y el área
    de medición a la derecha. La franja barre todas las z en una banda
    de altura suficiente para cubrir la silueta del incendio en N ticks.

    Estrecha: 3 celdas de ancho.
    Ancha:    15 celdas de ancho.
    Misma posición de borde izquierdo, sólo cambia el grosor.

Métricas:
    - Celdas BURNING al otro lado de la franja (x > x_franja_max).
    - Total de BURNING al final (proxy del tamaño del incendio).

Salida:
    JSON con los dos escenarios y un flag `hipotesis_se_cumple`.
    También imprime un resumen amigable en stdout.

Uso:
    No requiere uvicorn corriendo — usa TestClient(app) directamente.

        python3 api/firebreak_validacion.py
        python3 api/firebreak_validacion.py --ticks 60 --json out.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

# Permitir ejecución directa como script desde la raíz del repo o desde api/
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient  # noqa: E402

from main import app  # noqa: E402


IGNICION = (275.0, 275.0)
# Franja vertical (perpendicular al eje X). Altura suficiente para que en
# los ticks objetivo el fuego no pueda rodearla por los extremos en Z.
FRANJA_Z_MIN, FRANJA_Z_MAX = 260, 290
# Corredor central de medición. La métrica primaria mide BURNING en
# x > x_franja_max ∧ MEDICION_Z_MIN ≤ z ≤ MEDICION_Z_MAX. Restringir la
# medición al corredor centrado en la ignición evita contar celdas que
# rodearon la franja por arriba/abajo en Z (artefacto geométrico, no
# convección a través de la franja).
MEDICION_Z_MIN, MEDICION_Z_MAX = 272, 278


def franja_celdas(x_min: int, x_max: int) -> list[tuple[int, int]]:
    """Lista de celdas (x, z) en el rectángulo [x_min, x_max] × [Z_MIN, Z_MAX]."""
    return [
        (x, z)
        for x in range(x_min, x_max + 1)
        for z in range(FRANJA_Z_MIN, FRANJA_Z_MAX + 1)
    ]


def correr_escenario(client: TestClient,
                     franja: list[tuple[int, int]],
                     n_ticks: int) -> dict:
    """Reset + ignite + paint + N ticks. Devuelve snapshot final + tiempos."""
    t0 = time.perf_counter()
    client.post("/reset")
    if franja:
        client.post("/firebreak", json={
            "cells": franja,
            "intensidad": 1.0,
        })
    client.post("/ignite", json={"x": IGNICION[0], "z": IGNICION[1]})
    for _ in range(n_ticks):
        client.post("/tick")
    snap = client.get("/snapshot").json()
    elapsed = time.perf_counter() - t0
    return {"snap": snap, "elapsed_s": elapsed}


def medir(snap: dict, x_franja_max: int) -> dict:
    """Cuenta BURNING totales y en el corredor central tras la franja.

    burning_corredor: la métrica narrativa. Cuenta BURNING en
    x > x_franja_max y z dentro del corredor central. Aislar el corredor
    es esencial: sin esto, el fuego que rodea la franja en Z aparece
    como falso positivo de "el cortafuegos no contiene".
    """
    burning = [c for c in snap["cells"] if c["state"] == "BURNING"]
    corredor = [
        c for c in burning
        if c["x"] > x_franja_max
        and MEDICION_Z_MIN <= c["z"] <= MEDICION_Z_MAX
    ]
    al_otro_lado_total = [c for c in burning if c["x"] > x_franja_max]
    return {
        "burning_total": len(burning),
        "burning_corredor": len(corredor),
        "burning_al_otro_lado_total": len(al_otro_lado_total),
        "smoke_total": sum(1 for c in snap["cells"] if c["state"] == "SMOKE"),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--ticks", type=int, default=30,
                    help="Ticks por escenario (default: 30)")
    ap.add_argument("--x-borde", type=int, default=290,
                    help="x del borde izquierdo de la franja (default: 290)")
    ap.add_argument("--ancho-estrecho", type=int, default=3,
                    help="Grosor de la franja estrecha en celdas (default: 3)")
    ap.add_argument("--ancho-ancho", type=int, default=30,
                    help="Grosor de la franja ancha en celdas (default: 30)")
    ap.add_argument("--json", type=str, default=None,
                    help="Volcar el resultado completo a este fichero JSON")
    args = ap.parse_args()

    x_estrecha_max = args.x_borde + args.ancho_estrecho - 1
    x_ancha_max    = args.x_borde + args.ancho_ancho    - 1
    estrecha = franja_celdas(args.x_borde, x_estrecha_max)
    ancha    = franja_celdas(args.x_borde, x_ancha_max)

    print(f"[INIT] ignición en {IGNICION}, {args.ticks} ticks/escenario")
    print(f"       franja estrecha: x ∈ [{args.x_borde}, {x_estrecha_max}] "
          f"({args.ancho_estrecho} celdas × {FRANJA_Z_MAX - FRANJA_Z_MIN + 1} alto = {len(estrecha)} celdas)")
    print(f"       franja ancha:    x ∈ [{args.x_borde}, {x_ancha_max}] "
          f"({args.ancho_ancho} celdas × {FRANJA_Z_MAX - FRANJA_Z_MIN + 1} alto = {len(ancha)} celdas)")
    print()

    with TestClient(app) as client:
        # 1. Baseline sin franja (referencia)
        print("[1/3] baseline sin franja...")
        res_base = correr_escenario(client, [], args.ticks)
        m_base = medir(res_base["snap"], x_franja_max=args.x_borde - 1)

        # 2. Franja estrecha
        print("[2/3] franja estrecha...")
        res_e = correr_escenario(client, estrecha, args.ticks)
        m_e = medir(res_e["snap"], x_franja_max=x_estrecha_max)

        # 3. Franja ancha
        print("[3/3] franja ancha...")
        res_a = correr_escenario(client, ancha, args.ticks)
        m_a = medir(res_a["snap"], x_franja_max=x_ancha_max)

    print()
    print("─" * 78)
    print(f"{'escenario':<22} {'BURNING tot':>12} {'corredor':>10} "
          f"{'otro lado tot':>14} {'tiempo':>10}")
    print("─" * 78)
    print(f"{'sin franja':<22} {m_base['burning_total']:>12} "
          f"{m_base['burning_corredor']:>10} "
          f"{m_base['burning_al_otro_lado_total']:>14} "
          f"{res_base['elapsed_s']:>9.2f}s")
    print(f"{'estrecha (' + str(args.ancho_estrecho) + ' celdas)':<22} "
          f"{m_e['burning_total']:>12} {m_e['burning_corredor']:>10} "
          f"{m_e['burning_al_otro_lado_total']:>14} "
          f"{res_e['elapsed_s']:>9.2f}s")
    print(f"{'ancha (' + str(args.ancho_ancho) + ' celdas)':<22} "
          f"{m_a['burning_total']:>12} {m_a['burning_corredor']:>10} "
          f"{m_a['burning_al_otro_lado_total']:>14} "
          f"{res_a['elapsed_s']:>9.2f}s")
    print("─" * 78)
    print(f"corredor = BURNING con x > x_franja_max y z ∈ "
          f"[{MEDICION_Z_MIN}, {MEDICION_Z_MAX}] (paso DIRECTO por la franja)")

    # Hipótesis narrativa: la franja ancha contiene el fuego en el
    # corredor central; la estrecha deja pasar.
    hipotesis_estricta = m_a["burning_corredor"] == 0 and m_e["burning_corredor"] > 0
    # Versión relativa: la estrecha tiene ≥ 5× más BURNING en el corredor
    # que la ancha (admite goteo residual en la ancha).
    hipotesis_relativa = (
        m_e["burning_corredor"] > 0
        and m_e["burning_corredor"] >= 5 * max(m_a["burning_corredor"], 1)
    )
    print()
    print(f"Hipótesis estricta (ancha=0, estrecha>0): {'CUMPLE' if hipotesis_estricta else 'NO cumple'}")
    print(f"Hipótesis relativa (estrecha ≥ 5× ancha): {'CUMPLE' if hipotesis_relativa else 'NO cumple'}")

    out = {
        "ticks": args.ticks,
        "ignicion": list(IGNICION),
        "franja": {
            "x_borde": args.x_borde,
            "z_min": FRANJA_Z_MIN,
            "z_max": FRANJA_Z_MAX,
        },
        "corredor_medicion": {
            "z_min": MEDICION_Z_MIN,
            "z_max": MEDICION_Z_MAX,
        },
        "escenarios": {
            "sin_franja": {**m_base, "elapsed_s": res_base["elapsed_s"]},
            "estrecha": {
                **m_e,
                "elapsed_s": res_e["elapsed_s"],
                "ancho_celdas": args.ancho_estrecho,
                "celdas_pintadas": len(estrecha),
                "x_max_franja": x_estrecha_max,
            },
            "ancha": {
                **m_a,
                "elapsed_s": res_a["elapsed_s"],
                "ancho_celdas": args.ancho_ancho,
                "celdas_pintadas": len(ancha),
                "x_max_franja": x_ancha_max,
            },
        },
        "hipotesis_estricta": hipotesis_estricta,
        "hipotesis_relativa": hipotesis_relativa,
    }

    if args.json:
        Path(args.json).write_text(json.dumps(out, indent=2))
        print(f"\nVolcado a {args.json}")

    return 0 if (hipotesis_estricta or hipotesis_relativa) else 1


if __name__ == "__main__":
    sys.exit(main())
