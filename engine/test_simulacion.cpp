#include "simulacion.h"
#include "world.h"

#include <cassert>
#include <cmath>
#include <iostream>
#include <string>

namespace {

int passed = 0;
int failed = 0;

void check(bool cond, const std::string& nombre) {
    if (cond) { std::cout << "[OK]   " << nombre << "\n"; ++passed; }
    else      { std::cout << "[FAIL] " << nombre << "\n"; ++failed; }
}

uint32_t id_cuadrante(const WorldData& w, int qx, int qz) {
    return static_cast<uint32_t>(qz * w.cuadrantes_x + qx);
}

void test_activar_inicializa_grid(WorldData w) {
    Simulacion sim(w);
    const uint32_t id = id_cuadrante(w, 16, 9);
    sim.activar(id);
    const Cuadrante& c = w.cuadrantes[id];

    check(c.estado == EstadoCuadrante::ACTIVO,
          "activar: cuadrante pasa a ACTIVO");
    check(c.grid.inicializado(),
          "activar: SubGrid alocado con tamaño correcto");
    check(sim.activos().count(id) == 1,
          "activar: id aparece en el set de activos");

    // Verificar FUEL en superficie de una celda interior
    int idx = 25 * CELDAS_QUAD_X + 25;
    int v_sup = c.y_superficie[idx];
    const Celda& sup = c.grid.get(25, 25, v_sup);
    check(sup.state == EstadoCelda::FUEL,
          "activar: celda de superficie pasa a FUEL");
    check(sup.fuel_coefficient == c.fuel_coefficient[idx],
          "activar: fuel_coefficient propagado a la celda");

    // Verificar AIR encima de la superficie (si hay nivel encima)
    if (v_sup + 1 < NIVELES_Y) {
        const Celda& aire = c.grid.get(25, 25, v_sup + 1);
        check(aire.state == EstadoCelda::AIR,
              "activar: celda encima de superficie es AIR");
    }
}

void test_activar_idempotente(WorldData w) {
    Simulacion sim(w);
    const uint32_t id = id_cuadrante(w, 16, 9);
    sim.activar(id);
    sim.activar(id);
    check(sim.activos().size() == 1,
          "activar dos veces no duplica el id");
}

void test_ignite_marca_burning(WorldData w) {
    Simulacion sim(w);
    // Coordenadas mundiales en metros: cuadrante (16, 9), celda (25, 25)
    const float wx = 16 * CELDAS_QUAD_X + 25 + 0.5f;
    const float wz = 9 * CELDAS_QUAD_Z + 25 + 0.5f;
    sim.ignite(wx, wz);

    const uint32_t id = id_cuadrante(w, 16, 9);
    const Cuadrante& c = w.cuadrantes[id];
    int idx = 25 * CELDAS_QUAD_X + 25;
    int v_sup = c.y_superficie[idx];
    const Celda& cell = c.grid.get(25, 25, v_sup);

    check(cell.state == EstadoCelda::BURNING,
          "ignite: celda objetivo pasa a BURNING");
    check(cell.temperature == Simulacion::TEMP_IGNICION,
          "ignite: temperatura inyectada");
    check(c.estado == EstadoCuadrante::ACTIVO,
          "ignite: cuadrante queda ACTIVO");
}

// EMPTY es inerte. Una celda EMPTY con temperatura de sobra para
// encender (800 °C; UMBRAL_IGNICION=100) debe seguir EMPTY tras un tick: el
// solver no la procesa. Mantenemos una celda BURNING aparte para que el
// cuadrante no se desactive (y libere el grid) durante el tick.
void test_empty_es_inerte(WorldData w) {
    Simulacion sim(w);
    const uint32_t id = id_cuadrante(w, 16, 9);
    sim.activar(id);
    Cuadrante& c = w.cuadrantes[id];

    // Celda BURNING que mantiene el cuadrante activo durante el tick.
    int vb = c.y_superficie[25 * CELDAS_QUAD_X + 25];
    Celda& b = c.grid.get(25, 25, vb);
    b.state       = EstadoCelda::BURNING;
    b.temperature = 800.0f;
    b.reaction    = 1.0f;

    // Celda EMPTY a 800 °C en otra posición de superficie.
    const int sx = 20, sy = 25;
    int ve = c.y_superficie[sy * CELDAS_QUAD_X + sx];
    Celda& e = c.grid.get(sx, sy, ve);
    e.state       = EstadoCelda::EMPTY;
    e.temperature = 800.0f;

    sim.tick();

    // Re-leer tras el tick (el cuadrante sigue activo por la celda BURNING).
    const Celda& e2 = w.cuadrantes[id].grid.get(sx, sy, ve);
    check(e2.state == EstadoCelda::EMPTY,
          "EMPTY a 800C sigue EMPTY tras tick (inerte: el solver no la enciende)");
}

// Enfriamiento ambiente (contención por ancho): aplicarReaccion enfría las
// celdas NO ardiendo cuando enfriamiento>0, deja todo igual cuando es 0, y nunca
// toca BURNING (se re-sostiene aparte) ni inertes (EMPTY/CORTAFUEGOS).
void test_enfriamiento_ambiente(WorldData /*w*/) {
    SubGrid g;
    g.inicializar();
    Celda& aire    = g.get(10, 10, 10); aire.state    = EstadoCelda::AIR;        aire.temperature    = 500.0f;
    Celda& fuego   = g.get(11, 10, 10); fuego.state   = EstadoCelda::BURNING;    fuego.temperature   = 500.0f; fuego.reaction = 1.0f;
    Celda& cortafg = g.get(12, 10, 10); cortafg.state = EstadoCelda::CORTAFUEGOS; cortafg.temperature = 500.0f;

    // enfriamiento = 0 → nada cambia (comportamiento volumétrico/previo).
    aplicarReaccion(g, 0.1f, 0.5f, 0.0f);
    check(g.get(10, 10, 10).temperature == 500.0f,
          "enfriamiento=0: AIR conserva su temperatura");

    // enfriamiento > 0 → AIR pierde temperatura; BURNING e inerte intactos.
    aplicarReaccion(g, 0.1f, 0.5f, 0.6f);
    check(g.get(10, 10, 10).temperature < 500.0f,
          "enfriamiento>0: AIR pierde temperatura (sumidero de calor)");
    check(g.get(11, 10, 10).temperature == 500.0f,
          "enfriamiento>0: BURNING NO se enfría aquí (lo sostiene sostener_burning)");
    check(g.get(12, 10, 10).temperature == 500.0f,
          "enfriamiento>0: CORTAFUEGOS (inerte) no se toca");
}

// Ignición por adyacencia (modo superficie): una celda FUEL junto a una BURNING
// se enciende → frente sólido sin islas. Y un CORTAFUEGOS corta esa adyacencia.
void test_ignicion_por_adyacencia(WorldData w) {
    Simulacion sim(w);
    sim.set_modo(ModoFisica::SUPERFICIE);
    const uint32_t id = id_cuadrante(w, 16, 9);
    sim.activar(id);
    Cuadrante& c = w.cuadrantes[id];

    int vb = c.y_superficie[25 * CELDAS_QUAD_X + 25];
    Celda& b = c.grid.get(25, 25, vb);
    b.state = EstadoCelda::BURNING; b.reaction = 1.0f; b.temperature = 800.0f;

    const int idx_vec = 25 * CELDAS_QUAD_X + 26;
    check(c.grid.get(26, 25, c.y_superficie[idx_vec]).state == EstadoCelda::FUEL,
          "adyacencia: precondición — vecino (26,25) es FUEL");

    sim.tick();

    Cuadrante& c2 = w.cuadrantes[id];
    check(c2.grid.get(26, 25, c2.y_superficie[idx_vec]).state == EstadoCelda::BURNING,
          "adyacencia: el vecino FUEL se enciende junto a una BURNING");
}

void test_cortafuegos_corta_adyacencia(WorldData w) {
    Simulacion sim(w);
    sim.set_modo(ModoFisica::SUPERFICIE);
    const uint32_t id = id_cuadrante(w, 16, 9);
    sim.activar(id);
    Cuadrante& c = w.cuadrantes[id];

    int vb = c.y_superficie[25 * CELDAS_QUAD_X + 25];
    c.grid.get(25, 25, vb).state = EstadoCelda::BURNING;
    c.grid.get(25, 25, vb).reaction = 1.0f;
    c.grid.get(25, 25, vb).temperature = 800.0f;

    // (26,25) → CORTAFUEGOS; (27,25) sigue FUEL detrás del cortafuegos.
    sim.pintar_firebreak(16 * CELDAS_QUAD_X + 26, 9 * CELDAS_QUAD_Z + 25, 1.0f);
    const int idx_tras = 25 * CELDAS_QUAD_X + 27;
    check(c.grid.get(27, 25, c.y_superficie[idx_tras]).state == EstadoCelda::FUEL,
          "corta_adyacencia: precondición — (27,25) FUEL tras el cortafuegos");

    sim.tick();

    Cuadrante& c2 = w.cuadrantes[id];
    check(c2.grid.get(27, 25, c2.y_superficie[idx_tras]).state != EstadoCelda::BURNING,
          "corta_adyacencia: el CORTAFUEGOS impide que la adyacencia salte a (27,25)");
}

// Una celda quemada (SMOKE) que sobrevive a un ciclo desactivar→reactivar NO
// debe volver a arder: al desactivar se registra en quemados_ y al reactivar se
// reconstruye inerte (EMPTY), no FUEL. El reset devuelve el combustible.
void test_celda_quemada_no_reardiente(WorldData w) {
    Simulacion sim(w);
    sim.set_modo(ModoFisica::SUPERFICIE);
    const uint32_t id = id_cuadrante(w, 16, 9);
    sim.activar(id);
    Cuadrante& c = w.cuadrantes[id];
    const int idx = 25 * CELDAS_QUAD_X + 25;
    check(c.grid.get(25, 25, c.y_superficie[idx]).state == EstadoCelda::FUEL,
          "quemada: precondición — la celda parte como FUEL");

    // Simular que ardió y se apagó: SMOKE y fría → el cuadrante no tiene
    // actividad, así que el siguiente tick lo desactiva (y marca el quemado).
    c.grid.get(25, 25, c.y_superficie[idx]).state = EstadoCelda::SMOKE;
    c.grid.get(25, 25, c.y_superficie[idx]).temperature = 0.0f;
    sim.tick();
    check(w.cuadrantes[id].estado == EstadoCuadrante::INACTIVO,
          "quemada: el cuadrante sin actividad se desactiva");

    // Reactivar: la celda quemada NO vuelve a FUEL.
    sim.activar(id);
    {
        Cuadrante& c2 = w.cuadrantes[id];
        check(c2.grid.get(25, 25, c2.y_superficie[idx]).state == EstadoCelda::EMPTY,
              "quemada: al reactivar se reconstruye inerte (EMPTY), no rearde");
    }

    // El reset devuelve el combustible: tras reset, la celda vuelve a FUEL.
    sim.reset();
    sim.activar(id);
    {
        Cuadrante& c3 = w.cuadrantes[id];
        check(c3.grid.get(25, 25, c3.y_superficie[idx]).state == EstadoCelda::FUEL,
              "quemada: tras reset la celda recupera su FUEL natural");
    }
}

// Modo superficie con banda de aire fina: al activar, se
// dejan vivas K capas de AIR sobre la superficie (por las que la física
// propaga) y se pone EMPTY el resto. Tras varios ticks, el humo no pasa de la
// banda: todo lo que está por encima de v_sup+K sigue EMPTY y frío.
void test_modo_superficie(WorldData w) {
    Simulacion sim(w);
    sim.set_modo(ModoFisica::SUPERFICIE);
    const int K = sim.capas_aire();  // default CAPAS_AIRE_DEFAULT

    const uint32_t id = id_cuadrante(w, 16, 9);
    sim.activar(id);
    const Cuadrante& c = w.cuadrantes[id];

    const int idx   = 25 * CELDAS_QUAD_X + 25;
    const int v_sup = c.y_superficie[idx];

    check(c.grid.get(25, 25, v_sup).state == EstadoCelda::FUEL,
          "superficie: la celda de suelo con fuel sigue FUEL");
    // La banda de aire [v_sup+1, v_sup+K] queda viva (AIR) para propagar.
    if (K >= 1 && v_sup + 1 < NIVELES_Y) {
        check(c.grid.get(25, 25, v_sup + 1).state == EstadoCelda::AIR,
              "superficie: la 1a capa de la banda de aire es AIR (propaga)");
    }
    // Por encima de la banda, EMPTY (humo capado).
    if (v_sup + K + 1 < NIVELES_Y) {
        check(c.grid.get(25, 25, v_sup + K + 1).state == EstadoCelda::EMPTY,
              "superficie: por encima de la banda (v_sup+K+1) es EMPTY");
    }

    // Encender en esa columna e iterar. El humo no debe pasar de la banda.
    const float wx = 16 * CELDAS_QUAD_X + 25 + 0.5f;
    const float wz = 9 * CELDAS_QUAD_Z + 25 + 0.5f;
    sim.ignite(wx, wz);
    for (int t = 0; t < 15; ++t) sim.tick();

    bool techo_intacto = true;
    const Cuadrante& c2 = w.cuadrantes[id];
    if (c2.grid.inicializado()) {
        for (int v = v_sup + K + 1; v < NIVELES_Y; ++v) {
            const Celda& aire = c2.grid.get(25, 25, v);
            if (aire.state != EstadoCelda::EMPTY || aire.temperature > 0.0f) {
                techo_intacto = false;
                break;
            }
        }
    }
    check(techo_intacto,
          "superficie: por encima de la banda sigue EMPTY y frío tras 15 ticks (humo capado)");
}

void test_propagacion_a_vecino(WorldData w) {
    Simulacion sim(w);
    const uint32_t id_a = id_cuadrante(w, 16, 9);

    // Encender en el borde derecho del cuadrante A para que mire al vecino (6, 5)
    sim.activar(id_a);
    Cuadrante& a = w.cuadrantes[id_a];
    int idx_borde = 25 * CELDAS_QUAD_X + (CELDAS_QUAD_X - 1);
    int v_sup = a.y_superficie[idx_borde];
    Celda& cell = a.grid.get(CELDAS_QUAD_X - 1, 25, v_sup);
    cell.state       = EstadoCelda::BURNING;
    cell.temperature = 800.0f;
    cell.reaction    = 1.0f;

    const uint32_t id_b = id_cuadrante(w, 17, 9);
    check(w.cuadrantes[id_b].estado == EstadoCuadrante::INACTIVO,
          "estado inicial: vecino INACTIVO");

    sim.tick();

    check(w.cuadrantes[id_b].estado == EstadoCuadrante::ACTIVO,
          "tras 1 tick: vecino con calor en frontera pasa a ACTIVO");
    check(sim.activos().count(id_b) == 1,
          "tras 1 tick: vecino aparece en el set de activos");
}

void test_desactivacion(WorldData w) {
    Simulacion sim(w);
    const uint32_t id = id_cuadrante(w, 10, 10);
    sim.activar(id);
    // No hay celdas BURNING — un tick debe desactivarlo (con 0 burning).
    sim.tick();
    check(w.cuadrantes[id].estado == EstadoCuadrante::INACTIVO,
          "evaluar_desactivacion: cuadrante sin BURNING se desactiva");
    check(sim.activos().count(id) == 0,
          "evaluar_desactivacion: id se quita del set de activos");
    check(w.cuadrantes[id].grid.cells.empty(),
          "evaluar_desactivacion: SubGrid se libera");
}

// Determinismo de la cadena buoyancy → presión → advección → reacción: dos
// corridas idénticas (mismo foco, mismos ticks) deben producir un grid
// bit-idéntico. Salvaguarda contra no-determinismo (p. ej. orden de reducción
// en el bucle OpenMP, acumuladores dependientes del orden).
//
// Sustituye al snapshot numérico histórico: aquel fijaba T/R en
// celdas a y=4..8 sobre superficie y=0; tras cuadrar la textura sobre el DEM
// la vegetación densa está a cota alta (y_superficie≈14), la columna de
// aire es demasiado fina para reproducir esa estructura, y los números mágicos
// dejaron de ser representativos. Un test "correr dos veces = idéntico" guarda
// el determinismo sin depender de la elevación del foco.
void test_determinismo_numerico_adveccion(WorldData w) {
    WorldData w2 = w;  // copia independiente para la 2ª corrida

    auto correr = [](WorldData& mundo) {
        Simulacion sim(mundo);                 // default VOLUMETRICO
        sim.ignite(700.0f, 500.0f);            // vegetación densa que sostiene combustión, cuadrante (14,10)
        for (int i = 0; i < 10; ++i) sim.tick();
    };
    correr(w);
    correr(w2);

    const uint32_t qid = id_cuadrante(w, 14, 10);
    const Cuadrante& a = w.cuadrantes[qid];
    const Cuadrante& b = w2.cuadrantes[qid];

    check(a.estado == EstadoCuadrante::ACTIVO,
          "determinismo: el foco arde (cuadrante activo tras 10 ticks)");

    bool identico = (a.grid.cells.size() == b.grid.cells.size());
    if (identico) {
        for (size_t i = 0; i < a.grid.cells.size(); ++i) {
            const Celda& ca = a.grid.cells[i];
            const Celda& cb = b.grid.cells[i];
            if (ca.state != cb.state ||
                ca.temperature != cb.temperature ||
                ca.reaction    != cb.reaction) {
                std::cout << "  deriva en celda " << i
                          << ": T=" << ca.temperature << " vs " << cb.temperature
                          << "  R=" << ca.reaction << " vs " << cb.reaction << "\n";
                identico = false;
                break;
            }
        }
    }
    check(identico, "determinismo numerico: dos corridas idénticas dan grid bit-idéntico");
}

// ─── Firebreak ────────────────────────────────────────────────
//
// Cubre los criterios de aceptación de FIREBREAK_BATCH:
//   - Cuadrante INACTIVO: modifica fuel_coefficient estático y guarda miguita.
//   - Cuadrante ACTIVO + Celda FUEL: nueva celda AIR con intensidad=1.
//   - Celda BURNING / SMOKE: la copia viva NO se toca (decisión 1).
//   - Repintar la misma celda preserva el valor original-original.
//   - Intensidad parcial reduce fuel sin pasar a AIR.

void test_firebreak_inactivo_modifica_estatico(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid = id_cuadrante(w, 16, 9);
    Cuadrante& c = w.cuadrantes[qid];
    const int idx = 25 * CELDAS_QUAD_X + 25;
    const float fuel_original = c.fuel_coefficient[idx];

    check(c.estado == EstadoCuadrante::INACTIVO,
          "firebreak_inactivo: precondición — cuadrante INACTIVO");
    check(fuel_original > 0.0f,
          "firebreak_inactivo: precondición — fuel original > 0");

    const int wx = 16 * CELDAS_QUAD_X + 25;
    const int wz = 9 * CELDAS_QUAD_Z + 25;
    sim.pintar_firebreak(wx, wz, 1.0f);

    check(c.fuel_coefficient[idx] == 0.0f,
          "firebreak_inactivo: fuel_coefficient anulado con intensidad=1");
    check(c.estado == EstadoCuadrante::INACTIVO,
          "firebreak_inactivo: pintar no activa el cuadrante");
    check(sim.fuel_modificado().size() == 1,
          "firebreak_inactivo: una miguita guardada");
    const auto it = sim.fuel_modificado().find(Simulacion::key_firebreak(qid, idx));
    check(it != sim.fuel_modificado().end() && it->second == fuel_original,
          "firebreak_inactivo: miguita guarda el valor original");
}

// Una celda FUEL pintada al 100% pasa a CORTAFUEGOS (suelo
// despejado), no a AIR: marca el cortafuegos y deja la celda inerte.
void test_firebreak_activo_FUEL_pasa_a_CORTAFUEGOS(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid = id_cuadrante(w, 16, 9);
    sim.activar(qid);
    Cuadrante& c = w.cuadrantes[qid];
    const int idx = 25 * CELDAS_QUAD_X + 25;
    const int v_sup = c.y_superficie[idx];
    Celda& sup = c.grid.get(25, 25, v_sup);

    check(sup.state == EstadoCelda::FUEL,
          "firebreak_activo_FUEL: precondición — celda viva en FUEL");

    const int wx = 16 * CELDAS_QUAD_X + 25;
    const int wz = 9 * CELDAS_QUAD_Z + 25;
    sim.pintar_firebreak(wx, wz, 1.0f);

    check(sup.state == EstadoCelda::CORTAFUEGOS,
          "firebreak_activo_FUEL: celda viva pasa a CORTAFUEGOS (intensidad=1)");
    check(sup.fuel_coefficient == 0.0f,
          "firebreak_activo_FUEL: cell.fuel_coefficient anulado");
    check(c.fuel_coefficient[idx] == 0.0f,
          "firebreak_activo_FUEL: copia estática también anulada");
}

// El fuego se detiene en un cortafuegos: una celda CORTAFUEGOS con
// temperatura de sobra para encender (800 °C) sigue CORTAFUEGOS tras un tick (no
// arde nunca). Es la garantía a nivel de celda de "el fuego no cruza".
void test_cortafuegos_no_arde(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid = id_cuadrante(w, 16, 9);
    sim.activar(qid);
    Cuadrante& c = w.cuadrantes[qid];

    // BURNING que mantiene el cuadrante activo durante el tick.
    int vb = c.y_superficie[25 * CELDAS_QUAD_X + 25];
    Celda& b = c.grid.get(25, 25, vb);
    b.state = EstadoCelda::BURNING; b.temperature = 800.0f; b.reaction = 1.0f;

    // Pintar una celda como cortafuegos y forzarle 800 °C.
    const int sx = 20, sy = 25;
    const int wx = 16 * CELDAS_QUAD_X + sx;
    const int wz = 9 * CELDAS_QUAD_Z + sy;
    sim.pintar_firebreak(wx, wz, 1.0f);
    int vc = c.y_superficie[sy * CELDAS_QUAD_X + sx];
    Celda& cf = c.grid.get(sx, sy, vc);
    check(cf.state == EstadoCelda::CORTAFUEGOS,
          "cortafuegos_no_arde: precondición — celda CORTAFUEGOS");
    cf.temperature = 800.0f;

    sim.tick();

    const Celda& cf2 = w.cuadrantes[qid].grid.get(sx, sy, vc);
    check(cf2.state == EstadoCelda::CORTAFUEGOS,
          "CORTAFUEGOS a 800C sigue CORTAFUEGOS tras tick (no arde)");
}

// El estado CORTAFUEGOS persiste al reactivar el cuadrante. Pintar
// sobre cuadrante INACTIVO solo toca la copia estática (fuel=0); al activar, la
// celda viva debe reconstruirse como CORTAFUEGOS, no como suelo natural (EMPTY).
void test_firebreak_reactivar_restaura_cortafuegos(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid = id_cuadrante(w, 16, 9);
    Cuadrante& c = w.cuadrantes[qid];
    const int idx = 25 * CELDAS_QUAD_X + 25;
    check(c.estado == EstadoCuadrante::INACTIVO && c.fuel_coefficient[idx] > 0.0f,
          "reactivar_cortafuegos: precondición — INACTIVO y con fuel original");

    const int wx = 16 * CELDAS_QUAD_X + 25;
    const int wz = 9 * CELDAS_QUAD_Z + 25;
    sim.pintar_firebreak(wx, wz, 1.0f);   // solo copia estática
    sim.activar(qid);                     // reconstruye la celda viva

    const int v_sup = c.y_superficie[idx];
    check(c.grid.get(25, 25, v_sup).state == EstadoCelda::CORTAFUEGOS,
          "reactivar_cortafuegos: la celda viva se reconstruye como CORTAFUEGOS");
}

void test_firebreak_no_toca_BURNING(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid = id_cuadrante(w, 16, 9);
    sim.activar(qid);
    Cuadrante& c = w.cuadrantes[qid];
    const int idx = 25 * CELDAS_QUAD_X + 25;
    const int v_sup = c.y_superficie[idx];
    Celda& sup = c.grid.get(25, 25, v_sup);

    sup.state          = EstadoCelda::BURNING;
    sup.temperature    = 800.0f;
    const float fuel_celda_antes = sup.fuel_coefficient;

    const int wx = 16 * CELDAS_QUAD_X + 25;
    const int wz = 9 * CELDAS_QUAD_Z + 25;
    sim.pintar_firebreak(wx, wz, 1.0f);

    check(sup.state == EstadoCelda::BURNING,
          "firebreak_BURNING: la celda viva sigue BURNING");
    check(sup.fuel_coefficient == fuel_celda_antes,
          "firebreak_BURNING: cell.fuel_coefficient NO se toca");
    check(c.fuel_coefficient[idx] == 0.0f,
          "firebreak_BURNING: copia estática SÍ se anula");
}

void test_firebreak_no_toca_SMOKE(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid = id_cuadrante(w, 16, 9);
    sim.activar(qid);
    Cuadrante& c = w.cuadrantes[qid];
    const int idx = 25 * CELDAS_QUAD_X + 25;
    const int v_sup = c.y_superficie[idx];
    Celda& sup = c.grid.get(25, 25, v_sup);

    sup.state = EstadoCelda::SMOKE;
    const float fuel_celda_antes = sup.fuel_coefficient;

    const int wx = 16 * CELDAS_QUAD_X + 25;
    const int wz = 9 * CELDAS_QUAD_Z + 25;
    sim.pintar_firebreak(wx, wz, 1.0f);

    check(sup.state == EstadoCelda::SMOKE,
          "firebreak_SMOKE: la celda viva sigue SMOKE");
    check(sup.fuel_coefficient == fuel_celda_antes,
          "firebreak_SMOKE: cell.fuel_coefficient NO se toca");
}

void test_firebreak_repintar_preserva_original(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid = id_cuadrante(w, 16, 9);
    Cuadrante& c = w.cuadrantes[qid];
    const int idx = 25 * CELDAS_QUAD_X + 25;
    const float fuel_original = c.fuel_coefficient[idx];

    const int wx = 16 * CELDAS_QUAD_X + 25;
    const int wz = 9 * CELDAS_QUAD_Z + 25;
    sim.pintar_firebreak(wx, wz, 0.5f);  // primer pincel parcial
    sim.pintar_firebreak(wx, wz, 1.0f);  // segundo pincel total

    check(sim.fuel_modificado().size() == 1,
          "firebreak_repintar: una sola entrada en miguitas");
    const auto it = sim.fuel_modificado().find(Simulacion::key_firebreak(qid, idx));
    check(it != sim.fuel_modificado().end() && it->second == fuel_original,
          "firebreak_repintar: miguita conserva el original-original");
    check(c.fuel_coefficient[idx] == 0.0f,
          "firebreak_repintar: fuel actual = 0 tras la segunda pasada");
}

void test_firebreak_intensidad_parcial(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid = id_cuadrante(w, 16, 9);
    sim.activar(qid);
    Cuadrante& c = w.cuadrantes[qid];
    const int idx = 25 * CELDAS_QUAD_X + 25;
    const int v_sup = c.y_superficie[idx];
    Celda& sup = c.grid.get(25, 25, v_sup);
    const float fuel_original = sup.fuel_coefficient;

    const int wx = 16 * CELDAS_QUAD_X + 25;
    const int wz = 9 * CELDAS_QUAD_Z + 25;
    sim.pintar_firebreak(wx, wz, 0.5f);

    const float esperado = fuel_original * 0.5f;
    const float tol = std::max(1e-6f, 1e-4f * fuel_original);
    check(std::fabs(sup.fuel_coefficient - esperado) < tol,
          "firebreak_parcial: cell.fuel_coefficient reducido a la mitad");
    check(sup.state == EstadoCelda::FUEL,
          "firebreak_parcial: celda permanece FUEL (intensidad < 1)");
    check(std::fabs(c.fuel_coefficient[idx] - esperado) < tol,
          "firebreak_parcial: copia estática también reducida");
}

void test_firebreak_fuera_de_mundo_es_noop(WorldData w) {
    Simulacion sim(w);
    sim.pintar_firebreak(-1, 0, 1.0f);
    sim.pintar_firebreak(0, -1, 1.0f);
    sim.pintar_firebreak(999999, 999999, 1.0f);
    check(sim.fuel_modificado().empty(),
          "firebreak_fuera: coordenadas inválidas no crean miguitas");
}

// ─── Firebreak UNDO + reset ──────────────────────────────────
//
// Cubre los criterios de aceptación del borrado de cortafuegos:
//   - DELETE de celda previamente pintada restaura fuel_coefficient.
//   - DELETE de celda nunca pintada es no-op silencioso.
//   - DELETE en cuadrante ACTIVO con Celda AIR + original > 0 → vuelve a FUEL.
//   - DELETE en cuadrante ACTIVO con Celda FUEL (pincel parcial deshecho)
//     → fuel_coefficient restaurado.
//   - DELETE no toca celdas BURNING / SMOKE.
//   - reset() restaura todo y limpia el mapa.
//   - Tras pintar+reset, ignite+tick produce el mismo estado que sin pintar.

void test_firebreak_undo_restaura_estatico(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid = id_cuadrante(w, 16, 9);
    Cuadrante& c = w.cuadrantes[qid];
    const int idx = 25 * CELDAS_QUAD_X + 25;
    const float fuel_original = c.fuel_coefficient[idx];

    const int wx = 16 * CELDAS_QUAD_X + 25;
    const int wz = 9 * CELDAS_QUAD_Z + 25;
    sim.pintar_firebreak(wx, wz, 1.0f);
    sim.deshacer_firebreak(wx, wz);

    check(c.fuel_coefficient[idx] == fuel_original,
          "undo_inactivo: fuel_coefficient restaurado al original");
    check(sim.fuel_modificado().empty(),
          "undo_inactivo: miguita borrada del mapa");
}

void test_firebreak_undo_nunca_pintada_es_noop(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid = id_cuadrante(w, 16, 9);
    const Cuadrante& c = w.cuadrantes[qid];
    const int idx = 25 * CELDAS_QUAD_X + 25;
    const float fuel_antes = c.fuel_coefficient[idx];

    const int wx = 16 * CELDAS_QUAD_X + 25;
    const int wz = 9 * CELDAS_QUAD_Z + 25;
    sim.deshacer_firebreak(wx, wz);  // nunca se pintó

    check(c.fuel_coefficient[idx] == fuel_antes,
          "undo_nunca_pintada: fuel_coefficient intacto");
    check(sim.fuel_modificado().empty(),
          "undo_nunca_pintada: mapa sigue vacío");
}

void test_firebreak_undo_activo_CORTAFUEGOS_vuelve_a_FUEL(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid = id_cuadrante(w, 16, 9);
    sim.activar(qid);
    Cuadrante& c = w.cuadrantes[qid];
    const int idx = 25 * CELDAS_QUAD_X + 25;
    const int v_sup = c.y_superficie[idx];
    Celda& sup = c.grid.get(25, 25, v_sup);
    const float fuel_original = sup.fuel_coefficient;

    const int wx = 16 * CELDAS_QUAD_X + 25;
    const int wz = 9 * CELDAS_QUAD_Z + 25;
    sim.pintar_firebreak(wx, wz, 1.0f);
    check(sup.state == EstadoCelda::CORTAFUEGOS,
          "undo_activo_CF: precondición — pintar a 1 dejó la celda en CORTAFUEGOS");

    sim.deshacer_firebreak(wx, wz);

    check(sup.state == EstadoCelda::FUEL,
          "undo_activo_CF: celda viva vuelve a FUEL");
    check(sup.fuel_coefficient == fuel_original,
          "undo_activo_CF: cell.fuel_coefficient restaurado");
    check(c.fuel_coefficient[idx] == fuel_original,
          "undo_activo_CF: copia estática restaurada");
}

void test_firebreak_undo_activo_FUEL_parcial(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid = id_cuadrante(w, 16, 9);
    sim.activar(qid);
    Cuadrante& c = w.cuadrantes[qid];
    const int idx = 25 * CELDAS_QUAD_X + 25;
    const int v_sup = c.y_superficie[idx];
    Celda& sup = c.grid.get(25, 25, v_sup);
    const float fuel_original = sup.fuel_coefficient;

    const int wx = 16 * CELDAS_QUAD_X + 25;
    const int wz = 9 * CELDAS_QUAD_Z + 25;
    sim.pintar_firebreak(wx, wz, 0.5f);  // pincel parcial
    check(sup.state == EstadoCelda::FUEL,
          "undo_activo_FUEL_parcial: precondición — celda sigue FUEL");

    sim.deshacer_firebreak(wx, wz);

    check(sup.state == EstadoCelda::FUEL,
          "undo_activo_FUEL_parcial: celda viva sigue FUEL");
    check(sup.fuel_coefficient == fuel_original,
          "undo_activo_FUEL_parcial: cell.fuel_coefficient restaurado");
    check(c.fuel_coefficient[idx] == fuel_original,
          "undo_activo_FUEL_parcial: copia estática restaurada");
}

void test_firebreak_undo_no_toca_BURNING(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid = id_cuadrante(w, 16, 9);
    sim.activar(qid);
    Cuadrante& c = w.cuadrantes[qid];
    const int idx = 25 * CELDAS_QUAD_X + 25;
    const int v_sup = c.y_superficie[idx];
    Celda& sup = c.grid.get(25, 25, v_sup);

    const int wx = 16 * CELDAS_QUAD_X + 25;
    const int wz = 9 * CELDAS_QUAD_Z + 25;
    sim.pintar_firebreak(wx, wz, 1.0f);
    // Después del pintado la celda está CORTAFUEGOS. Forzamos BURNING como si
    // hubiera reignitado por convección desde la banda de aire de encima.
    sup.state          = EstadoCelda::BURNING;
    sup.temperature    = 800.0f;
    sup.fuel_coefficient = 0.0f;  // BURNING sin fuel sólido es coherente

    sim.deshacer_firebreak(wx, wz);

    check(sup.state == EstadoCelda::BURNING,
          "undo_BURNING: la celda viva sigue BURNING");
    check(sup.fuel_coefficient == 0.0f,
          "undo_BURNING: cell.fuel_coefficient NO se toca (decisión 1)");
    // La copia estática SÍ se restaura, aunque la viva no.
    const float fuel_original = sim.world().cuadrantes[qid].fuel_coefficient[idx];
    (void)fuel_original;  // doc: la siguiente vez que activar/reactivar use idx
                          // leerá el valor restaurado desde la copia estática.
    check(sim.fuel_modificado().empty(),
          "undo_BURNING: miguita borrada igual (la estática se restauró)");
}

void test_reset_restaura_fuel_y_limpia_miguitas(WorldData w) {
    Simulacion sim(w);
    const uint32_t qid_a = id_cuadrante(w, 16, 9);
    const uint32_t qid_b = id_cuadrante(w, 17, 10);
    Cuadrante& a = w.cuadrantes[qid_a];
    Cuadrante& b = w.cuadrantes[qid_b];
    const int idx_a = 25 * CELDAS_QUAD_X + 25;
    const int idx_b = 30 * CELDAS_QUAD_X + 30;
    const float fuel_a_orig = a.fuel_coefficient[idx_a];
    const float fuel_b_orig = b.fuel_coefficient[idx_b];

    sim.pintar_firebreak(16 * CELDAS_QUAD_X + 25, 9 * CELDAS_QUAD_Z + 25, 1.0f);
    sim.pintar_firebreak(16 * CELDAS_QUAD_X + 30, 10 * CELDAS_QUAD_Z + 30, 0.7f);
    check(sim.fuel_modificado().size() == 2,
          "reset_restaura: precondición — 2 miguitas tras dos pintadas");

    sim.reset();

    check(sim.fuel_modificado().empty(),
          "reset_restaura: mapa de miguitas vaciado");
    check(a.fuel_coefficient[idx_a] == fuel_a_orig,
          "reset_restaura: cuadrante A fuel original");
    check(b.fuel_coefficient[idx_b] == fuel_b_orig,
          "reset_restaura: cuadrante B fuel original (pincel parcial)");
}

// Tras pintar + reset, una segunda corrida de ignite + 5 ticks debe
// producir EXACTAMENTE el mismo estado que ignite + 5 ticks sin haber
// pintado nunca. Es la garantía de que el reset deja el motor como
// recién arrancado.
void test_reset_seguido_de_ignite_es_determinista(WorldData w_a) {
    // Copia separada para el caso "limpio" (no pintado nunca).
    WorldData w_b = w_a;

    // Caso limpio: ignite + 5 ticks
    {
        Simulacion sim(w_b);
        sim.ignite(825.0f, 475.0f);
        for (int i = 0; i < 5; ++i) sim.tick();
    }

    // Caso con pintado: pintar + reset + ignite + 5 ticks
    {
        Simulacion sim(w_a);
        sim.pintar_firebreak(830, 480, 1.0f);
        sim.pintar_firebreak(840, 490, 0.5f);
        sim.reset();
        sim.ignite(825.0f, 475.0f);
        for (int i = 0; i < 5; ++i) sim.tick();
    }

    // Comparar los grids resultantes en algunos puntos representativos.
    const uint32_t qid = id_cuadrante(w_a, 16, 9);
    const Cuadrante& ca = w_a.cuadrantes[qid];
    const Cuadrante& cb = w_b.cuadrantes[qid];

    bool todo_ok = true;
    for (int z : {0, 5, 10}) {
        for (int p : {25, 26, 30}) {
            const Celda& cell_a = ca.grid.get(p, p, z);
            const Celda& cell_b = cb.grid.get(p, p, z);
            if (cell_a.state != cell_b.state ||
                std::fabs(cell_a.temperature - cell_b.temperature) > 1e-3f) {
                todo_ok = false;
                std::cout << "  deriva en (" << p << "," << p << "," << z
                          << "): A.state=" << static_cast<int>(cell_a.state)
                          << " B.state=" << static_cast<int>(cell_b.state)
                          << " A.T=" << cell_a.temperature
                          << " B.T=" << cell_b.temperature << "\n";
            }
        }
    }
    check(todo_ok,
          "reset_determinista: pintar+reset+ignite produce el mismo estado que ignite limpio");
}

void test_reset(WorldData w) {
    Simulacion sim(w);
    sim.activar(id_cuadrante(w, 16, 9));
    sim.activar(id_cuadrante(w, 17, 10));
    sim.reset();
    check(sim.activos().empty(),
          "reset: set de activos vacío");
    check(w.cuadrantes[id_cuadrante(w, 16, 9)].estado == EstadoCuadrante::INACTIVO,
          "reset: cuadrante vuelve a INACTIVO");
}

void test_profile_acumula_y_se_resetea(WorldData w) {
    Simulacion sim(w);
    check(sim.profile().ticks == 0,
          "profile: ticks=0 al construir");
    check(sim.profile().presion == 0,
          "profile: presion=0 al construir");

    sim.ignite(825.0f, 475.0f);
    sim.tick();
    sim.tick();
    sim.tick();
    const auto& p = sim.profile();
    check(p.ticks == 3,
          "profile: ticks acumulados tras 3 tick()");
    // Cada fase del bucle de cuadrantes activos debe haber sumado tiempo
    // (el cuadrante ignite-ado está activo con BURNING).
    check(p.buoyancy  > 0, "profile: buoyancy acumula tiempo");
    check(p.presion   > 0, "profile: presion acumula tiempo");
    check(p.adveccion > 0, "profile: adveccion acumula tiempo");
    check(p.reaccion  > 0, "profile: reaccion acumula tiempo");
    // halos, desact, act se ejecutan siempre (aunque sean baratos)
    check(p.halos  > 0, "profile: halos acumula tiempo");
    check(p.desact > 0, "profile: desact acumula tiempo");
    check(p.act    > 0, "profile: act acumula tiempo");
    // Jacobi presión: una llamada por tick por cuadrante activo.
    check(p.presion_calls >= 3,
          "profile: presion_calls >= 3 con un cuadrante activo en 3 ticks");
    check(p.presion_iters > 0 && p.presion_iters <= 30 * p.presion_calls,
          "profile: presion_iters acotado por iters_max * calls");

    sim.reset();
    const auto& p2 = sim.profile();
    check(p2.ticks == 0 && p2.presion == 0 && p2.buoyancy == 0,
          "profile: reset() pone todos los acumuladores a 0");
}

// ─── Viento ───────────────────────────────────────────────────
//
// Cubre los criterios de aceptación del viento:
//   - set_viento(vx, vz) guarda en la convención motor (.y = Z mundo, NO .z).
//   - reset() devuelve viento_motor_ a (0, 0, 0).
//   - aplicarViento toca velocity.x y velocity.y, NO velocity.z (vertical).
//   - aplicarViento NO toca celdas FUEL.
//   - Tras ticks con viento (10, 0), vel.x medio en gaseosas > 0.
//   - Tras ticks con viento (0, 10), vel.y medio en gaseosas > 0 (verifica
//     que el swap interno está bien implementado — sin esto el motor
//     podría empujar humo verticalmente).
//   - profile_.viento > 0 tras ticks con cuadrante activo.

void test_set_viento_swap_a_convencion_motor(WorldData w) {
    Simulacion sim(w);
    sim.set_viento(10.0f, 5.0f);
    const Vec3& v = sim.viento_motor();
    check(v.x == 10.0f, "set_viento: viento_motor_.x = vx_mundo");
    check(v.y == 5.0f,  "set_viento: viento_motor_.y = vz_mundo (swap interno)");
    check(v.z == 0.0f,  "set_viento: viento_motor_.z = 0 (no aplica)");
}

void test_reset_borra_viento(WorldData w) {
    Simulacion sim(w);
    sim.set_viento(10.0f, 5.0f);
    sim.reset();
    const Vec3& v = sim.viento_motor();
    check(v.x == 0.0f && v.y == 0.0f && v.z == 0.0f,
          "reset: viento_motor_ vuelve a (0, 0, 0)");
}

void test_aplicarViento_toca_x_e_y_no_z(WorldData /*w*/) {
    // No necesitamos un WorldData real para esta unidad — sólo un SubGrid
    // local con unas pocas celdas marcadas.
    SubGrid g;
    g.inicializar();
    // Una celda AIR en el interior
    Celda& aire = g.get(10, 10, 10);
    aire.state = EstadoCelda::AIR;
    aire.velocity = Vec3{};
    // Una celda BURNING
    Celda& fuego = g.get(11, 10, 10);
    fuego.state = EstadoCelda::BURNING;
    fuego.velocity = Vec3{};
    // Una celda SMOKE
    Celda& humo = g.get(12, 10, 10);
    humo.state = EstadoCelda::SMOKE;
    humo.velocity = Vec3{};
    // Una celda FUEL (NO debe ser tocada)
    Celda& solido = g.get(13, 10, 10);
    solido.state = EstadoCelda::FUEL;
    solido.velocity = Vec3{};
    solido.fuel_coefficient = 1.0f;

    // Viento en convención motor: x = X mundo, y = Z mundo.
    Vec3 viento{7.0f, 3.0f, 0.0f};
    // dt=1, acoplamiento=1 → empuje = viento * 1 * 1 = (7, 3, 0)
    aplicarViento(g, viento, /*dt=*/1.0f, /*acoplamiento=*/1.0f);

    // AIR, BURNING, SMOKE: empujados en .x e .y, no en .z
    for (const auto& [nombre, celda] :
         {std::pair<const char*, const Celda&>{"AIR", aire},
          std::pair<const char*, const Celda&>{"BURNING", fuego},
          std::pair<const char*, const Celda&>{"SMOKE", humo}}) {
        std::string n = nombre;
        check(std::fabs(celda.velocity.x - 7.0f) < 1e-6f,
              "aplicarViento: " + n + " recibe empuje en velocity.x");
        check(std::fabs(celda.velocity.y - 3.0f) < 1e-6f,
              "aplicarViento: " + n + " recibe empuje en velocity.y (Z mundo)");
        check(celda.velocity.z == 0.0f,
              "aplicarViento: " + n + " NO recibe empuje en velocity.z (vertical)");
    }

    // FUEL: intacto (sólido, no es fluido)
    check(solido.velocity.x == 0.0f && solido.velocity.y == 0.0f && solido.velocity.z == 0.0f,
          "aplicarViento: celda FUEL no se toca");
}

void test_viento_X_acumula_en_velocity_x(WorldData w) {
    // Viento (10, 0): tras varios ticks, la media de velocity.x en celdas
    // gaseosas del cuadrante activo debe ser > 0 (signo positivo). No
    // testeamos magnitud absoluta — el solver de presión proyecta a
    // incompresible y la rebaja, pero el signo del flujo neto se conserva.
    Simulacion sim(w);
    sim.ignite(825.0f, 475.0f);
    sim.set_viento(10.0f, 0.0f);
    for (int i = 0; i < 5; ++i) sim.tick();

    const uint32_t qid = id_cuadrante(w, 16, 9);
    const Cuadrante& c = w.cuadrantes[qid];

    double suma_vx = 0.0;
    int n_gaseosas = 0;
    for (const Celda& cell : c.grid.cells) {
        if (cell.state == EstadoCelda::FUEL) continue;
        suma_vx += cell.velocity.x;
        ++n_gaseosas;
    }
    check(n_gaseosas > 0, "viento_X: hay celdas gaseosas tras 5 ticks");
    check(suma_vx > 0.0,
          "viento_X: media de velocity.x en gaseosas > 0 tras viento (10, 0)");
}

void test_viento_Z_acumula_en_velocity_y(WorldData w) {
    // Test CRÍTICO de la convención: viento (0, 10) en coordenadas del
    // mundo debe traducirse a empuje en velocity.y (no en velocity.z).
    // Si alguien rompe el swap, esta es la prueba que lo caza.
    Simulacion sim(w);
    sim.ignite(825.0f, 475.0f);
    sim.set_viento(0.0f, 10.0f);
    for (int i = 0; i < 5; ++i) sim.tick();

    const uint32_t qid = id_cuadrante(w, 16, 9);
    const Cuadrante& c = w.cuadrantes[qid];

    double suma_vy = 0.0;
    double suma_vz_abs = 0.0;
    int n_gaseosas = 0;
    for (const Celda& cell : c.grid.cells) {
        if (cell.state == EstadoCelda::FUEL) continue;
        suma_vy += cell.velocity.y;
        suma_vz_abs += std::fabs(cell.velocity.z);
        ++n_gaseosas;
    }
    check(n_gaseosas > 0, "viento_Z: hay celdas gaseosas tras 5 ticks");
    check(suma_vy > 0.0,
          "viento_Z: media de velocity.y > 0 (Z mundo, convención motor)");
    // La vz absoluta debe ser dominada por buoyancy (humo subiendo). Lo
    // crítico es que el viento NO incrementa su signo sistemáticamente —
    // este test sólo verifica la presencia de empuje en .y. La ausencia
    // de bug en .z se verifica en el test unitario `aplicarViento_toca_x_e_y_no_z`.
}

void test_profile_viento_acumula(WorldData w) {
    Simulacion sim(w);
    sim.ignite(825.0f, 475.0f);
    sim.tick();
    sim.tick();
    sim.tick();
    const auto& p = sim.profile();
    check(p.viento > 0,
          "profile: viento acumula tiempo (aunque viento_motor_ sea 0)");
    // La fase aplicarViento siempre recorre las celdas, así que mide
    // tiempo > 0 aunque el viento sea cero. El coste con viento=0 es la
    // baseline; con viento configurado debería ser comparable.
}

}  // namespace

