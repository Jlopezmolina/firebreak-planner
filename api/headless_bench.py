#!/usr/bin/env python3
"""
headless_bench.py — Estresa el motor sin Godot.

Pide ticks lo más rápido que el backend pueda, mide latencia, cuenta diffs,
imprime estadísticas de propagación. No abre ventana, no renderiza, no consume
GPU. Pensado para responder: ¿es el motor el cuello de botella, o es Godot?

Determinismo:
    El motor es determinista por construcción: el terreno (`world.dat`) fija el
    fuel, la ignición fija el origen, no se introduce aleatoriedad en el solver.
    No hay flag `--seed` porque no hay RNG. Dos ejecuciones consecutivas con la
    misma ignición producen latencias cuya diferencia media debe ser < 5%
    (ruido de scheduling/cachés).

Comando estándar de comparación antes/después en PRs del milestone
"Optimización del motor: paralelismo + reducción de coste":

    python3 api/headless_bench.py --ticks 200 --csv bench_<rama>.csv

El CSV se adjunta al PR junto a la tabla de latencias por tick.

Uso:
    python3 headless_bench.py                       # 200 ticks, ignición central
    python3 headless_bench.py --ticks 500           # 500 ticks y termina
    python3 headless_bench.py --no-reset            # no resetea al inicio
    python3 headless_bench.py --ignite 800 700      # ignición en (x,z) custom
    python3 headless_bench.py --interval 0.0        # sin sleep entre ticks
    python3 headless_bench.py --csv out.csv         # vuelca latencias a CSV
"""

import argparse
import csv
import io
import json
import statistics
import time
import urllib.request
from typing import Iterable

API = "http://localhost:8000"


def post(path, body=None):
    data = json.dumps(body).encode() if body is not None else b""
    req = urllib.request.Request(
        API + path,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"} if body else {},
    )
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())


def get(path):
    with urllib.request.urlopen(API + path) as r:
        return json.loads(r.read())


def stats_celdas(snapshot):
    """Cuenta celdas por estado, rangos de Y y bbox de BURNING.

    El bbox de BURNING se mide en coordenadas mundiales;
    devuelve None si no hay ninguna celda BURNING. Es la métrica de
    "frente del incendio" usada para validar que cambios de perf no
    desplazan la propagación de forma observable.
    """
    estados = {}
    ys = []
    burning_x = []
    burning_y = []
    burning_z = []
    for c in snapshot.get("cells", []):
        estados[c["state"]] = estados.get(c["state"], 0) + 1
        ys.append(c["y"])
        if c["state"] == "BURNING":
            burning_x.append(c["x"])
            burning_y.append(c["y"])
            burning_z.append(c["z"])
    rango_y = (min(ys), max(ys)) if ys else (0, 0)
    bbox_burning = None
    if burning_x:
        bbox_burning = {
            "x": [min(burning_x), max(burning_x)],
            "y": [min(burning_y), max(burning_y)],
            "z": [min(burning_z), max(burning_z)],
        }
    return estados, rango_y, bbox_burning


_FASES_PERFIL = (
    "buoyancy", "presion", "adveccion", "reaccion",
    "sostener", "halos", "desact", "act",
)


def formatear_perfil(stats: dict) -> str:
    """Construye la tabla de desglose por fase a partir de un dict /stats.

    Convierte los acumulados (ns) a ms/tick promedio y porcentaje del coste
    total. Si `ticks` es 0, devuelve un mensaje y nada más.
    """
    ticks = stats.get("ticks", 0)
    if ticks == 0:
        return "[PERFIL] sin ticks acumulados"

    ns_por_fase = [(f, stats.get(f, 0)) for f in _FASES_PERFIL]
    ns_total = sum(v for _, v in ns_por_fase)
    if ns_total == 0:
        return "[PERFIL] sin tiempo acumulado en ninguna fase"

    lineas = [
        "Desglose por fase (acumulado desde el último reset):",
        f"  ticks medidos: {ticks}",
        "  fase            ms/tick      %",
    ]
    for fase, ns in sorted(ns_por_fase, key=lambda kv: -kv[1]):
        ms_tick = ns / 1e6 / ticks
        pct = 100.0 * ns / ns_total
        lineas.append(f"  {fase:<14}{ms_tick:>9.2f}  {pct:>5.1f}%")
    lineas.append(f"  {'total':<14}{ns_total/1e6/ticks:>9.2f}  100.0%")

    # Convergencia Jacobi: nº medio de iteraciones realmente
    # ejecutadas por llamada a resolverPresion. Si está cerca del cap, la
    # parada temprana no se está activando.
    presion_calls = stats.get("presion_calls", 0)
    presion_iters = stats.get("presion_iters", 0)
    if presion_calls > 0:
        avg = presion_iters / presion_calls
        lineas.append("")
        lineas.append(
            f"Jacobi presión: {presion_iters} iters totales / "
            f"{presion_calls} llamadas = {avg:.2f} iters/call"
        )
    return "\n".join(lineas)


