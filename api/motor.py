"""Comunicación con el motor C++ — protocolo de cuadrantes.

El proceso C++ se lanza una vez con Popen y se mantiene vivo entre comandos.

Protocolo:
    API → motor (stdin):
        IGNITE wx wz                 coordenadas mundiales en metros
        TICK                         avanza un tick
        RESET                        limpia el estado dinámico
        STATS                        pide el desglose acumulado por fase
        FIREBREAK_BATCH I N          pinta N celdas con intensidad I.
                                     Tras la cabecera, N líneas "x z".
        FIREBREAK_UNDO_BATCH N       deshace N cortafuegos previos.
                                     Tras la cabecera, N líneas "x z".
        WIND vx vz                   fija el viento global en m/s.
                                     vx, vz en coordenadas del MUNDO.
        SMOKE_VIRTUAL on|off         activa/desactiva la emisión de SMOKE
                                     en celdas AIR calientes. La
                                     física del motor no cambia.
        PHYSICS_MODE surface|volumetric  fija el modo de física. Solo
                                     afecta a cuadrantes activados DESPUÉS;
                                     la API lo combina con RESET para un
                                     cambio limpio. Responde MODE <modo>.
        MODE                         consulta el modo de física activo.
                                     Responde MODE <modo>.
        QUADRANTS                    pide snapshot de la rejilla y los
                                     cuadrantes activos.
        FUEL_MAP                     pide el mapa estático de
                                     fuel_coefficient por celda.
        QUIT                         salida limpia

    motor → API (stdout):
        CHANGED wx wy wz STATE TEMP
        TICK_DONE N
        MODE surface|volumetric      modo de física activo
        FIREBREAK_DONE N             N celdas procesadas por FIREBREAK_BATCH
        FIREBREAK_UNDO_DONE N        N celdas procesadas por FIREBREAK_UNDO_BATCH
        STATS ticks=N viento=ns buoyancy=ns presion=ns adveccion=ns reaccion=ns
              sostener=ns halos=ns desact=ns act=ns presion_iters=N presion_calls=N
"""
from __future__ import annotations

import subprocess
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOTOR_PATH = ROOT / "engine" / "motor"
WORLD_DAT_PATH = ROOT / "data" / "world.dat"

_proceso: subprocess.Popen | None = None

# Lock para serializar el acceso al motor desde múltiples threads de
# FastAPI. El motor es un proceso único con stdin/stdout; si dos
# endpoints (p.ej. /tick y /quadrants) escriben/leen a la vez, los
# comandos y las respuestas se entremezclan y el parser revienta
# (`ValueError: could not convert string to float: '6.211.3827'`
# = dos floats de líneas CHANGED distintas concatenados).
#
# Cada función pública adquiere este lock al inicio. Los helpers
# internos no — solo se llaman desde dentro del lock.
_lock = threading.Lock()


def _vivo() -> bool:
    return _proceso is not None and _proceso.poll() is None


