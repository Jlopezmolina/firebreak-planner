#pragma once

#include "cuadrante.h"

#include <algorithm>
#include <cmath>

// ─────────────────────────────────────────────────────────────────────────────
// FASE 1: DIVERGENCIA
//
// La divergencia mide cuánto fluido "se acumula" o "se escapa" en cada celda.
// Un fluido incompresible tiene divergencia cero: lo que entra debe salir.
//
// Calculamos la diferencia de velocidad entre los vecinos opuestos en cada eje:
//   div = (vx_derecha - vx_izquierda) + (vy_arriba - vy_abajo) + (vz_frente - vz_atras)
//
// La velocidad NO cambia durante el solver Jacobi, así que la divergencia
// es la misma en cada iteración. Aceptamos vel_grid explícito para poder
// leer la velocidad del grid original mientras Jacobi alterna sus buffers
// de presión.
// ─────────────────────────────────────────────────────────────────────────────
static float calcularDivergencia(const SubGrid& vel_grid, int x, int y, int z) {
    float vx_der = vel_grid.isValid(x+1, y, z) ? vel_grid.get(x+1, y, z).velocity.x : vel_grid.get(x, y, z).velocity.x;
    float vx_izq = vel_grid.isValid(x-1, y, z) ? vel_grid.get(x-1, y, z).velocity.x : vel_grid.get(x, y, z).velocity.x;
    float vy_arr = vel_grid.isValid(x, y+1, z) ? vel_grid.get(x, y+1, z).velocity.y : vel_grid.get(x, y, z).velocity.y;
    float vy_abj = vel_grid.isValid(x, y-1, z) ? vel_grid.get(x, y-1, z).velocity.y : vel_grid.get(x, y, z).velocity.y;
    float vz_frt = vel_grid.isValid(x, y, z+1) ? vel_grid.get(x, y, z+1).velocity.z : vel_grid.get(x, y, z).velocity.z;
    float vz_atr = vel_grid.isValid(x, y, z-1) ? vel_grid.get(x, y, z-1).velocity.z : vel_grid.get(x, y, z).velocity.z;

    return (vx_der - vx_izq) + (vy_arr - vy_abj) + (vz_frt - vz_atr);
}

