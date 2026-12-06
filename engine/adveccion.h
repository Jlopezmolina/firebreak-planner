#pragma once

#include "cuadrante.h"
#include <algorithm>

// ─────────────────────────────────────────────────────────────────────────────
// INTERPOLACIÓN TRILINEAL
//
// Dado un punto en coordenadas fraccionarias (ej. x=1.7, y=2.3, z=0.9),
// calcula el valor de un campo usando los 8 vértices del cubo que lo rodea.
// Es como hacer un promedio ponderado por cercanía en las tres dimensiones.
//
// `Campo` es template (no `std::function`) para que el compilador pueda
// inlinear el getter y vectorizar el bucle de advección.
// ─────────────────────────────────────────────────────────────────────────────
template<typename Campo>
static float interpolar(const SubGrid& g, float x, float y, float z, Campo campo) {
    // Mantener la posición dentro del grid
    x = std::max(0.0f, std::min(x, (float)(g.sizeX - 1)));
    y = std::max(0.0f, std::min(y, (float)(g.sizeY - 1)));
    z = std::max(0.0f, std::min(z, (float)(g.sizeZ - 1)));

    // Índices enteros de las dos celdas adyacentes en cada eje
    int x0 = (int)x;  int x1 = std::min(x0 + 1, g.sizeX - 1);
    int y0 = (int)y;  int y1 = std::min(y0 + 1, g.sizeY - 1);
    int z0 = (int)z;  int z1 = std::min(z0 + 1, g.sizeZ - 1);

    // Fracción dentro del cubo: cuánto nos alejamos de la celda base
    float fx = x - x0;
    float fy = y - y0;
    float fz = z - z0;

    // Valores en los 8 vértices del cubo
    float v000 = campo(g.get(x0, y0, z0));
    float v100 = campo(g.get(x1, y0, z0));
    float v010 = campo(g.get(x0, y1, z0));
    float v110 = campo(g.get(x1, y1, z0));
    float v001 = campo(g.get(x0, y0, z1));
    float v101 = campo(g.get(x1, y0, z1));
    float v011 = campo(g.get(x0, y1, z1));
    float v111 = campo(g.get(x1, y1, z1));

    // Interpolación trilineal: primero en x, luego en y, luego en z
    return v000*(1-fx)*(1-fy)*(1-fz)
         + v100* fx   *(1-fy)*(1-fz)
         + v010*(1-fx)* fy   *(1-fz)
         + v110* fx   * fy   *(1-fz)
         + v001*(1-fx)*(1-fy)* fz
         + v101* fx   *(1-fy)* fz
         + v011*(1-fx)* fy   * fz
         + v111* fx   * fy   * fz;
}

// ─────────────────────────────────────────────────────────────────────────────
// PASO SEMI-LAGRANGIANO
//
// Para cada celda, pregunta: ¿de dónde viene la partícula de fluido
// que llegará aquí en el siguiente tick?
//
// Respuesta: desde la posición (x - dt*vx, y - dt*vy, z - dt*vz).
// Interpolamos el valor del campo en ese punto de origen.
//
// vel_grid aporta la velocidad; field_grid aporta el campo escalar a
// interpolar. En MacCormack ambos coinciden en el paso 1, pero en el paso 2
// la velocidad sigue siendo la del grid original mientras el campo proviene
// del buffer "adelante" — separar ambas referencias evita tener que copiar
// `velocity` a los buffers.
// ─────────────────────────────────────────────────────────────────────────────
template<typename Campo>
static float semiLagrangiano(const SubGrid& vel_grid, const SubGrid& field_grid,
                              int x, int y, int z, float dt, Campo campo) {
    const Vec3& vel = vel_grid.get(x, y, z).velocity;

    float ox = x - dt * vel.x;
    float oy = y - dt * vel.y;
    float oz = z - dt * vel.z;

    return interpolar(field_grid, ox, oy, oz, campo);
}

