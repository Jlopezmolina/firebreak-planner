"""Trazado automático de cortafuegos con A* sobre el DEM.

El A* vive en Python (el pathfinding no es física, así que no entra en el motor).
Calcula un camino entre origen y destino (en metros reales) minimizando una
función de coste ponderada y devuelve un **vector de celdas `[[x, z], ...]`**
idéntico al que produce el dibujado manual → se envía por el flujo de
`/firebreak` y reutiliza pintado/terraformado/CORTAFUEGOS/enfriamiento sin código
nuevo.

Coste de entrar en una celda (todos los pesos son parametrizables, CosteParams):

    w_longitud  · paso            (1 recto, √2 diagonal)
  + w_pendiente · pendiente(x,z)  (m/m, de dem.py)
  + w_biomasa   · fuel(x,z)       (0..1, de world.dat)
  + w_especies  · 1{especie penalizada}  (pinus/encina/quejigo por defecto)

Los datos finos (elevación/pendiente, fuel por celda, especies por celda) se
cargan una vez. La pendiente y el fuel coinciden con los que usa la simulación
(misma convención que build_world.py / world.dat).
"""
from __future__ import annotations

import heapq
import math
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

import dem

ROOT = Path(__file__).resolve().parents[1]
WORLD_DAT_PATH = ROOT / "data" / "world.dat"
ESPECIES_PATH = ROOT / "data" / "especies_map.png"

# Geometría de world.dat (idéntica a tools/build_world.py / engine/world.h).
CELDAS_QUAD = 50

# Especies penalizadas por defecto (color RGB en data/especies_map.png). Decidido
# con el usuario: preservar los árboles (pino carrasco, encina, quejigo); el
# matorral y el resto no se penalizan. Tunable vía CosteParams.especies_penal.
COLOR_PINUS  = (0, 255, 255)    # cian
COLOR_ENCINA = (127, 0, 255)    # violeta
COLOR_QUEJIGO = (255, 128, 0)   # naranja
ESPECIES_PENAL_DEFAULT = (COLOR_PINUS, COLOR_ENCINA, COLOR_QUEJIGO)


@dataclass
class CosteParams:
    """Pesos de la función de coste del trazado. Ajustables (análisis de
    sensibilidad). Defaults de partida — se afinan más tarde."""
    w_longitud: float = 1.0
    w_pendiente: float = 5.0
    w_biomasa: float = 2.0
    w_especies: float = 5.0