def escribir_csv(filas: Iterable[dict], destino) -> None:
    """Escribe una iterable de filas a CSV con cabecera fija.

    Cada fila es un dict con: tick, latency_ms, n_diffs, burning, smoke.
    `burning` y `smoke` pueden ser None en ticks sin snapshot — se serializan
    como cadena vacía. `destino` es un objeto file-like con `write()` (acepta
    rutas de fichero o `io.StringIO` para tests).
    """
    columnas = ["tick", "latency_ms", "n_diffs", "burning", "smoke"]
    if hasattr(destino, "write"):
        w = csv.DictWriter(destino, fieldnames=columnas)
        w.writeheader()
        for fila in filas:
            w.writerow({k: ("" if fila.get(k) is None else fila.get(k)) for k in columnas})
    else:
        with open(destino, "w", newline="") as f:
            escribir_csv(filas, f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ticks", type=int, default=200, help="número de ticks a ejecutar")
    ap.add_argument("--interval", type=float, default=0.0, help="sleep entre ticks (s)")
    ap.add_argument("--ignite", nargs=2, type=int, metavar=("X", "Z"),
                    default=[799, 696], help="celda inicial de ignición")
    ap.add_argument("--no-reset", action="store_true", help="no resetear al inicio")
    ap.add_argument("--snapshot-cada", type=int, default=20,
                    help="cada cuántos ticks medir el snapshot completo")
    ap.add_argument("--csv", type=str, default=None,
                    help="path donde volcar las latencias por tick en CSV")
    ap.add_argument("--validacion-json", type=str, default=None,
                    help="path donde volcar conteos+bbox BURNING por snapshot "
                         "(formato JSON, una entrada por tick de snapshot)")
    ap.add_argument("--no-perfil", action="store_true",
                    help="omitir la llamada final a /stats — útil cuando el "
                         "motor no soporta el comando STATS (p.ej. binario de "
                         "una versión anterior para validación de regresión)")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    if not args.no_reset:
        post("/reset")
        time.sleep(0.05)

    x, z = args.ignite
    post("/ignite", {"x": x, "z": z})
    print(f"[INIT] ignición en ({x}, {z}); {args.ticks} ticks, interval={args.interval}s")

    latencias_tick = []
    latencias_snapshot = []
    diffs_por_tick = []
    serie = []  # (tick, n_burning, n_smoke, latencia_ms)
    filas_csv = []  # una fila por tick para volcar a CSV
    validacion = []  # una entrada por snapshot con counts + bbox BURNING

    t0_total = time.perf_counter()
    for i in range(1, args.ticks + 1):
        t0 = time.perf_counter()
        resp = post("/tick")
        dt_ms = (time.perf_counter() - t0) * 1000.0
        latencias_tick.append(dt_ms)
        n_changed = len(resp.get("changed", []))
        diffs_por_tick.append(n_changed)

        burning = None
        smoke = None
        if i % args.snapshot_cada == 0 or i == args.ticks:
            t1 = time.perf_counter()
            snap = get("/snapshot")
            latencias_snapshot.append((time.perf_counter() - t1) * 1000.0)
            estados, rango_y, bbox_burning = stats_celdas(snap)
            burning = estados.get("BURNING", 0)
            smoke = estados.get("SMOKE", 0)
            serie.append((i, burning, smoke, dt_ms))
            validacion.append({
                "tick": i,
                "counts": dict(estados),
                "bbox_burning": bbox_burning,
            })
            if not args.quiet:
                print(f"[t={i:>4}] tick={dt_ms:6.1f}ms diffs={n_changed:>5} "
                      f"burning={burning:>5} smoke={smoke:>6} y∈{rango_y}")

        filas_csv.append({
            "tick": i,
            "latency_ms": f"{dt_ms:.3f}",
            "n_diffs": n_changed,
            "burning": burning,
            "smoke": smoke,
        })

        if args.interval > 0:
            time.sleep(args.interval)

    total = time.perf_counter() - t0_total
    print()
    print("─" * 60)
    print(f"Tiempo total: {total:.2f}s ({args.ticks/total:.1f} ticks/s reales)")
    print()
    print("Latencia /tick (ms):")
    print(f"  media={statistics.mean(latencias_tick):.2f}  "
          f"p50={statistics.median(latencias_tick):.2f}  "
          f"p95={statistics.quantiles(latencias_tick, n=20)[18]:.2f}  "
          f"max={max(latencias_tick):.2f}  "
          f"min={min(latencias_tick):.2f}")
    if latencias_snapshot:
        print(f"Latencia /snapshot (ms): media={statistics.mean(latencias_snapshot):.2f}  "
              f"max={max(latencias_snapshot):.2f}")
    print(f"Diffs por tick: media={statistics.mean(diffs_por_tick):.1f}  "
          f"max={max(diffs_por_tick)}  total={sum(diffs_por_tick)}")

    # Pico de carga
    if serie:
        pico = max(serie, key=lambda r: r[1] + r[2])
        print(f"\nPico de carga en tick {pico[0]}: {pico[1]} BURNING, {pico[2]} SMOKE, "
              f"latencia {pico[3]:.1f}ms")

    if args.csv:
        escribir_csv(filas_csv, args.csv)
        print(f"\n[CSV] {len(filas_csv)} filas escritas en {args.csv}")

    if args.validacion_json:
        with open(args.validacion_json, "w") as f:
            json.dump(validacion, f, indent=2)
        print(f"[VALIDACION] {len(validacion)} snapshots → {args.validacion_json}")

    # Desglose del perfil acumulado en el motor. Una sola GET al final
    # para no inflar la latencia de cada tick.
    if not args.no_perfil:
        try:
            perfil = get("/stats")
            print()
            print(formatear_perfil(perfil))
        except Exception as e:
            print(f"\n[PERFIL] no disponible: {e}")


if __name__ == "__main__":
    main()
