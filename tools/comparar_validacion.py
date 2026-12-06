#!/usr/bin/env python3
"""Compara dos volcados de --validacion-json de headless_bench.py.

Producto: tabla en Markdown con conteos por estado y bbox de BURNING en
cada tick muestreado, con deltas y un veredicto contra los umbrales del
 (counts ±2 %, bbox ±3 celdas en cualquier eje).

Uso:
    python3 tools/comparar_validacion.py --pre baseline.json --post run.json
"""
import argparse
import json
from typing import Dict, List, Optional


ESTADOS = ("FUEL", "BURNING", "SMOKE", "AIR")
TOL_COUNTS_PCT = 2.0
TOL_BBOX_CELDAS = 3


def cargar(path: str) -> List[dict]:
    with open(path) as f:
        return json.load(f)


def por_tick(entries: List[dict]) -> Dict[int, dict]:
    return {e["tick"]: e for e in entries}


def fmt_int(n: Optional[int]) -> str:
    return "—" if n is None else f"{n}"


def diff_pct(a: int, b: int) -> Optional[float]:
    """Devuelve (b-a)/a * 100 — None si la base es 0."""
    if a == 0:
        return None
    return (b - a) / a * 100.0


def diff_bbox(pre: Optional[dict], post: Optional[dict]) -> Optional[Dict[str, int]]:
    """Mayor desplazamiento (en celdas) sobre cada eje del bbox BURNING."""
    if pre is None or post is None:
        return None
    out = {}
    for eje in ("x", "y", "z"):
        pa = pre[eje]
        pb = post[eje]
        out[f"{eje}_min"] = pb[0] - pa[0]
        out[f"{eje}_max"] = pb[1] - pa[1]
    return out


def principal():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pre",  required=True, help="JSON baseline (pre cambios)")
    ap.add_argument("--post", required=True, help="JSON tras los cambios")
    ap.add_argument("--md", default=None, help="ruta para volcar la tabla Markdown")
    args = ap.parse_args()

    pre  = por_tick(cargar(args.pre))
    post = por_tick(cargar(args.post))
    ticks = sorted(set(pre.keys()) & set(post.keys()))

    lineas = []
    lineas.append("# Validación post-paralelismo vs baseline")
    lineas.append("")
    lineas.append(f"- baseline: `{args.pre}`")
    lineas.append(f"- post:     `{args.post}`")
    lineas.append(f"- umbrales: counts ±{TOL_COUNTS_PCT}%, bbox ±{TOL_BBOX_CELDAS} celdas/eje")
    lineas.append("")

    fallos = []

    for t in ticks:
        a, b = pre[t], post[t]
        ca, cb = a["counts"], b["counts"]
        lineas.append(f"## Tick {t}")
        lineas.append("")
        lineas.append("| Estado | pre | post | Δ | Δ % | tolerancia |")
        lineas.append("|---|---:|---:|---:|---:|---|")
        for estado in ESTADOS:
            va = ca.get(estado, 0)
            vb = cb.get(estado, 0)
            d = vb - va
            dp = diff_pct(va, vb)
            dp_str = "—" if dp is None else f"{dp:+.2f}%"
            ok = (dp is None) or (abs(dp) <= TOL_COUNTS_PCT)
            tol = "✓" if ok else "✗"
            if not ok:
                fallos.append(f"tick {t} estado {estado}: {dp:+.2f}% (>{TOL_COUNTS_PCT}%)")
            lineas.append(f"| {estado} | {fmt_int(va)} | {fmt_int(vb)} | {d:+d} | {dp_str} | {tol} |")
        lineas.append("")

        bb = diff_bbox(a.get("bbox_burning"), b.get("bbox_burning"))
        if bb is None:
            lineas.append(f"- bbox BURNING: pre={a.get('bbox_burning')} post={b.get('bbox_burning')} — uno es None, sin comparación")
        else:
            max_desp = max(abs(v) for v in bb.values())
            ok_bbox = max_desp <= TOL_BBOX_CELDAS
            tol_bbox = "✓" if ok_bbox else "✗"
            if not ok_bbox:
                fallos.append(f"tick {t} bbox BURNING desplazamiento máximo {max_desp} celdas (>{TOL_BBOX_CELDAS})")
            lineas.append("")
            lineas.append("| Eje | pre [min, max] | post [min, max] | Δmin | Δmax |")
            lineas.append("|---|---|---|---:|---:|")
            for eje in ("x", "y", "z"):
                pa = a["bbox_burning"][eje]
                pb = b["bbox_burning"][eje]
                lineas.append(f"| {eje} | [{pa[0]}, {pa[1]}] | [{pb[0]}, {pb[1]}] | "
                              f"{bb[f'{eje}_min']:+d} | {bb[f'{eje}_max']:+d} |")
            lineas.append("")
            lineas.append(f"- desplazamiento máximo BURNING en cualquier eje: **{max_desp} celdas** {tol_bbox}")
        lineas.append("")

    lineas.append("## Veredicto")
    lineas.append("")
    if not fallos:
        lineas.append(f"✓ Todas las métricas dentro de los umbrales")
        lineas.append(f"  (counts ±{TOL_COUNTS_PCT}%, bbox ±{TOL_BBOX_CELDAS} celdas).")
    else:
        lineas.append(f"✗ {len(fallos)} desviaciones fuera de los umbrales del issue:")
        for f in fallos:
            lineas.append(f"- {f}")

    salida = "\n".join(lineas)
    if args.md:
        with open(args.md, "w") as f:
            f.write(salida)
        print(f"[OK] Tabla escrita en {args.md}")
    else:
        print(salida)


if __name__ == "__main__":
    principal()