// ─────────────────────────────────────────────────────────────────────────────
// FASE 3: CORRECCIÓN DE VELOCIDAD
//
// Una vez calculada la presión, la restamos al campo de velocidades.
// Esto elimina la parte "compresible" de la velocidad, garantizando
// que el fluido no se acumule ni se expanda.
// ─────────────────────────────────────────────────────────────────────────────
static void corregirVelocidad(SubGrid& g) {
    for (int z = 0; z < g.sizeZ; z++) {
        for (int y = 0; y < g.sizeY; y++) {
            for (int x = 0; x < g.sizeX; x++) {
                // Las celdas inertes (EMPTY, CORTAFUEGOS) no
                // reciben corrección de velocidad (queda a 0).
                if (es_inerte(g.get(x, y, z).state)) continue;
                float p_der = g.isValid(x+1, y, z) ? g.get(x+1, y, z).pressure : 0.0f;
                float p_izq = g.isValid(x-1, y, z) ? g.get(x-1, y, z).pressure : 0.0f;
                float p_arr = g.isValid(x, y+1, z) ? g.get(x, y+1, z).pressure : 0.0f;
                float p_abj = g.isValid(x, y-1, z) ? g.get(x, y-1, z).pressure : 0.0f;
                float p_frt = g.isValid(x, y, z+1) ? g.get(x, y, z+1).pressure : 0.0f;
                float p_atr = g.isValid(x, y, z-1) ? g.get(x, y, z-1).pressure : 0.0f;

                g.get(x, y, z).velocity.x -= (p_der - p_izq) / 2.0f;
                g.get(x, y, z).velocity.y -= (p_arr - p_abj) / 2.0f;
                g.get(x, y, z).velocity.z -= (p_frt - p_atr) / 2.0f;
            }
        }
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// FUNCIÓN PRINCIPAL: RESOLVER PRESIÓN — versión con buffers reutilizables
//
// Resuelve ∇²p = divergencia con Jacobi y corrige la velocidad de `g`
// in-place. Los buffers `buf_a`, `buf_b` y `div_buf` son provistos por
// el llamante (típicamente `Simulacion`).
//
// Jacobi alterna los dos buffers de presión con dos punteros — cero copias
// de SubGrid por iteración. Solo se lee/escribe el campo `pressure`.
//
// Parada temprana:
//   Durante el barrido de cada iteración trackeamos
//   max_diff = max_x |p_nuevo(x) - p_actual(x)|.
//   Si max_diff < epsilon, salimos antes del cap de `iteraciones`. El
//   coste por iter del check es ~3 % (un fabs/max por celda), así que
//   solo hace falta saltarse 1 iter para que ya compense.
//   El warm-start (buf_a inicializado con p del tick anterior) hace que
//   en la mayoría de ticks la convergencia llegue antes de 30.
//
// Divergencia precomputada:
//   La velocidad de `g` NO cambia durante Jacobi — solo se actualiza
//   en `corregirVelocidad` al final. Antes la divergencia se recomputaba
//   en cada iter, gastando ~6 lecturas de velocity por celda por iter
//   (~5.4 millones de lecturas redundantes por cuadrante por tick para
//   18 iters de avg). Ahora la calculamos UNA vez en `div_buf` antes del
//   bucle Jacobi. La iteración interna lee `div_buf[i]` linealmente —
//   mejor localidad de caché. Los valores resultantes son bit-idénticos
//   a la versión anterior.
//
// Devuelve el número de iteraciones realmente ejecutadas (≤ iteraciones).
// ─────────────────────────────────────────────────────────────────────────────
int resolverPresion(SubGrid& g, SubGrid& buf_a, SubGrid& buf_b,
                    std::vector<float>& div_buf,
                    int iteraciones = 30, float epsilon = 0.5f) {
    const std::size_t total = g.cells.size();
    if (div_buf.size() < total) div_buf.resize(total);

    // Inicializar el buffer "actual" con la presión de `g` (estado del tick
    // anterior). Solo el campo pressure: el resto no se lee dentro de Jacobi.
    // En el mismo barrido precomputamos la divergencia — los dos arrays se
    // recorren en orden (z, y, x) que es exactamente el orden lineal del
    // SubGrid, así que `i` incrementa monotónicamente y coincide con
    // SubGrid::index(x, y, z).
    {
        std::size_t i = 0;
        for (int z = 0; z < g.sizeZ; z++) {
            for (int y = 0; y < g.sizeY; y++) {
                for (int x = 0; x < g.sizeX; x++) {
                    // Inertes (EMPTY, CORTAFUEGOS) no participan:
                    // presión 0, divergencia 0. En VOLUMETRICO no hay inertes →
                    // rama nunca tomada.
                    if (es_inerte(g.cells[i].state)) {
                        buf_a.cells[i].pressure = 0.0f;
                        div_buf[i] = 0.0f;
                        ++i;
                        continue;
                    }
                    buf_a.cells[i].pressure = g.cells[i].pressure;
                    div_buf[i] = calcularDivergencia(g, x, y, z);
                    ++i;
                }
            }
        }
    }

    SubGrid* actual    = &buf_a;
    SubGrid* siguiente = &buf_b;

    int iters_hechas = 0;
    for (int iter = 0; iter < iteraciones; iter++) {
        float max_diff = 0.0f;
        std::size_t i = 0;
        for (int z = 0; z < g.sizeZ; z++) {
            for (int y = 0; y < g.sizeY; y++) {
                for (int x = 0; x < g.sizeX; x++) {
                    // Inertes (EMPTY, CORTAFUEGOS) se mantienen a
                    // presión 0 y fuera del residuo.
                    if (es_inerte(g.cells[i].state)) {
                        siguiente->cells[i].pressure = 0.0f;
                        ++i;
                        continue;
                    }
                    float p_der = actual->isValid(x+1, y, z) ? actual->get(x+1, y, z).pressure : 0.0f;
                    float p_izq = actual->isValid(x-1, y, z) ? actual->get(x-1, y, z).pressure : 0.0f;
                    float p_arr = actual->isValid(x, y+1, z) ? actual->get(x, y+1, z).pressure : 0.0f;
                    float p_abj = actual->isValid(x, y-1, z) ? actual->get(x, y-1, z).pressure : 0.0f;
                    float p_frt = actual->isValid(x, y, z+1) ? actual->get(x, y, z+1).pressure : 0.0f;
                    float p_atr = actual->isValid(x, y, z-1) ? actual->get(x, y, z-1).pressure : 0.0f;

                    float p_nuevo =
                        (p_der + p_izq + p_arr + p_abj + p_frt + p_atr - div_buf[i]) / 6.0f;
                    float p_viejo = actual->cells[i].pressure;
                    float diff = std::fabs(p_nuevo - p_viejo);
                    if (diff > max_diff) max_diff = diff;

                    siguiente->cells[i].pressure = p_nuevo;
                    ++i;
                }
            }
        }
        std::swap(actual, siguiente);
        ++iters_hechas;
        // Salimos si la actualización máxima cae bajo epsilon. Exigimos al
        // menos 1 iteración completa para no aceptar el initial guess sin
        // medir la divergencia del tick actual.
        if (iters_hechas >= 1 && max_diff < epsilon) break;
    }

    // Tras el swap final, `actual` apunta al buffer con la presión convergida.
    // Copiamos solo el campo pressure de vuelta a `g`.
    for (std::size_t i = 0; i < total; ++i) {
        g.cells[i].pressure = actual->cells[i].pressure;
    }

    corregirVelocidad(g);
    return iters_hechas;
}