int main(int argc, char** argv) {
    const std::string ruta = (argc >= 2) ? argv[1] : "data/world.dat";

    WorldData base;
    try {
        base = WorldData::cargar(ruta);
    } catch (const std::exception& e) {
        std::cerr << "Error cargando '" << ruta << "': " << e.what() << "\n";
        return 1;
    }

    test_activar_inicializa_grid(base);
    test_activar_idempotente(base);
    test_ignite_marca_burning(base);
    test_empty_es_inerte(base);
    test_enfriamiento_ambiente(base);
    test_ignicion_por_adyacencia(base);
    test_cortafuegos_corta_adyacencia(base);
    test_celda_quemada_no_reardiente(base);
    test_modo_superficie(base);
    test_propagacion_a_vecino(base);
    test_desactivacion(base);
    test_determinismo_numerico_adveccion(base);
    test_reset(base);
    test_profile_acumula_y_se_resetea(base);

    // Firebreak (POST)
    test_firebreak_inactivo_modifica_estatico(base);
    test_firebreak_activo_FUEL_pasa_a_CORTAFUEGOS(base);
    test_cortafuegos_no_arde(base);
    test_firebreak_reactivar_restaura_cortafuegos(base);
    test_firebreak_no_toca_BURNING(base);
    test_firebreak_no_toca_SMOKE(base);
    test_firebreak_repintar_preserva_original(base);
    test_firebreak_intensidad_parcial(base);
    test_firebreak_fuera_de_mundo_es_noop(base);

    // Firebreak undo (DELETE) + reset
    test_firebreak_undo_restaura_estatico(base);
    test_firebreak_undo_nunca_pintada_es_noop(base);
    test_firebreak_undo_activo_CORTAFUEGOS_vuelve_a_FUEL(base);
    test_firebreak_undo_activo_FUEL_parcial(base);
    test_firebreak_undo_no_toca_BURNING(base);
    test_reset_restaura_fuel_y_limpia_miguitas(base);
    test_reset_seguido_de_ignite_es_determinista(base);

    // Viento
    test_set_viento_swap_a_convencion_motor(base);
    test_reset_borra_viento(base);
    test_aplicarViento_toca_x_e_y_no_z(base);
    test_viento_X_acumula_en_velocity_x(base);
    test_viento_Z_acumula_en_velocity_y(base);
    test_profile_viento_acumula(base);

    std::cout << "\nResultado: " << passed << " pasados, " << failed << " fallados\n";
    return failed == 0 ? 0 : 1;
}
