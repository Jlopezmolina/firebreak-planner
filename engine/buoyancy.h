#pragma once

#include "cuadrante.h"

// ─────────────────────────────────────────────────────────────────────────────
// FUERZA DE FLOTABILIDAD (BUOYANCY)
//
// El humo caliente sube porque es menos denso que el aire frío que lo rodea.
// Esta función añade esa fuerza vertical a cada celda del grid.
//
// Ecuación (Nvidia):
//   f_buoy = (A * temperature - B * density) * z
//
// Donde z es el eje vertical (velocity.z en nuestro sistema).
//
// Parámetros A y B:
//   A — cuánto empuja hacia arriba la temperatura (más A = sube más rápido)
//   B — cuánto frena el peso del humo denso    (más B = el humo pesado baja más)
//
// Valores típicos de partida: A = 0.1, B = 0.5
// ─────────────────────────────────────────────────────────────────────────────
void aplicarBuoyancy(SubGrid& g, float A = 0.1f, float B = 0.5f) {
    for (int z = 0; z < g.sizeZ; z++) {
        for (int y = 0; y < g.sizeY; y++) {
            for (int x = 0; x < g.sizeX; x++) {
                Celda& c = g.get(x, y, z);

                // Buoyancy solo aplica a gases (fuego y humo), no a combustible sólido
                if (c.state != EstadoCelda::BURNING && c.state != EstadoCelda::SMOKE) continue;

                float fuerza = A * c.temperature - B * c.density;

                c.velocity.z += fuerza;
            }
        }
    }
}
