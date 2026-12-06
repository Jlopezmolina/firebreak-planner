from contextlib import asynccontextmanager
from typing import Literal, Optional

from fastapi import Body, FastAPI, HTTPException, Response
from pydantic import BaseModel, Field

import evaluacion
import motor
import pathfinding
import resultado
import state
from logger import get_logger
from pathfinding import CosteParams

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("API arrancada — el motor C++ se lanzará al primer comando")
    yield
    motor.shutdown()
    state.clear()
    log.info("API detenida")


app = FastAPI(title="Fire Simulation API", lifespan=lifespan)


class PuntoIgnicion(BaseModel):
    x: float
    z: float


# Payload opcional de /reset.
# `physics_mode` permite conmutar surface|volumetric al resetear. El motor
# solo aplica el modo a los cuadrantes activados DESPUÉS, así que fijar modo
# y resetear en la misma llamada garantiza un arranque limpio. Si se omite,
# el modo activo no se toca. Por diseño (R2) no se expone K (capas de aire):
# queda hardcoded a 1 en el motor.
class ResetPayload(BaseModel):
    physics_mode: Optional[Literal["surface", "volumetric"]] = None


# Payload de cortafuegos.
# `cells` llega como lista de pares [x, z] enteros (índices de celda
# mundial, una celda = 1 m). `intensidad ∈ [0, 1]` con default 1.0.
# DELETE comparte la misma lista pero ignora intensidad.
class FirebreakPayload(BaseModel):
    cells: list[tuple[int, int]]
    intensidad: float = Field(default=1.0, ge=0.0, le=1.0)


class FirebreakUndoPayload(BaseModel):
    cells: list[tuple[int, int]]


# Trazado automático.
# El A* (pathfinding.py) calcula un camino entre origen y destino (metros reales)
# y devuelve el MISMO vector de celdas que produce el dibujado manual. Por diseño
# (tipo A), /trazar SOLO calcula: el cliente envía ese vector a POST /firebreak,
# reutilizando todo el flujo de cortafuegos. Los pesos del coste son opcionales;
# si se omiten, se usan los defaults de CosteParams (afinables más tarde).
class PuntoTrazo(BaseModel):
    x: float
    z: float


class PesosCoste(BaseModel):
    w_longitud: float | None = None
    w_pendiente: float | None = None
    w_biomasa: float | None = None
    w_especies: float | None = None


class TrazarPayload(BaseModel):
    origen: PuntoTrazo
    destino: PuntoTrazo
    pesos: PesosCoste | None = None


# Evaluación de un cortafuegos.
# Autocontenido y reproducible: resetea, pinta el cortafuegos, enciende los focos,
# corre N ticks y recolecta los factores. Comparar dos caminos = dos llamadas.
class EvaluarPayload(BaseModel):
    focos: list[PuntoTrazo]
    firebreak_cells: list[tuple[int, int]] = []
    ticks: int = Field(default=100, ge=1, le=400)
    intensidad: float = Field(default=1.0, ge=0.0, le=1.0)


# Puntuación compuesta. Pesos opcionales (objetivo equilibrado por
# defecto); variarlos = análisis de sensibilidad.
class PesosMetricaPayload(BaseModel):
    w_eficacia: float | None = None
    w_proteccion: float | None = None
    w_tiempo: float | None = None
    w_coste_eficiencia: float | None = None


class PuntuarPayload(BaseModel):
    focos: list[PuntoTrazo]
    firebreak_cells: list[tuple[int, int]]   # el camino a puntuar
    ticks: int = Field(default=100, ge=1, le=400)
    intensidad: float = Field(default=1.0, ge=0.0, le=1.0)
    pesos: PesosMetricaPayload | None = None


# Payload del viento global.
# `vx` y `vz` son las componentes del viento en coordenadas del MUNDO
# (X mundo y Z mundo, m/s). El swap a la convención interna del motor
# (Vec3.y ↔ Z mundo) sucede dentro del motor C++ (Simulacion::set_viento),
# no en la API. La API y Godot hablan en coordenadas del mundo siempre.
class Viento(BaseModel):
    vx: float
    vz: float


