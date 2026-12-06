"""Bench de tiempo por tick en función del número de cuadrantes activos.

Pilota el binario `engine/motor` por stdin/stdout (mismo camino que la API).

Patrón de medición:
- Para cada N en --activos, ignita en N puntos lo bastante separados como para
  que cada ignición caiga en un cuadrante distinto y no se propaguen entre sí
  durante la ventana medida.
- Descarta los primeros --warmup ticks (allocs iniciales).
- Mide los siguientes --ticks ticks y reporta media, p95, mín y máx en ms.
- Verifica que el motor reporta exactamente N cuadrantes activos durante la
  ventana. Si no, aborta la medición de ese punto.

Uso:
    .venv/bin/python bench_tick.py --activos 1 5 10 20
    .venv/bin/python bench_tick.py --activos 1 5 10 20 --json baseline.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOTOR_PATH = ROOT / "engine" / "motor"
WORLD_DAT_PATH = ROOT / "data" / "world.dat"

CELDAS_QUAD_M = 50
CELDAS_POR_CUADRANTE = CELDAS_QUAD_M * CELDAS_QUAD_M * 20

WORLD_ANCHO_M = 1598
WORLD_FONDO_M = 1393
# Espaciado de 4 cuadrantes entre igniciones: deja un margen de 3 cuadrantes
# vacíos entre dos focos durante la ventana medida (~7 ticks).
SEPARACION_IGNICION_M = 4 * CELDAS_QUAD_M
# Centro del cuadrante (2,2): minimiza la temperatura en los bordes del
# cuadrante origen, lo que retrasa la activación de vecinos.
ORIGEN_REJILLA_M = 2 * CELDAS_QUAD_M + CELDAS_QUAD_M // 2  # 125


class MotorCliente:
    """Wrapper mínimo del protocolo stdin/stdout del motor."""

    def __init__(self, motor_path: Path = MOTOR_PATH, world_path: Path = WORLD_DAT_PATH):
        if not motor_path.exists():
            raise FileNotFoundError(f"Motor no encontrado: {motor_path}")
        if not world_path.exists():
            raise FileNotFoundError(f"world.dat no encontrado: {world_path}")
        self.proc = subprocess.Popen(
            [str(motor_path), str(world_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

    def ignite(self, wx: float, wz: float) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(f"IGNITE {wx} {wz}\n")
        self.proc.stdin.flush()

    def tick(self) -> tuple[float, int]:
        """Ejecuta un TICK. Devuelve (duracion_ms, total_celdas_procesadas)."""
        assert self.proc.stdin is not None and self.proc.stdout is not None
        t0 = time.perf_counter()
        self.proc.stdin.write("TICK\n")
        self.proc.stdin.flush()
        total = -1
        while True:
            linea = self.proc.stdout.readline()
            if not linea:
                raise RuntimeError("El motor cerró stdout inesperadamente")
            linea = linea.rstrip("\n")
            if linea.startswith("TICK_DONE"):
                _, n = linea.split()
                total = int(n)
                break
            # Las líneas CHANGED se descartan: el bench mide tiempo, no estado.
        dt_ms = (time.perf_counter() - t0) * 1000.0
        return dt_ms, total

    def quit(self) -> None:
        if self.proc.poll() is not None:
            return
        try:
            assert self.proc.stdin is not None
            self.proc.stdin.write("QUIT\n")
            self.proc.stdin.flush()
            self.proc.stdin.close()
            self.proc.wait(timeout=2)
        except Exception:
            self.proc.kill()
            self.proc.wait()


def genera_igniciones(n: int,
                      separacion_m: int = SEPARACION_IGNICION_M,
                      origen_m: int = ORIGEN_REJILLA_M) -> list[tuple[int, int]]:
    """Devuelve N puntos en una rejilla con separación fija.

    Cada punto está en el centro de un cuadrante distinto. Con separación de
    4 cuadrantes (200 m) entre puntos y ventana de ~7 ticks medidos, las
    activaciones cruzadas entre focos no aparecen durante la medición.
    """
    if n < 1:
        return []
    # Rejilla de tamaño mínimo que aloje N puntos.
    cols = max(1, int(n ** 0.5))
    while cols * (n + cols - 1) // cols < n:
        cols += 1
    puntos = []
    for i in range(n):
        col = i % cols
        fila = i // cols
        wx = origen_m + col * separacion_m
        wz = origen_m + fila * separacion_m
        if wx >= WORLD_ANCHO_M or wz >= WORLD_FONDO_M:
            raise ValueError(
                f"No caben {n} igniciones con separación {separacion_m} m "
                f"en un mundo de {WORLD_ANCHO_M}×{WORLD_FONDO_M} m"
            )
        puntos.append((wx, wz))
    return puntos


def medir_punto(n: int, warmup: int, ticks_medidos: int) -> dict:
    """Mide tiempos de tick con N cuadrantes activos.

    Devuelve un dict con: n, tick_medio_ms, tick_p95_ms, tick_min_ms,
    tick_max_ms, n_cuadrantes_observado, ticks_medidos.
    """
    cliente = MotorCliente()
    try:
        for wx, wz in genera_igniciones(n):
            cliente.ignite(wx, wz)

        for _ in range(warmup):
            cliente.tick()

        muestras_ms: list[float] = []
        n_observado = -1
        for _ in range(ticks_medidos):
            dt_ms, total = cliente.tick()
            muestras_ms.append(dt_ms)
            observado = total // CELDAS_POR_CUADRANTE
            if n_observado < 0:
                n_observado = observado
            elif observado != n_observado:
                raise RuntimeError(
                    f"Cuadrantes activos cambiaron dentro de la ventana medida "
                    f"({n_observado} → {observado}); reduce ticks_medidos o "
                    f"aumenta separación de igniciones — la propagación contamina "
                    f"la media"
                )

        muestras_ord = sorted(muestras_ms)
        idx_p95 = max(0, int(round(0.95 * (len(muestras_ord) - 1))))
        return {
            "n": n,
            "n_cuadrantes_observado": n_observado,
            "ticks_medidos": ticks_medidos,
            "tick_medio_ms": round(statistics.mean(muestras_ms), 2),
            "tick_p95_ms": round(muestras_ord[idx_p95], 2),
            "tick_min_ms": round(min(muestras_ms), 2),
            "tick_max_ms": round(max(muestras_ms), 2),
        }
    finally:
        cliente.quit()


def imprime_tabla(filas: list[dict]) -> None:
    cab = ["N_pedido", "N_real", "tick_medio_ms", "tick_p95_ms", "tick_min_ms", "tick_max_ms"]
    print(" | ".join(f"{c:>14}" for c in cab))
    print("-+-".join("-" * 14 for _ in cab))
    for f in filas:
        valores = [
            f["n"],
            f["n_cuadrantes_observado"],
            f["tick_medio_ms"],
            f["tick_p95_ms"],
            f["tick_min_ms"],
            f["tick_max_ms"],
        ]
        print(" | ".join(f"{v:>14}" for v in valores))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--activos", type=int, nargs="+", default=[1, 5, 10, 20],
                        help="Lista de N puntos de ignición (≈ N cuadrantes activos)")
    parser.add_argument("--warmup", type=int, default=1,
                        help="Ticks descartados antes de medir (allocs iniciales)")
    parser.add_argument("--ticks", type=int, default=4,
                        help="Ticks medidos por punto. Mantener bajo (≤4) para "
                             "evitar que el motor desactive cuadrantes (con N=20 "
                             "la ventana estable es de 5 ticks)")
    parser.add_argument("--json", type=Path, default=None,
                        help="Si se indica, vuelca el resultado a JSON")
    args = parser.parse_args(argv)

    filas: list[dict] = []
    for n in args.activos:
        print(f"Midiendo N={n}...", file=sys.stderr, flush=True)
        fila = medir_punto(n, args.warmup, args.ticks)
        filas.append(fila)

    imprime_tabla(filas)
    if args.json:
        args.json.write_text(json.dumps({
            "warmup": args.warmup,
            "ticks_medidos_por_punto": args.ticks,
            "puntos": filas,
        }, indent=2))
        print(f"\nJSON escrito en {args.json}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