// ─────────────────────────────────────────────────────────────────────────────
// ADVECCIÓN MacCORMACK — versión con buffers reutilizables
//
// Transporta temperatura, densidad y coordenada de reacción por el campo de
// velocidades de `g`. Usa tres pasos para obtener bordes nítidos:
//
//   1. Paso adelante:  estima el nuevo valor usando semi-Lagrangiano (dt > 0)
//   2. Paso atrás:     advecta ese resultado hacia atrás (dt < 0)
//   3. Corrección:     resultado = adelante + 0.5 * (original - atrás)
//
// Los buffers `buf_adelante` y `buf_atras` deben tener el mismo tamaño que
// `g` y son provistos por el llamante (típicamente `Simulacion`) — esta
// función NO aloca memoria. Solo se escriben los campos {temperature,
// density, reaction} en los buffers; el resto (velocity, etc.) puede contener
// basura del tick anterior, no se lee.
//
// El paso 3 escribe el resultado in-place sobre `g`: cada celda lee y escribe
// solo su propia posición, así que no hay aliasing entre iteraciones.
// ─────────────────────────────────────────────────────────────────────────────
void advectar(SubGrid& g, SubGrid& buf_adelante, SubGrid& buf_atras, float dt) {
    auto getTemp     = [](const Celda& c) { return c.temperature; };
    auto getDensity  = [](const Celda& c) { return c.density; };
    auto getReaction = [](const Celda& c) { return c.reaction; };

    // Paso 1: semi-Lagrangiano hacia adelante (vel y campo de `g`).
    for (int z = 0; z < g.sizeZ; z++) {
        for (int y = 0; y < g.sizeY; y++) {
            for (int x = 0; x < g.sizeX; x++) {
                Celda& dst = buf_adelante.get(x, y, z);
                // Las celdas inertes (EMPTY, CORTAFUEGOS) no
                // participan en el fluido: campo a 0, sin advectar. En
                // VOLUMETRICO no hay inertes → rama nunca tomada.
                if (es_inerte(g.get(x, y, z).state)) {
                    dst.temperature = dst.density = dst.reaction = 0.0f;
                    continue;
                }
                dst.temperature = semiLagrangiano(g, g, x, y, z,  dt, getTemp);
                dst.density     = semiLagrangiano(g, g, x, y, z,  dt, getDensity);
                dst.reaction    = semiLagrangiano(g, g, x, y, z,  dt, getReaction);
            }
        }
    }

    // Paso 2: semi-Lagrangiano hacia atrás. Velocidad de `g`, campo de
    // `buf_adelante` (que en MacCormack representa el estado tras el paso 1).
    for (int z = 0; z < g.sizeZ; z++) {
        for (int y = 0; y < g.sizeY; y++) {
            for (int x = 0; x < g.sizeX; x++) {
                Celda& dst = buf_atras.get(x, y, z);
                if (es_inerte(g.get(x, y, z).state)) {
                    dst.temperature = dst.density = dst.reaction = 0.0f;
                    continue;
                }
                dst.temperature = semiLagrangiano(g, buf_adelante, x, y, z, -dt, getTemp);
                dst.density     = semiLagrangiano(g, buf_adelante, x, y, z, -dt, getDensity);
                dst.reaction    = semiLagrangiano(g, buf_adelante, x, y, z, -dt, getReaction);
            }
        }
    }

    // Paso 3: corrección MacCormack escrita in-place sobre `g`.
    for (int z = 0; z < g.sizeZ; z++) {
        for (int y = 0; y < g.sizeY; y++) {
            for (int x = 0; x < g.sizeX; x++) {
                Celda& dst       = g.get(x, y, z);
                if (es_inerte(dst.state)) {
                    dst.temperature = dst.density = dst.reaction = 0.0f;
                    continue;
                }
                const Celda& adl = buf_adelante.get(x, y, z);
                const Celda& atr = buf_atras.get(x, y, z);

                const float t_orig = dst.temperature;
                const float d_orig = dst.density;
                const float r_orig = dst.reaction;

                dst.temperature = adl.temperature + 0.5f * (t_orig - atr.temperature);
                dst.density     = adl.density     + 0.5f * (d_orig - atr.density);
                dst.reaction    = adl.reaction    + 0.5f * (r_orig - atr.reaction);
            }
        }
    }
}
