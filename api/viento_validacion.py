#!/usr/bin/env python3
"""Validación narrativa del milestone "Viento".

Demuestra que el campo de viento global desplaza el frente
del incendio en la dirección esperada. Tres escenarios con la misma
ignición y mismo número de ticks:

    1. Sin viento (baseline): centroide del bbox BURNING ≈ (275, 275).
    2. Viento (10, 0):  centroide en cell.x > 275 (X mundo +).
    3. Viento (0, 10):  centroide en cell.z > 275 (Z mundo +). CRÍTICO
       para verificar la convención motor `.y ↔ Z mundo` end-to-end.

Si el escenario (3) NO muestra desplazamiento en cell.z, hay un bug en
el swap de set_viento — el motor estaría empujando humo verticalmente
en lugar de horizontalmente en Z mundo.

Salida:
    JSON con los centroides y los bbox. Hipótesis evaluada en dos formas
    (estricta direccional y relativa al baseline).

Uso:
    No requiere uvicorn corriendo — usa TestClient(app) directamente.

        python3 api/viento_validacion.py
        python3 api/viento_validacion.py --ticks 40 --json out.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

# Permitir ejecución directa desde la raíz del repo o desde api/
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient  # noqa: E402

from main import app  # noqa: E402


IGNICION = (275.0, 275.0)


def correr_escenario(client: TestClient,
                     viento: tuple[float, float] | None,
                     n_ticks: int) -> dict:
    """Reset + (set_viento) + ignite + N ticks. Devuelve snapshot + tiempos."""
    t0 = time.perf_counter()
    client.post("/reset")
    if viento is not None:
        vx, vz = viento
        client.post("/viento", json={"vx": vx, "vz": vz})
    client.post("/ignite", json={"x": IGNICION[0], "z": IGNICION[1]})
    for _ in range(n_ticks):
        client.post("/tick")
    snap = client.get("/snapshot").json()
    elapsed = time.perf_counter() - t0
    return {"snap": snap, "elapsed_s": elapsed}


def centroide_burning(snap: dict) -> dict:
    """Centroide (x, z) de las celdas BURNING y dimensiones del bbox."""
    burning = [c for c in snap["cells"] if c["state"] == "BURNING"]
    if not burning:
        return {"n": 0, "cx": None, "cz": None,
                "x_min": None, "x_max": None,
                "z_min": None, "z_max": None}
    xs = [c["x"] for c in burning]
    zs = [c["z"] for c in burning]
    return {
        "n": len(burning),
        "cx": sum(xs) / len(xs),
        "cz": sum(zs) / len(zs),
        "x_min": min(xs), "x_max": max(xs),
        "z_min": min(zs), "z_max": max(zs),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--ticks", type=int, default=25,
                    help="Ticks por escenario (default: 25)")
    ap.add_argument("--magnitud", type=float, default=10.0,
                    help="Magnitud del viento en cada eje (default: 10.0 m/s)")
    ap.add_argument("--umbral", type=float, default=1.5,
                    help="Desplazamiento mínimo del centroide para CUMPLE (default: 1.5 celdas)")
    ap.add_argument("--json", type=str, default=None,
                    help="Volcar el resultado completo a este fichero JSON")
    args = ap.parse_args()

    M = args.magnitud
    print(f"[INIT] ignición en {IGNICION}, {args.ticks} ticks/escenario, "
          f"magnitud={M} m/s")
    print()

    with TestClient(app) as client:
        print("[1/3] baseline sin viento...")
        res_base = correr_escenario(client, None, args.ticks)
        m_base = centroide_burning(res_base["snap"])

        print(f"[2/3] viento (+{M}, 0) — X mundo...")
        res_x = correr_escenario(client, (M, 0.0), args.ticks)
        m_x = centroide_burning(res_x["snap"])

        print(f"[3/3] viento (0, +{M}) — Z mundo (test crítico convención)...")
        res_z = correr_escenario(client, (0.0, M), args.ticks)
        m_z = centroide_burning(res_z["snap"])

    print()
    print("─" * 84)
    print(f"{'escenario':<22} {'BURNING':>8} {'centroide_x':>14} {'centroide_z':>14} {'tiempo':>10}")
    print("─" * 84)
    for nombre, m, res in (
        ("sin viento (baseline)", m_base, res_base),
        (f"viento (+{M:g}, 0) X", m_x, res_x),
        (f"viento (0, +{M:g}) Z", m_z, res_z),
    ):
        cx = f"{m['cx']:.2f}" if m['cx'] is not None else "—"
        cz = f"{m['cz']:.2f}" if m['cz'] is not None else "—"
        print(f"{nombre:<22} {m['n']:>8} {cx:>14} {cz:>14} {res['elapsed_s']:>9.2f}s")
    print("─" * 84)

    # Desplazamientos respecto al baseline. Esperado:
    # - viento_X: Δcx > umbral, Δcz ≈ 0.
    # - viento_Z: Δcz > umbral, Δcx ≈ 0.
    if m_base["cx"] is None or m_x["cx"] is None or m_z["cx"] is None:
        print("\nALGÚN ESCENARIO NO TIENE BURNING; aborto el chequeo de hipótesis.")
        return 2

    dx_x = m_x["cx"] - m_base["cx"]
    dz_x = m_x["cz"] - m_base["cz"]
    dx_z = m_z["cx"] - m_base["cx"]
    dz_z = m_z["cz"] - m_base["cz"]

    print()
    print(f"Δcentroide con viento X (+{M:g}, 0):   Δcx={dx_x:+.2f}  Δcz={dz_x:+.2f}")
    print(f"Δcentroide con viento Z (0, +{M:g}):   Δcx={dx_z:+.2f}  Δcz={dz_z:+.2f}")
    print()

    # Hipótesis: el viento desplaza el centroide en la dirección del viento.
    hip_x = dx_x > args.umbral
    # Test CRÍTICO de la convención: viento en Z mundo debe desplazar el
    # centroide en cell.z (NO en cell.y, que es vertical, ni quedarse a 0).
    hip_z = dz_z > args.umbral

    print(f"Viento X desplaza centroide en cell.x (Δcx > {args.umbral}): "
          f"{'CUMPLE' if hip_x else 'NO cumple'}")
    print(f"Viento Z desplaza centroide en cell.z (Δcz > {args.umbral}): "
          f"{'CUMPLE' if hip_z else 'NO cumple'} ← test crítico convención motor")

    out = {
        "ticks": args.ticks,
        "magnitud": M,
        "umbral_celdas": args.umbral,
        "ignicion": list(IGNICION),
        "escenarios": {
            "sin_viento": {**m_base, "elapsed_s": res_base["elapsed_s"]},
            "viento_X": {
                **m_x, "elapsed_s": res_x["elapsed_s"],
                "viento": [M, 0.0],
                "delta_cx": dx_x, "delta_cz": dz_x,
            },
            "viento_Z": {
                **m_z, "elapsed_s": res_z["elapsed_s"],
                "viento": [0.0, M],
                "delta_cx": dx_z, "delta_cz": dz_z,
            },
        },
        "hipotesis_viento_X": hip_x,
        "hipotesis_viento_Z_convencion": hip_z,
    }

    if args.json:
        Path(args.json).write_text(json.dumps(out, indent=2))
        print(f"\nVolcado a {args.json}")

    return 0 if (hip_x and hip_z) else 1


if __name__ == "__main__":
    sys.exit(main())