def _arrancar() -> subprocess.Popen:
    global _proceso
    if not MOTOR_PATH.exists():
        raise FileNotFoundError(
            f"Motor no encontrado en {MOTOR_PATH}. "
            f"Compílalo con: g++ -std=c++17 {ROOT}/engine/main.cpp -o {MOTOR_PATH}"
        )
    if not WORLD_DAT_PATH.exists():
        raise FileNotFoundError(
            f"world.dat no encontrado en {WORLD_DAT_PATH}. "
            f"Genéralo con: python {ROOT}/tools/build_world.py"
        )
    _proceso = subprocess.Popen(
        [str(MOTOR_PATH), str(WORLD_DAT_PATH)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    return _proceso


def _proceso_activo() -> subprocess.Popen:
    if not _vivo():
        _arrancar()
    assert _proceso is not None
    return _proceso


def ignite(wx: float, wz: float) -> None:
    with _lock:
        p = _proceso_activo()
        assert p.stdin is not None
        p.stdin.write(f"IGNITE {wx} {wz}\n")
        p.stdin.flush()


def tick() -> list[dict]:
    """Ejecuta un tick y devuelve la lista de celdas que han cambiado."""
    with _lock:
        p = _proceso_activo()
        assert p.stdin is not None and p.stdout is not None
        p.stdin.write("TICK\n")
        p.stdin.flush()

        cambios: list[dict] = []
        while True:
            linea = p.stdout.readline()
            if not linea:
                raise RuntimeError("El motor cerró stdout inesperadamente")
            linea = linea.strip()
            if linea.startswith("TICK_DONE"):
                return cambios
            if linea.startswith("CHANGED"):
                partes = linea.split()
                if len(partes) == 6:
                    _, wx, wy, wz, st, t = partes
                    cambios.append({
                        "x": int(wx),
                        "y": int(wy),
                        "z": int(wz),
                        "state": st,
                        "temperature": float(t),
                    })


def reset() -> None:
    with _lock:
        if not _vivo():
            return
        assert _proceso is not None and _proceso.stdin is not None
        _proceso.stdin.write("RESET\n")
        _proceso.stdin.flush()


def _leer_mode() -> str:
    """Lee la respuesta `MODE <surface|volumetric>` del motor.

    Helper interno: se llama desde dentro del lock, tras escribir un comando
    que el motor responde con una línea MODE (PHYSICS_MODE o MODE).
    """
    assert _proceso is not None and _proceso.stdout is not None
    while True:
        linea = _proceso.stdout.readline()
        if not linea:
            raise RuntimeError("El motor cerró stdout inesperadamente")
        linea = linea.strip()
        if linea.startswith("MODE"):
            partes = linea.split()
            return partes[1] if len(partes) >= 2 else "surface"


def get_physics_mode() -> str:
    """Devuelve el modo de física activo: "surface" o "volumetric".

    Si el motor aún no se ha arrancado, devuelve "surface" sin forzar el
    arranque (es el default del binario; coherente con `stats()` y
    `quadrants()`).
    """
    with _lock:
        if not _vivo():
            return "surface"
        assert _proceso is not None and _proceso.stdin is not None
        _proceso.stdin.write("MODE\n")
        _proceso.stdin.flush()
        return _leer_mode()


def set_physics_mode(mode: str) -> str:
    """Fija el modo de física en el motor y devuelve el modo efectivo.

    `mode` es "surface" o "volumetric" (validado antes en main.py). El cambio
    solo afecta a los cuadrantes que se activen después, por eso el caller lo
    combina con un RESET para arrancar limpio.
    """
    with _lock:
        p = _proceso_activo()
        assert p.stdin is not None
        p.stdin.write(f"PHYSICS_MODE {mode}\n")
        p.stdin.flush()
        return _leer_mode()


def set_humo_virtual(activo: bool) -> None:
    """Activa o desactiva la emisión de SMOKE virtual en el motor.

    Cuando está OFF, el motor sigue calculando advección y buoyancy
    igual (la física no cambia), pero deja de emitir CHANGEDs con
    state=SMOKE para celdas AIR calientes. Resultado: el bench vuelve
    a baseline (~250ms/tick) y Godot deja de procesar miles de quads
    de humo.

    Fire-and-forget como `set_viento`: el motor no responde.
    """
    with _lock:
        p = _proceso_activo()
        assert p.stdin is not None
        val = "on" if activo else "off"
        p.stdin.write(f"SMOKE_VIRTUAL {val}\n")
        p.stdin.flush()


def set_viento(vx: float, vz: float) -> None:
    """Fija el viento global.

    `vx` y `vz` son las componentes en coordenadas del **mundo** (X mundo y
    Z mundo, m/s). El swap a la convención interna del motor (`Vec3.y` ↔
    Z mundo) sucede dentro de `Simulacion::set_viento` en C++.

    Comando de fire-and-forget: el motor no responde — sólo aplica el
    nuevo valor al siguiente tick. Análogo a `ignite`.
    """
    with _lock:
        p = _proceso_activo()
        assert p.stdin is not None
        p.stdin.write(f"WIND {vx} {vz}\n")
        p.stdin.flush()


def pintar_firebreak(cells: list[tuple[int, int]], intensidad: float = 1.0) -> int:
    """Pinta cortafuegos en N celdas.

    Cada celda (x, z) recibe `nuevo_fuel = actual * (1 - intensidad)`.
    `intensidad ∈ [0, 1]`. La validación del rango se hace antes (en
    main.py, vía pydantic); aquí confiamos en el contrato.

    Devuelve el número de celdas que el motor reportó procesadas (puede
    ser menor que `len(cells)` si alguna línea está malformada, aunque
    en uso normal coincide).
    """
    with _lock:
        p = _proceso_activo()
        assert p.stdin is not None and p.stdout is not None
        n = len(cells)
        p.stdin.write(f"FIREBREAK_BATCH {intensidad} {n}\n")
        for x, z in cells:
            p.stdin.write(f"{x} {z}\n")
        p.stdin.flush()
        while True:
            linea = p.stdout.readline()
            if not linea:
                raise RuntimeError("El motor cerró stdout inesperadamente")
            linea = linea.strip()
            if linea.startswith("FIREBREAK_DONE"):
                return int(linea.split()[1])


def deshacer_firebreak(cells: list[tuple[int, int]]) -> int:
    """Deshace cortafuegos en N celdas.

    Si una celda nunca fue pintada, el motor la trata como no-op
    silencioso pero la cuenta como "procesada" sintácticamente.
    Devuelve el número de celdas reportadas procesadas.
    """
    with _lock:
        p = _proceso_activo()
        assert p.stdin is not None and p.stdout is not None
        n = len(cells)
        p.stdin.write(f"FIREBREAK_UNDO_BATCH {n}\n")
        for x, z in cells:
            p.stdin.write(f"{x} {z}\n")
        p.stdin.flush()
        while True:
            linea = p.stdout.readline()
            if not linea:
                raise RuntimeError("El motor cerró stdout inesperadamente")
            linea = linea.strip()
            if linea.startswith("FIREBREAK_UNDO_DONE"):
                return int(linea.split()[1])


_CAMPOS_STATS = (
    "ticks", "viento", "buoyancy", "presion", "adveccion",
    "reaccion", "sostener", "halos", "desact", "act",
    "presion_iters", "presion_calls",
)


def parse_stats(linea: str) -> dict[str, int]:
    """Parsea una línea STATS del motor a un dict {campo: int_ns}.

    Formato esperado:
        STATS ticks=N buoyancy=ns presion=ns ...

    Cualquier campo desconocido se ignora; cualquier campo conocido ausente
    queda fuera del dict (el caller decide qué hacer).
    """
    if not linea.startswith("STATS"):
        raise ValueError(f"línea no es un STATS: {linea!r}")
    out: dict[str, int] = {}
    for tok in linea.split()[1:]:
        if "=" not in tok:
            continue
        clave, valor = tok.split("=", 1)
        if clave in _CAMPOS_STATS:
            out[clave] = int(valor)
    return out


def stats() -> dict[str, int]:
    """Pide al motor el perfil acumulado y devuelve el desglose en ns por fase.

    Si el motor aún no se ha arrancado, devuelve un dict con todos los campos
    a 0 (no hay nada que medir). No fuerza un arranque del subproceso para no
    confundir tests que verifican el ciclo de vida.
    """
    with _lock:
        if not _vivo():
            return {k: 0 for k in _CAMPOS_STATS}
        assert _proceso is not None
        assert _proceso.stdin is not None and _proceso.stdout is not None
        _proceso.stdin.write("STATS\n")
        _proceso.stdin.flush()
        while True:
            linea = _proceso.stdout.readline()
            if not linea:
                raise RuntimeError("El motor cerró stdout inesperadamente")
            linea = linea.strip()
            if linea.startswith("STATS"):
                return parse_stats(linea)


def quadrants() -> dict:
    """Pide al motor el snapshot de la rejilla y los cuadrantes activos.

    Devuelve:
        {
            "shape":          [qx, qz],          # rejilla global
            "tamano_celdas":  [tam_x, tam_z],    # celdas por cuadrante
            "activos":        [id1, id2, ...],
        }

    Si el motor aún no se ha arrancado, devuelve shape (0,0) y activos
    vacío (no fuerza arranque del subproceso — coherente con `stats()`).
    """
    with _lock:
        if not _vivo():
            return {"shape": [0, 0], "tamano_celdas": [0, 0], "activos": []}
        assert _proceso is not None
        assert _proceso.stdin is not None and _proceso.stdout is not None
        _proceso.stdin.write("QUADRANTS\n")
        _proceso.stdin.flush()
        while True:
            linea = _proceso.stdout.readline()
            if not linea:
                raise RuntimeError("El motor cerró stdout inesperadamente")
            linea = linea.strip()
            if linea.startswith("QUADRANTS"):
                return parse_quadrants(linea)


def parse_quadrants(linea: str) -> dict:
    """Parsea una línea QUADRANTS del motor a dict.

    Formato esperado:
        QUADRANTS qx=N qz=M tam_x=CX tam_z=CZ activos=id1,id2,...

    Tokens desconocidos se ignoran; campos numéricos ausentes quedan a 0.
    """
    if not linea.startswith("QUADRANTS"):
        raise ValueError(f"línea no es un QUADRANTS: {linea!r}")
    qx = qz = tam_x = tam_z = 0
    activos: list[int] = []
    for tok in linea.split()[1:]:
        clave, _, valor = tok.partition("=")
        if clave == "qx":
            qx = int(valor)
        elif clave == "qz":
            qz = int(valor)
        elif clave == "tam_x":
            tam_x = int(valor)
        elif clave == "tam_z":
            tam_z = int(valor)
        elif clave == "activos":
            activos = [int(x) for x in valor.split(",") if x]
    return {
        "shape": [qx, qz],
        "tamano_celdas": [tam_x, tam_z],
        "activos": activos,
    }


def fuel_map() -> dict:
    """Pide el mapa estático de fuel_coefficient al motor.

    Devuelve:
        {
            "width":  W,
            "height": H,
            "data":   bytes,   # W*H bytes, cada uno = round(fuel * 255)
        }

    Si el motor aún no se ha arrancado, lo arranca (el fuel_map vive en
    `world.dat`, así que es válido pedirlo antes de cualquier ignite).
    """
    with _lock:
        p = _proceso_activo()
        assert p.stdin is not None and p.stdout is not None
        p.stdin.write("FUEL_MAP\n")
        p.stdin.flush()

        width = height = 0
        hex_line: str | None = None
        while True:
            linea = p.stdout.readline()
            if not linea:
                raise RuntimeError("El motor cerró stdout inesperadamente")
            linea = linea.strip()
            if linea.startswith("FUEL_MAP_HEADER"):
                for tok in linea.split()[1:]:
                    k, _, v = tok.partition("=")
                    if k == "w":
                        width = int(v)
                    elif k == "h":
                        height = int(v)
            elif linea == "FUEL_MAP_DONE":
                break
            elif linea and hex_line is None and all(
                c in "0123456789abcdef" for c in linea[:8]
            ):
                # La línea hex es la que sigue al header.
                hex_line = linea

        if hex_line is None or width == 0 or height == 0:
            raise RuntimeError("FUEL_MAP malformado: header o datos ausentes")
        if len(hex_line) != 2 * width * height:
            raise RuntimeError(
                f"FUEL_MAP datos inconsistentes: hex_len={len(hex_line)} "
                f"vs esperado={2 * width * height}"
            )

        data = bytes.fromhex(hex_line)
        return {"width": width, "height": height, "data": data}


def shutdown() -> None:
    """Cierra el proceso C++ limpiamente."""
    global _proceso
    with _lock:
        if not _vivo():
            _proceso = None
            return
        assert _proceso is not None
        try:
            if _proceso.stdin is not None:
                _proceso.stdin.write("QUIT\n")
                _proceso.stdin.flush()
                _proceso.stdin.close()
            _proceso.wait(timeout=2)
        except Exception:
            _proceso.kill()
            _proceso.wait()
        _proceso = None