# Toggle de SMOKE virtual.
# El motor calcula la columna de humo (advección + buoyancy) siempre.
# Este flag controla únicamente si el motor *reporta* esas celdas AIR
# calientes como SMOKE al cliente. Útil para soltar el cuello I/O
# cuando el usuario no quiere ver la columna.
class HumoVirtual(BaseModel):
    activo: bool


@app.get("/")
def health_check():
    return {"status": "ok"}


@app.post("/reset")
def reset(payload: Optional[ResetPayload] = None):
    mode = payload.physics_mode if payload else None
    log.info("POST /reset (physics_mode=%s)", mode or "sin cambio")
    try:
        if mode is not None:
            # Fijar modo ANTES del reset: el motor solo aplica el modo a los
            # cuadrantes que se activen después, y el reset los limpia.
            motor.set_physics_mode(mode)
        motor.reset()
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    state.clear()
    resultado.reset_sesion()   # Empieza una sesión de evaluación limpia
    return {"status": "ok", "physics_mode": motor.get_physics_mode()}


@app.post("/ignite")
def ignite(punto: PuntoIgnicion):
    log.info("POST /ignite (%.1f, %.1f)", punto.x, punto.z)
    try:
        motor.ignite(punto.x, punto.z)
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    resultado.registrar_foco(punto.x, punto.z)   # Foco de la sesión
    return {"status": "ok"}


@app.post("/tick")
def tick():
    try:
        cambios = motor.tick()
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    resultado.acumular_tick(cambios)   # Factores del incendio en vivo
    diffs = state.update_from_changed(cambios)
    log.debug("/tick — %d cambios motor → %d diffs cliente", len(cambios), len(diffs))
    return {"changed": diffs}


@app.post("/firebreak")
def firebreak(payload: FirebreakPayload):
    log.info(
        "POST /firebreak — %d celdas, intensidad=%.2f",
        len(payload.cells), payload.intensidad,
    )
    try:
        n = motor.pintar_firebreak(payload.cells, payload.intensidad)
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    resultado.registrar_firebreak(payload.cells)   # Cortafuegos de la sesión
    return {"status": "ok", "painted": n}


def _coste_params(pesos: PesosCoste | None) -> CosteParams:
    """Construye CosteParams aplicando solo los pesos provistos (el resto, default)."""
    p = CosteParams()
    if pesos is not None:
        if pesos.w_longitud is not None:
            p.w_longitud = pesos.w_longitud
        if pesos.w_pendiente is not None:
            p.w_pendiente = pesos.w_pendiente
        if pesos.w_biomasa is not None:
            p.w_biomasa = pesos.w_biomasa
        if pesos.w_especies is not None:
            p.w_especies = pesos.w_especies
    return p


@app.get("/trazar/defaults")
def trazar_defaults():
    """Pesos default de la función de coste del A* (CosteParams). Única fuente de
    verdad: el HUD de Godot los pide al arrancar para inicializar sus sliders, así
    no duplica los valores. Si cambian en pathfinding.py, el HUD los sigue."""
    p = CosteParams()
    return {
        "w_longitud": p.w_longitud,
        "w_pendiente": p.w_pendiente,
        "w_biomasa": p.w_biomasa,
        "w_especies": p.w_especies,
    }


@app.post("/trazar")
def trazar(payload: TrazarPayload):
    log.info(
        "POST /trazar (%.1f,%.1f)→(%.1f,%.1f)",
        payload.origen.x, payload.origen.z, payload.destino.x, payload.destino.z,
    )
    params = _coste_params(payload.pesos)
    try:
        pf = pathfinding.instancia()
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    cells = pf.buscar(
        (payload.origen.x, payload.origen.z),
        (payload.destino.x, payload.destino.z),
        params,
    )
    # Vector idéntico al del dibujado manual. El cliente lo envía a POST /firebreak
    # (tipo A): /trazar solo calcula, /firebreak aplica. `cells` vacío = sin camino.
    log.info("/trazar → %d celdas", len(cells))
    return {"cells": cells}