def cargar_fuel(path: Path | str = WORLD_DAT_PATH) -> np.ndarray:
    """Lee el fuel_coefficient por celda desde world.dat → matriz (DEPTH, WIDTH).

    Formato (little-endian, sin padding), ver build_world.py:
      HEADER  <4sHHBBBBB>
      por cuadrante: <Ifffff> + B num_vecinos + num_vecinos·I + celdas
      celda: <Bf> (y_superficie, fuel) en orden (cz, cx)
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"world.dat no encontrado en {path}")
    buf = path.read_bytes()

    magic, w, d, nqx, nqz, cqx, cqz, _ny = _unpack("<4sHHBBBBB", buf, 0)
    if magic != b"WLD1":
        raise ValueError(f"world.dat con magic inesperado: {magic!r}")
    if (w, d) != (dem.WIDTH, dem.DEPTH):
        raise ValueError(f"world.dat {w}×{d} ≠ DEM {dem.WIDTH}×{dem.DEPTH}")

    fuel = np.zeros((d, w), dtype=np.float32)
    celda_dt = np.dtype([("y", np.uint8), ("fuel", "<f4")])  # packed, 5 bytes
    quad_hdr = 4 + 5 * 4  # <Ifffff>
    off = 13  # tamaño del HEADER
    n_celdas = cqx * cqz
    for _ in range(nqx * nqz):
        cuad_id = _unpack("<I", buf, off)[0]
        off += quad_hdr
        n_vec = buf[off]
        off += 1 + n_vec * 4
        bloque = np.frombuffer(buf, dtype=celda_dt, count=n_celdas, offset=off)
        off += n_celdas * celda_dt.itemsize
        qx = cuad_id % nqx
        qz = cuad_id // nqx
        fuel_quad = bloque["fuel"].reshape(cqz, cqx)  # [cz, cx]
        x0, z0 = qx * CELDAS_QUAD, qz * CELDAS_QUAD
        x1, z1 = min(x0 + cqx, w), min(z0 + cqz, d)
        fuel[z0:z1, x0:x1] = fuel_quad[: z1 - z0, : x1 - x0]
    return fuel


def cargar_especies_penal(
    path: Path | str = ESPECIES_PATH,
    colores: tuple = ESPECIES_PENAL_DEFAULT,
) -> np.ndarray:
    """Máscara (DEPTH, WIDTH) bool: True donde la celda es una especie penalizada.

    Lee data/especies_map.png (RGBA, color por especie; lo genera build_world).
    Si no existe, devuelve todo False (sin penalización de especie) — el trazado
    sigue funcionando con los otros factores.
    """
    path = Path(path)
    if not path.exists():
        return np.zeros((dem.DEPTH, dem.WIDTH), dtype=bool)
    img = Image.open(path).convert("RGB")
    if img.size != (dem.WIDTH, dem.DEPTH):
        img = img.resize((dem.WIDTH, dem.DEPTH), Image.NEAREST)
    px = np.asarray(img, dtype=np.uint8)  # (DEPTH, WIDTH, 3)
    penal = np.zeros((dem.DEPTH, dem.WIDTH), dtype=bool)
    for c in colores:
        penal |= np.all(px == np.array(c, dtype=np.uint8), axis=-1)
    return penal


def _unpack(fmt, buf, off):
    return struct.unpack_from(fmt, buf, off)


# Vecindario de 8 (offsets dx, dz) con su coste de paso base (√2 en diagonal).
_DIAG = math.sqrt(2.0)
_VECINOS = [
    (1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
    (1, 1, _DIAG), (1, -1, _DIAG), (-1, 1, _DIAG), (-1, -1, _DIAG),
]


class Pathfinder:
    """A* sobre la rejilla de celdas. Recibe las matrices de datos (pendiente,
    fuel, especies penalizadas), todas de forma (depth, width)."""

    def __init__(self, slope: np.ndarray, fuel: np.ndarray, penal: np.ndarray):
        if not (slope.shape == fuel.shape == penal.shape):
            raise ValueError("slope, fuel y penal deben tener la misma forma")
        self.slope = slope
        self.fuel = fuel
        self.penal = penal
        self.depth, self.width = slope.shape

    @classmethod
    def desde_archivos(cls) -> "Pathfinder":
        """Carga los datos reales: pendiente (heightmap), fuel (world.dat),
        especies (especies_map.png)."""
        d = dem.DEM()
        fuel = cargar_fuel()
        penal = cargar_especies_penal()
        return cls(d.slope, fuel, penal)

    def _en_rango(self, x: int, z: int) -> bool:
        return 0 <= x < self.width and 0 <= z < self.depth

    def buscar(
        self,
        origen: tuple[float, float],
        destino: tuple[float, float],
        params: CosteParams | None = None,
        max_expansiones: int = 4_000_000,
    ) -> list[list[int]]:
        """A* entre origen y destino (en metros reales). Devuelve el vector de
        celdas `[[x, z], ...]` del camino, o `[]` si no hay camino."""
        params = params or CosteParams()
        sx, sz = int(origen[0]), int(origen[1])
        gx, gz = int(destino[0]), int(destino[1])
        if not (self._en_rango(sx, sz) and self._en_rango(gx, gz)):
            return []

        def h(x: int, z: int) -> float:
            # Distancia euclídea × w_longitud: cota inferior admisible (el coste
            # de paso nunca es menor que w_longitud · distancia).
            return math.hypot(x - gx, z - gz) * params.w_longitud

        inicio = (sx, sz)
        meta = (gx, gz)
        g: dict[tuple[int, int], float] = {inicio: 0.0}
        came: dict[tuple[int, int], tuple[int, int]] = {}
        abierto: list[tuple[float, float, tuple[int, int]]] = [(h(sx, sz), 0.0, inicio)]
        cerrado: set[tuple[int, int]] = set()
        expansiones = 0

        while abierto:
            _f, gc, actual = heapq.heappop(abierto)
            if actual == meta:
                return self._reconstruir(came, actual)
            if actual in cerrado:
                continue
            cerrado.add(actual)
            expansiones += 1
            if expansiones > max_expansiones:
                return []
            ax, az = actual
            for dx, dz, paso in _VECINOS:
                nx, nz = ax + dx, az + dz
                if not self._en_rango(nx, nz) or (nx, nz) in cerrado:
                    continue
                coste = (
                    params.w_longitud * paso
                    + params.w_pendiente * float(self.slope[nz, nx])
                    + params.w_biomasa * float(self.fuel[nz, nx])
                    + params.w_especies * (1.0 if self.penal[nz, nx] else 0.0)
                )
                ng = gc + coste
                if ng < g.get((nx, nz), math.inf):
                    g[(nx, nz)] = ng
                    came[(nx, nz)] = actual
                    heapq.heappush(abierto, (ng + h(nx, nz), ng, (nx, nz)))
        return []

    def coste_camino(self, cells: list, params: CosteParams | None = None) -> float:
        """Coste total de un camino ya trazado (suma de la función de coste por
        celda + el paso entre celdas consecutivas). Mismo coste que minimiza el
        A*; lo usa la evaluación para el factor 'coste del camino'."""
        params = params or CosteParams()
        if not cells:
            return 0.0
        total = 0.0
        prev = None
        for c in cells:
            x = min(max(int(c[0]), 0), self.width - 1)
            z = min(max(int(c[1]), 0), self.depth - 1)
            total += (params.w_pendiente * float(self.slope[z, x])
                      + params.w_biomasa * float(self.fuel[z, x])
                      + params.w_especies * (1.0 if self.penal[z, x] else 0.0))
            if prev is not None:
                total += params.w_longitud * math.hypot(x - prev[0], z - prev[1])
            prev = (x, z)
        return total

    @staticmethod
    def _reconstruir(came, actual) -> list[list[int]]:
        camino = [actual]
        while actual in came:
            actual = came[actual]
            camino.append(actual)
        camino.reverse()
        return [[x, z] for (x, z) in camino]


# Instancia cacheada: cargar el DEM + fuel + especies es relativamente caro
# (lee PNG y parsea world.dat), así que se hace una sola vez y se reutiliza entre
# peticiones de /trazar. No depende del proceso del motor.
_instancia: Pathfinder | None = None


def instancia() -> Pathfinder:
    global _instancia
    if _instancia is None:
        _instancia = Pathfinder.desde_archivos()
    return _instancia
