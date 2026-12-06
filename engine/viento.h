#pragma once

#include "cuadrante.h"

// ─────────────────────────────────────────────────────────────────────────────
// FUERZA DE VIENTO HORIZONTAL
//
// Añade una aceleración horizontal uniforme al campo de velocidades. Modela
// un viento global que sopla en el plano del DEM.
//
// Convención CRÍTICA (ver docs/axis-conventions.md):
//
//   El Vec3 `viento` se interpreta con la convención INTERNA del motor:
//
//       viento.x  →  empuje en X mundo  →  velocity.x
//       viento.y  →  empuje en Z mundo  →  velocity.y   (¡no .z!)
//       viento.z  →  vertical  →  siempre 0 (no aplica)
//
//   `velocity.z` es vertical y la maneja exclusivamente `aplicarBuoyancy`.
//   Sumar viento horizontal a velocity.z empujaría humo verticalmente
//   en lugar de lateralmente — bug catastrófico. El swap a esta convención
//   se hace en `Simulacion::set_viento` antes de invocar esta función.
//
// `acoplamiento` controla qué tan rápido el aire local se ajusta al viento
// global. 1.0 → instantáneo; 0.1 → con inercia. Empezar con 0.1 y validar.
//
// Filtro por estado: sólo se aplica a gases (AIR, BURNING, SMOKE). El viento
// no tiene sentido físico sobre celdas FUEL (combustible sólido).
// ─────────────────────────────────────────────────────────────────────────────
void aplicarViento(SubGrid& g, const Vec3& viento, float dt,
                   float acoplamiento = 0.1f) {
    const float ax = viento.x * dt * acoplamiento;
    const float ay = viento.y * dt * acoplamiento;

    for (int z = 0; z < g.sizeZ; z++) {
        for (int y = 0; y < g.sizeY; y++) {
            for (int x = 0; x < g.sizeX; x++) {
                Celda& c = g.get(x, y, z);
                if (c.state == EstadoCelda::FUEL) continue;  // sólo gases

                c.velocity.x += ax;
                c.velocity.y += ay;
                // c.velocity.z (vertical) NO se toca: exclusivo de buoyancy.
            }
        }
    }
}
