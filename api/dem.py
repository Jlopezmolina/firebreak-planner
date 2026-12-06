"""DEM — modelo digital de elevación: altura fina por celda.

El motor C++ solo guarda la altura como nivel grueso 0–19 (~7.7 m/nivel), que
basta para la simulación pero no para el coste del trazado A*. El pathfinding
necesita elevación y pendiente **por celda** (1 celda = 1 m). Este módulo lee
`heightmap_16bit.png` una vez y las expone.

Convención idéntica a `tools/build_world.py` (la fuente de verdad de los datos):
el píxel 16-bit normalizado [0,1] mapea a [ELEV_MIN, ELEV_MAX] metros. Así la
elevación que ve el A* coincide con la que generó `world.dat`.

Coordenadas: enteros (x, z) en celdas mundiales = metros, igual que el contrato
de cortafuegos (x ∈ [0, WIDTH), z ∈ [0, DEPTH)).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
HEIGHTMAP_PATH = ROOT / "data" / "heightmap_16bit.png"

WIDTH = 1598   # metros (= celdas; 1 celda = 1 m)
DEPTH = 1393
ELEV_MIN = 1597.0
ELEV_MAX = 1743.0


class DEM:
    """Elevación y pendiente por celda, cargadas del heightmap.

    `elev` y `slope` son matrices float32 de forma (DEPTH, WIDTH) indexadas
    [z, x]. La pendiente es la magnitud del gradiente de elevación (m/m); como
    las celdas son de 1 m, equivale a metros de desnivel por metro recorrido.
    """

    def __init__(self, path: Path | str = HEIGHTMAP_PATH):
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"heightmap no encontrado en {path}")
        img = Image.open(path)
        if img.mode != "I;16":
            img = img.convert("I;16")
        raw = np.array(img, dtype=np.uint16)  # (DEPTH, WIDTH)
        if raw.shape != (DEPTH, WIDTH):
            raise ValueError(
                f"heightmap esperado {WIDTH}×{DEPTH}, recibido "
                f"{raw.shape[1]}×{raw.shape[0]}"
            )
        self.elev = ELEV_MIN + (raw.astype(np.float32) / 65535.0) * (ELEV_MAX - ELEV_MIN)
        # Gradiente: np.gradient devuelve [d/dz, d/dx] con espaciado 1 m.
        gz, gx = np.gradient(self.elev)
        self.slope = np.sqrt(gx * gx + gz * gz).astype(np.float32)

    @staticmethod
    def en_rango(x: int, z: int) -> bool:
        return 0 <= x < WIDTH and 0 <= z < DEPTH

    def elevacion(self, x: int, z: int) -> float:
        """Elevación en metros en la celda (x, z). Fuera de rango → clamp al borde."""
        x = min(max(x, 0), WIDTH - 1)
        z = min(max(z, 0), DEPTH - 1)
        return float(self.elev[z, x])

    def pendiente(self, x: int, z: int) -> float:
        """Pendiente (m/m) en la celda (x, z). Fuera de rango → clamp al borde."""
        x = min(max(x, 0), WIDTH - 1)
        z = min(max(z, 0), DEPTH - 1)
        return float(self.slope[z, x])