def _simular_escenario(focos, firebreak_cells, ticks, intensidad) -> dict:
    """Escenario limpio y reproducible: reset → pinta el cortafuegos → enciende
    los focos → corre N ticks recolectando factores. Devuelve los factores crudos
. Lo usan /evaluar y /puntuar (este último para baseline + con camino)."""
    motor.reset()
    state.clear()
    if firebreak_cells:
        motor.pintar_firebreak(firebreak_cells, intensidad)
    for fx, fz in focos:   # focos como tuplas (x, z) en metros
        motor.ignite(fx, fz)

    mask = evaluacion.protegidas()
    quemadas: set[tuple[int, int]] = set()
    protegidas_quemadas: set[tuple[int, int]] = set()
    tick_proteccion: int | None = None
    for t in range(1, ticks + 1):
        for c in motor.tick():
            if c["state"] != "BURNING":
                continue
            x, z = c["x"], c["z"]
            quemadas.add((x, z))
            if mask[z, x]:
                protegidas_quemadas.add((x, z))
                if tick_proteccion is None:
                    tick_proteccion = t
    return {
        "ticks": ticks,
        "area_quemada": len(quemadas),
        "protegidas_total": int(mask.sum()),
        "protegidas_quemadas": len(protegidas_quemadas),
        "contenido": tick_proteccion is None,
        "tick_primera_proteccion": tick_proteccion,
    }


@app.post("/evaluar")
def evaluar(payload: EvaluarPayload):
    log.info("POST /evaluar — %d focos, %d celdas firebreak, %d ticks",
             len(payload.focos), len(payload.firebreak_cells), payload.ticks)
    try:
        focos = [(f.x, f.z) for f in payload.focos]
        return _simular_escenario(
            focos, payload.firebreak_cells, payload.ticks, payload.intensidad)
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


def _pesos_metrica(pesos: PesosMetricaPayload | None) -> evaluacion.PesosMetrica:
    p = evaluacion.PesosMetrica()
    if pesos is not None:
        if pesos.w_eficacia is not None:
            p.w_eficacia = pesos.w_eficacia
        if pesos.w_proteccion is not None:
            p.w_proteccion = pesos.w_proteccion
        if pesos.w_tiempo is not None:
            p.w_tiempo = pesos.w_tiempo
        if pesos.w_coste_eficiencia is not None:
            p.w_coste_eficiencia = pesos.w_coste_eficiencia
    return p


@app.post("/puntuar")
def puntuar(payload: PuntuarPayload):
    log.info("POST /puntuar — %d celdas camino, %d ticks",
             len(payload.firebreak_cells), payload.ticks)
    try:
        # Baseline SIN cortafuegos (mismo foco/ticks): el área salvada y la
        # eficacia se miden respecto a este "no hacer nada".
        focos = [(f.x, f.z) for f in payload.focos]
        baseline = _simular_escenario(focos, [], payload.ticks, payload.intensidad)
        factores = _simular_escenario(
            focos, payload.firebreak_cells, payload.ticks, payload.intensidad)
        coste = pathfinding.instancia().coste_camino(payload.firebreak_cells)
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

    return evaluacion.puntuar(
        factores, baseline["area_quemada"], coste,
        len(payload.firebreak_cells), payload.ticks, _pesos_metrica(payload.pesos))


# Tope de ticks para la baseline de /resultado: el incendio real puede durar
# mucho (timer de 5 min); acotamos la re-simulación de la baseline para que el
# cálculo de la puntuación sea rápido.
_BASELINE_TICKS_MAX = 200


