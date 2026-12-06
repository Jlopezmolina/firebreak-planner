#pragma once

#include "cuadrante.h"
#include <algorithm>

// ─────────────────────────────────────────────────────────────────────────────
// COORDENADA DE REACCIÓN (CICLO DE VIDA DEL FUEGO)
//
// Cada celda ardiendo tiene un campo reaction Y ∈ [0, 1]:
//   Y = 1  →  recién encendida, combustible completo
//   Y = 0  →  combustible agotado, el fuego se apaga
//
// La ecuación del artículo de Nvidia es:
//   ∂Y/∂t = -k
//
// Es decir: Y disminuye k unidades por segundo.
// El término de transporte (u·∇)Y ya lo gestiona la advección (issue #3).
//
// Cuando Y llega a 0, la celda pasa de BURNING a SMOKE.
//
// Parámetro k:
//   k alto  → el fuego dura poco (combustible fino, como matorral)
//   k bajo  → el fuego dura más  (combustible denso, como troncos)
// ─────────────────────────────────────────────────────────────────────────────
// Umbral de temperatura para que una celda FUEL encienda
static constexpr float UMBRAL_IGNICION = 100.0f;

// `enfriamiento` (#cortafuegos-contención): tasa de enfriamiento ambiente por
// segundo aplicada a las celdas NO ardiendo. Da al calor un sumidero: sin él, la
// temperatura advectada se acumula sin pérdidas y el frente acaba cruzando
// cualquier hueco (el cortafuegos nunca contiene). Con él, el calor decae con la
// distancia → la contención depende del ANCHO del cortafuegos. Solo se usa en
// modo superficie (en volumétrico se pasa 0 → comportamiento idéntico al previo,
// preserva la demo y el test de determinismo).
void aplicarReaccion(SubGrid& g, float k, float dt, float enfriamiento) {
    for (int z = 0; z < g.sizeZ; z++) {
        for (int y = 0; y < g.sizeY; y++) {
            for (int x = 0; x < g.sizeX; x++) {
                Celda& c = g.get(x, y, z);

                // FUEL → BURNING cuando recibe calor suficiente de vecinos
                if (c.state == EstadoCelda::FUEL && c.temperature > UMBRAL_IGNICION) {
                    c.state    = EstadoCelda::BURNING;
                    c.reaction = 1.0f;
                    continue;
                }

                if (c.state != EstadoCelda::BURNING) {
                    // Enfriamiento ambiente de las celdas no ardiendo (AIR, FUEL
                    // sin prender, SMOKE). Las inertes (EMPTY/CORTAFUEGOS) ya
                    // están a 0 y no se tocan. Las BURNING se re-sostienen a
                    // TEMP_IGNICION después (sostener_burning), así que no se
                    // enfrían aquí.
                    if (enfriamiento > 0.0f && !es_inerte(c.state)) {
                        c.temperature -= c.temperature * enfriamiento * dt;
                        if (c.temperature < 0.0f) c.temperature = 0.0f;
                    }
                    continue;
                }

                // Consumir combustible (escalado por el coeficiente del material)
                c.reaction -= k * dt * c.fuel_coefficient;

                // Cuando el combustible se agota, la celda pasa a humo
                if (c.reaction <= 0.0f) {
                    c.reaction = 0.0f;
                    c.state    = EstadoCelda::SMOKE;
                }
            }
        }
    }
}