@app.post("/resultado")
def resultado_evaluacion(pesos: PesosMetricaPayload | None = None):
    """Puntúa el incendio REAL de la sesión: usa los factores acumulados en
    vivo (focos/cortafuegos/ticks de /ignite, /firebreak, /tick) y corre solo una
    baseline sin cortafuegos para normalizar el área. No re-simula el incendio."""
    fac = resultado.factores()
    if fac["ticks"] == 0:
        raise HTTPException(status_code=400, detail="no hay incendio que evaluar (0 ticks ardiendo)")
    cortafuegos = resultado.firebreak_cells()
    try:
        baseline = _simular_escenario(
            resultado.focos(), [], min(fac["ticks"], _BASELINE_TICKS_MAX), 1.0)
        coste = pathfinding.instancia().coste_camino(cortafuegos)
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

    return evaluacion.puntuar(
        fac, baseline["area_quemada"], coste,
        len(cortafuegos), fac["ticks"], _pesos_metrica(pesos))


@app.post("/viento")
def viento(payload: Viento):
    log.info("POST /viento (vx=%.2f, vz=%.2f)", payload.vx, payload.vz)
    try:
        motor.set_viento(payload.vx, payload.vz)
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    return {"status": "ok"}


@app.post("/humo_virtual")
def humo_virtual(payload: HumoVirtual):
    log.info("POST /humo_virtual activo=%s", payload.activo)
    try:
        motor.set_humo_virtual(payload.activo)
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    return {"status": "ok", "activo": payload.activo}


@app.delete("/firebreak")
def firebreak_undo(payload: FirebreakUndoPayload = Body(...)):
    # DELETE con cuerpo JSON: el cliente Godot envía el mismo formato que
    # POST pero sin `intensidad`. FastAPI requiere `Body(...)` explícito
    # porque DELETE con body no es totalmente estándar.
    log.info("DELETE /firebreak — %d celdas", len(payload.cells))
    try:
        n = motor.deshacer_firebreak(payload.cells)
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    return {"status": "ok", "undone": n}


@app.get("/status")
def status():
    # Estado de configuración del backend. Por ahora solo el modo de
    # física activo; Godot lo consulta para reflejar surface|volumetric en la
    # UI sin recompilar ni recordarlo por su lado. Si el motor no se ha
    # arrancado, devuelve "surface" (el default del binario).
    return {"physics_mode": motor.get_physics_mode()}


@app.get("/snapshot")
def snapshot():
    # Foto completa de celdas BURNING/SMOKE para que un cliente recién
    # conectado pueda renderizar el estado actual antes de empezar a
    # consumir diffs vía POST /tick.
    return {"cells": state.active_cells()}


@app.get("/fuel_map")
def fuel_map():
    """Mapa estático de fuel_coefficient por celda.

    Devuelve los bytes raw del mapa (1 byte por celda, valor en [0, 255]
    cuantizado desde [0.0, 1.0]) con `media_type=application/octet-stream`
    y las dimensiones en headers HTTP `X-Width` / `X-Height`. El cliente
    (Godot) construye una `Image` con `Image.create_from_data(W, H,
    false, FORMAT_R8, data)`. Sin dependencia de PIL ni codificación PNG.
    """
    try:
        d = motor.fuel_map()
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    return Response(
        content=d["data"],
        media_type="application/octet-stream",
        headers={
            "X-Width": str(d["width"]),
            "X-Height": str(d["height"]),
        },
    )


@app.get("/quadrants")
def quadrants():
    # Snapshot de la rejilla de cuadrantes y los ids actualmente activos
    # Diseñado como "debug elegante" para que el cliente
    # pinte la arquitectura del motor en pantalla. Si el motor aún no se
    # ha arrancado, devuelve shape (0,0) y activos vacío.
    try:
        return motor.quadrants()
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/stats")
def stats():
    # Desglose acumulado del coste por fase del tick (ns desde el último
    # reset). Sirve para profiling. Si el motor aún no se ha
    # arrancado, devuelve todos los campos a 0.
    try:
        return motor.stats()
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
