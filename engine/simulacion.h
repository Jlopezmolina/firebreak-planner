#pragma once

#include "adveccion.h"
#include "buoyancy.h"
#include "presion.h"
#include "reaccion.h"
#include "viento.h"
#include "world.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <set>
#include <unordered_map>
#include <vector>

#include <omp.h>

// Simulacion — orquesta el bucle de cuadrantes activos.
//
// Ciclo de un tick:
//   1. Para cada cuadrante ACTIVO: buoyancy → presión → advección → reacción.
//   2. propagar_halos(): intercambia bordes entre cuadrantes adyacentes activos.
//   3. evaluar_activacion(): activa cuadrantes vecinos cuyo borde recibe calor
//      por encima del umbral.
//   4. evaluar_desactivacion(): desactiva cuadrantes sin actividad.
// Modo de física del motor. Decide cuánto del solver volumétrico se
// aplica:
//   VOLUMETRICO — comportamiento histórico íntegro: fuego y humo viven en toda
//                 la columna de aire (advección/presión/buoyancy sobre las
//                 NIVELES_Y capas). Material de demostración técnica.
//   SUPERFICIE  — la simulación se confina a la primera capa (el suelo). Al
//                 activar un cuadrante el aire pasa a EMPTY y las fases de
//                 fluido se saltan EMPTY, así el fuego no sube ni genera columna
//                 de humo y el motor no gasta cómputo en el aire. Es el modo del
//                 producto (el binario lo fija en main.cpp). El default de la
//                 CLASE es VOLUMETRICO para no alterar los tests de física
//                 existentes, que construyen Simulacion directamente.
enum class ModoFisica { VOLUMETRICO, SUPERFICIE };

class Simulacion {
public:
    static constexpr float UMBRAL_ACTIVACION  = 100.0f;  // °C en celda de borde
    static constexpr float TEMP_IGNICION      = 800.0f;  // °C inyectados al encender
    static constexpr float K_REACCION_DEFAULT = 0.1f;
    // Tasa de enfriamiento ambiente por segundo en modo superficie. Da al calor
    // un sumidero para que su alcance sea finito → la contención del cortafuegos
    // depende del ancho. Calibrable (set_enfriamiento) y afinable a ojo en Godot.
    // Solo aplica en SUPERFICIE; en VOLUMETRICO se pasa 0 (demo intacta).
    static constexpr float ENFRIAMIENTO_SUPERFICIE = 0.6f;
    static constexpr float DT_DEFAULT         = 0.5f;

    // Capas de aire vivas sobre la superficie en modo SUPERFICIE.
    // K>=1 da a la física (buoyancy/presión/advección) una lámina por la que
    // propagar el fuego lateralmente; K acota la altura de la columna de humo.
    // Calibrado a K=1: en el DEM real propaga igual que K=3 (frente ~430×480 m
    // a 150 ticks) a menos de la mitad de coste — capas extra solo añaden humo.
    // Tuneable en runtime con SURFACE_LAYERS para calibración.
    static constexpr int   CAPAS_AIRE_DEFAULT = 1;

    // Parámetros del solver de presión. Cambiar estos
    // valores rompe el snapshot de `test_determinismo_numerico_adveccion`
    // — está calibrado a (ITERS=30, EPSILON=0.5f). El snapshot es la
    // salvaguarda explícita: si se toca un parámetro y la propagación se
    // mueve más allá de la tolerancia (0.1 %), el test avisa y hay que
    // decidir si es el cambio físico esperado (y re-snapshotar) o un bug.
    static constexpr int   ITERS_PRESION_MAX = 30;
    static constexpr float EPSILON_PRESION   = 0.5f;

    // Acumuladores de tiempo por fase (nanosegundos), agregados desde el
    // último reset(). Útiles para profiling. Coste por sample
    // (~50 ns con steady_clock) << coste de cada fase, por eso siempre on.
    //
    // presion_iters / presion_calls = nº medio de iteraciones Jacobi que
    // realmente se han ejecutado por llamada a resolverPresion (,
    // parada temprana). Comparable contra el cap configurado.
    struct Profile {
        uint64_t ticks         = 0;
        uint64_t viento        = 0;   //
        uint64_t buoyancy      = 0;
        uint64_t presion       = 0;
        uint64_t adveccion     = 0;
        uint64_t reaccion      = 0;
        uint64_t sostener      = 0;
        uint64_t halos         = 0;
        uint64_t desact        = 0;
        uint64_t act           = 0;
        uint64_t presion_iters = 0;
        uint64_t presion_calls = 0;
    };
    const Profile& profile() const { return profile_; }

    // Modo de física. Cambiar de modo solo afecta a los cuadrantes que
    // se activen DESPUÉS del cambio (los ya activos conservan su grid). En la
    // práctica la API hace PHYSICS_MODE + RESET para aplicarlo en limpio.
    void set_modo(ModoFisica m) { modo_ = m; }
    ModoFisica modo() const { return modo_; }

    // Nº de capas de aire vivas sobre la superficie (modo SUPERFICIE).
    // Solo afecta a cuadrantes activados DESPUÉS del cambio. K<0 se clampa a 0.
    void set_capas_aire(int k) { capas_aire_ = k < 0 ? 0 : k; }
    int capas_aire() const { return capas_aire_; }

    // Enfriamiento ambiente (modo superficie). Tunable para calibrar la distancia
    // de contención del cortafuegos. <0 se clampa a 0 (sin enfriamiento).
    void set_enfriamiento(float e) { enfriamiento_ = e < 0.0f ? 0.0f : e; }
    float enfriamiento() const { return enfriamiento_; }

    explicit Simulacion(WorldData& w) : world_(w) {
        // Paralelización del bucle de cuadrantes con OpenMP:
        // los buffers de advección y presión se replican por hilo, porque
        // cada cuadrante activo los reusa simultáneamente desde un hilo
        // distinto. Aquí los inicializamos para 1 hilo (la mayoría de
        // tests integrados solo activan un cuadrante); si en el primer
        // tick `omp_get_max_threads()` es mayor, `asegurar_buffers_por_hilo`
        // expande las cuatro colecciones lazy.
        bufs_adveccion_adelante_.resize(1);
        bufs_adveccion_atras_.resize(1);
        bufs_presion_a_.resize(1);
        bufs_presion_b_.resize(1);
        bufs_divergencia_.resize(1);
        bufs_adveccion_adelante_[0].inicializar();
        bufs_adveccion_atras_[0].inicializar();
        bufs_presion_a_[0].inicializar();
        bufs_presion_b_[0].inicializar();
        bufs_divergencia_[0].assign(SubGrid::total, 0.0f);
    }

    // Enciende la celda de superficie correspondiente a coordenadas mundiales
    // (en metros). Activa el cuadrante si aún no lo estaba.
    void ignite(float wx, float wz) {
        const int qx = static_cast<int>(wx) / CELDAS_QUAD_X;
        const int qz = static_cast<int>(wz) / CELDAS_QUAD_Z;
        if (qx < 0 || qx >= world_.cuadrantes_x ||
            qz < 0 || qz >= world_.cuadrantes_z) return;

        const uint32_t id = static_cast<uint32_t>(qz * world_.cuadrantes_x + qx);
        activar(id);

        const int cx = static_cast<int>(wx) - qx * CELDAS_QUAD_X;
        const int cz = static_cast<int>(wz) - qz * CELDAS_QUAD_Z;
        Cuadrante& c = world_.cuadrantes[id];
        const int v_sup = c.y_superficie[cz * CELDAS_QUAD_X + cx];

        Celda& cell = c.grid.get(cx, cz, v_sup);
        cell.state       = EstadoCelda::BURNING;
        cell.temperature = TEMP_IGNICION;
        cell.reaction    = 1.0f;
    }

    void tick(float dt = DT_DEFAULT, float k = K_REACCION_DEFAULT) {
        using clock = std::chrono::steady_clock;
        auto ns_desde = [](clock::time_point t0) -> uint64_t {
            return static_cast<uint64_t>(
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    clock::now() - t0).count());
        };

        // Paralelización del bucle de cuadrantes activos:
        //
        //   1. Copia indexable: `std::set<uint32_t> activos_` no se puede
        //      repartir directamente entre hilos porque su iterador no es
        //      random-access. Lo volcamos en un `std::vector<uint32_t>`
        //      una vez por tick.
        //
        //   2. Buffers replicados por hilo: cada cuadrante activo necesita
        //      escribir en `buf_presion_*` y `buf_adveccion_*`. Si los
        //      compartiéramos, dos hilos sobreescribirían las mismas
        //      celdas. La sustitución por `std::vector<SubGrid>` permite
        //      indexar con `omp_get_thread_num()` y aislar cada hilo.
        //
        //   3. Acumulación atómica del Profile: cada cuadrante suma sus
        //      ns por fase a contadores compartidos. `#pragma omp atomic
        //      update` evita la carrera. El coste atómico por cuadrante
        //      (~7 adds) es despreciable frente a las decenas de ms de
        //      cómputo físico.
        //
        //   4. Halos / activación / desactivación NO se paralelizan: leen
        //      y escriben estado compartido entre cuadrantes. Quedan tras
        //      la barrera implícita del `parallel for`.
        //
        // Determinismo: cada cuadrante solo lee y escribe SU propio grid
        // y SU buffer-de-hilo. No hay cross-talk entre cuadrantes durante
        // el bucle, así que el orden de ejecución es irrelevante para los
        // valores resultantes — la simulación es bit a bit determinista
        // independientemente del número de hilos.

        std::vector<uint32_t> activos_v(activos_.begin(), activos_.end());
        asegurar_buffers_por_hilo();

        const std::ptrdiff_t n = static_cast<std::ptrdiff_t>(activos_v.size());

        // schedule(dynamic, 1): el coste por cuadrante es variable (Jacobi
        // termina antes en cuadrantes lejos del frente, más tarde en el
        // foco activo). Dynamic balancea sobre la marcha; el chunk=1 da
        // grano fino sin amortizar mucho la sincronización porque las
        // pickups son ~1 µs frente a los 5-50 ms por cuadrante.
        #pragma omp parallel for schedule(dynamic, 1)
        for (std::ptrdiff_t idx = 0; idx < n; ++idx) {
            const int tid = omp_get_thread_num();
            Cuadrante& c = world_.cuadrantes[activos_v[idx]];

            // El viento se aplica ANTES que la buoyancy para
            // que la fuerza horizontal entre en el balance que la presión
            // proyectará a flujo incompresible. Cuando viento_motor_ es
            // (0, 0, 0) el efecto es nulo (sumar 0 no cambia el campo) y
            // el coste se reduce a recorrer las celdas — el test del
            // snapshot determinista verifica que sin viento la cadena es
            // bit-idéntica al baseline.
            auto t0 = clock::now();
            aplicarViento(c.grid, viento_motor_, dt);
            const uint64_t ns_v = ns_desde(t0);

            t0 = clock::now();
            aplicarBuoyancy(c.grid);
            const uint64_t ns_b = ns_desde(t0);

            t0 = clock::now();
            int iters = resolverPresion(c.grid,
                                        bufs_presion_a_[tid],
                                        bufs_presion_b_[tid],
                                        bufs_divergencia_[tid],
                                        ITERS_PRESION_MAX,
                                        EPSILON_PRESION);
            const uint64_t ns_p = ns_desde(t0);

            t0 = clock::now();
            advectar(c.grid,
                     bufs_adveccion_adelante_[tid],
                     bufs_adveccion_atras_[tid],
                     dt);
            const uint64_t ns_a = ns_desde(t0);

            t0 = clock::now();
            // Enfriamiento solo en superficie; en volumétrico 0 (demo y
            // determinismo intactos).
            aplicarReaccion(c.grid, k, dt,
                            modo_ == ModoFisica::SUPERFICIE ? enfriamiento_ : 0.0f);
            // Ignición por adyacencia (solo superficie): garantiza un frente
            // sólido sobre combustible contiguo (sin islas/mosaico). El fluido
            // sobre la banda K=1 era irregular; esto rellena. No cruza huecos
            // (CORTAFUEGOS no es FUEL) → la contención por ancho la sigue
            // gobernando la banda + enfriamiento.
            if (modo_ == ModoFisica::SUPERFICIE) propagar_adyacencia(c);
            const uint64_t ns_r = ns_desde(t0);

            t0 = clock::now();
            sostener_burning(c.grid);
            const uint64_t ns_s = ns_desde(t0);

            #pragma omp atomic update
            profile_.viento        += ns_v;
            #pragma omp atomic update
            profile_.buoyancy      += ns_b;
            #pragma omp atomic update
            profile_.presion       += ns_p;
            #pragma omp atomic update
            profile_.adveccion     += ns_a;
            #pragma omp atomic update
            profile_.reaccion      += ns_r;
            #pragma omp atomic update
            profile_.sostener      += ns_s;
            #pragma omp atomic update
            profile_.presion_iters += static_cast<uint64_t>(iters);
            #pragma omp atomic update
            profile_.presion_calls += 1;
        }

        auto t0 = clock::now();
        propagar_halos();
        profile_.halos += ns_desde(t0);

        // Orden importa: primero desactivamos los que ya no tienen actividad,
        // y después activamos los nuevos. Si lo hiciéramos al revés, un vecino
        // que se acabe de activar (todavía solo con celdas FUEL, sin BURNING)
        // se desactivaría inmediatamente, abortando la propagación.
        t0 = clock::now();
        evaluar_desactivacion();
        profile_.desact += ns_desde(t0);

        t0 = clock::now();
        evaluar_activacion();
        profile_.act += ns_desde(t0);

        ++profile_.ticks;
    }

    void reset() {
        // Restaurar fuel_coefficient antes de desactivar
        // cuadrantes. La copia estática vive fuera del SubGrid, así que
        // basta con re-escribirla; no relemos world.dat. Los SubGrids
        // se vacían justo después y se recrean en la próxima `activar`,
        // momento en el que se leerá el fuel_coefficient ya restaurado
        // y la celda volverá a su estado FUEL natural.
        for (const auto& [key, original] : fuel_modificado_) {
            const uint32_t qid = static_cast<uint32_t>(key >> 32);
            const int idx = static_cast<int>(key & 0xFFFFFFFFu);
            world_.cuadrantes[qid].fuel_coefficient[idx] = original;
        }
        fuel_modificado_.clear();
        quemados_.clear();   // el reset devuelve todo el combustible al estado inicial

        for (uint32_t id : activos_) {
            Cuadrante& c = world_.cuadrantes[id];
            c.estado = EstadoCuadrante::INACTIVO;
            c.grid.cells.clear();
        }
        activos_.clear();
        profile_ = Profile{};
        viento_motor_ = Vec3{};   // Reset también borra el viento
    }

    const std::set<uint32_t>& activos() const { return activos_; }
    const WorldData& world() const { return world_; }

    // Inicializa un cuadrante: aloca el SubGrid y marca FUEL en la celda de
    // superficie (si tiene combustible) y AIR encima.
    void activar(uint32_t id) {
        Cuadrante& c = world_.cuadrantes[id];
        if (c.estado == EstadoCuadrante::ACTIVO) return;

        c.grid.inicializar();
        for (int cz = 0; cz < CELDAS_QUAD_Z; ++cz) {
            for (int cx = 0; cx < CELDAS_QUAD_X; ++cx) {
                const int idx = cz * CELDAS_QUAD_X + cx;
                const int v_sup = c.y_superficie[idx];
                const float fc  = c.fuel_coefficient[idx];
                if (fc > 0.0f) {
                    Celda& sup = c.grid.get(cx, cz, v_sup);
                    sup.state            = EstadoCelda::FUEL;
                    sup.fuel_coefficient = fc;
                }
            }
        }

        // Modo superficie: confinar la física a una lámina fina.
        // Se dejan vivas `capas_aire_` capas de AIR sobre la superficie (por las
        // que la buoyancy/presión/advección propagan el fuego lateralmente, igual
        // que en volumétrico); el resto —subsuelo y aire por encima de la banda—
        // pasa a EMPTY, que las fases de fluido se saltan: el humo no sube más y
        // el coste queda acotado. En VOLUMETRICO no se toca nada (sigue AIR).
        // K=0 ⇒ solo el suelo, sin lámina por la que propagar.
        if (modo_ == ModoFisica::SUPERFICIE) {
            for (int cz = 0; cz < CELDAS_QUAD_Z; ++cz) {
                for (int cx = 0; cx < CELDAS_QUAD_X; ++cx) {
                    const int v_sup   = c.y_superficie[cz * CELDAS_QUAD_X + cx];
                    const int v_techo = std::min(v_sup + capas_aire_, NIVELES_Y - 1);
                    for (int v = 0; v < NIVELES_Y; ++v) {
                        Celda& cell = c.grid.get(cx, cz, v);
                        const bool suelo_fuel = (cell.state == EstadoCelda::FUEL);
                        const bool banda_aire = (v > v_sup && v <= v_techo);
                        if (!suelo_fuel && !banda_aire) cell.state = EstadoCelda::EMPTY;
                    }
                }
            }
        }

        // Restaurar el estado CORTAFUEGOS de las celdas pintadas. El
        // suelo natural desnudo y un cortafuegos ambos tienen fuel=0 en la copia
        // estática, así que no se distinguen solo por el fuel: `fuel_modificado_`
        // marca exactamente las celdas pintadas. Va DESPUÉS del bloque de
        // superficie para no quedar pisado por EMPTY. (fuel original > 0 implica
        // que la celda fue FUEL antes de despejarse del todo.)
        for (const auto& [key, original] : fuel_modificado_) {
            if (static_cast<uint32_t>(key >> 32) != id) continue;
            const int idx = static_cast<int>(key & 0xFFFFFFFFu);
            if (c.fuel_coefficient[idx] > 0.0f || original <= 0.0f) continue;
            const int cx = idx % CELDAS_QUAD_X;
            const int cz = idx / CELDAS_QUAD_X;
            const int v_sup = c.y_superficie[idx];
            c.grid.get(cx, cz, v_sup).state = EstadoCelda::CORTAFUEGOS;
        }

        // Celdas ya quemadas en una activación previa: NO vuelven a ser FUEL (no
        // les queda combustible). Se reconstruyen inertes (EMPTY) → no rearden.
        // El reset limpia quemados_ y entonces sí vuelven a su FUEL natural.
        for (uint64_t key : quemados_) {
            if (static_cast<uint32_t>(key >> 32) != id) continue;
            const int idx = static_cast<int>(key & 0xFFFFFFFFu);
            const int cx = idx % CELDAS_QUAD_X;
            const int cz = idx / CELDAS_QUAD_X;
            c.grid.get(cx, cz, c.y_superficie[idx]).state = EstadoCelda::EMPTY;
        }

        c.estado = EstadoCuadrante::ACTIVO;
        activos_.insert(id);
    }

    // Fija el campo de viento global.
    //
    // Recibe el viento en coordenadas del **mundo** (vx = X mundo, vz = Z mundo)
    // en m/s. Internamente lo guarda en la convención del motor donde
    // `Vec3.y` corresponde al eje horizontal Z mundo (ver
    // docs/axis-conventions.md). El swap sucede aquí, una sola vez, para
    // que `aplicarViento` pueda sumar componente a componente sin
    // condicionales.
    //
    // La componente vertical (`viento_motor_.z`) se deja a 0: el viento
    // real en superficie es horizontal y mezclarlo con la buoyancy crearía
    // artefactos físicos.
    void set_viento(float vx_mundo, float vz_mundo) {
        viento_motor_.x = vx_mundo;
        viento_motor_.y = vz_mundo;   // ← Z mundo va al componente .y; NO .z
        viento_motor_.z = 0.0f;       // vertical: no aplica al viento
    }

    // Acceso sólo lectura al viento global. Útil para tests y para que el
    // handler `STATS` u otras inspecciones puedan reportarlo si hace falta.
    const Vec3& viento_motor() const { return viento_motor_; }

    // Clave del mapa de miguitas `fuel_modificado_`.
    // Empaqueta (qid, idx_celda_local) en 64 bits: qid en los 32 altos,
    // idx en los 32 bajos. idx ≤ CELDAS_SUPERFICIE (2500), pero usamos
    // 32 bits por simplicidad y para evitar dependencias del tamaño exacto.
    static uint64_t key_firebreak(uint32_t qid, int idx) {
        return (static_cast<uint64_t>(qid) << 32) |
                static_cast<uint64_t>(static_cast<uint32_t>(idx));
    }

    // Pinta cortafuegos en una celda de superficie.
    // (wx, wz) son coordenadas mundiales enteras (índice de celda en el
    // grid global, igual que los pares emitidos por Godot tras pintar).
    // intensidad ∈ [0, 1]: nuevo_fuel = fuel_actual * (1 - intensidad).
    //
    // Comportamiento:
    //   - Localiza el cuadrante por (qx, qz). Si está fuera del mundo,
    //     no-op (igual que ignite).
    //   - Antes de modificar fuel_coefficient, si la celda no está ya
    //     en `fuel_modificado_`, guarda el valor original. Repintar la
    //     misma celda NO sobrescribe la miguita (decisión 5 del HANDOFF).
    //   - Modifica `Cuadrante::fuel_coefficient[idx]` (copia estática).
    //   - Si el cuadrante está ACTIVO y la Celda viva está en estado
    //     FUEL, propaga el cambio a `cell.fuel_coefficient`. Si el
    //     nuevo valor es ≤ 0, la Celda pasa a AIR (decisión 4 Nivel B).
    //   - Celdas BURNING o SMOKE NO se tocan (decisión 1: una motosierra
    //     no apaga incendios).
    void pintar_firebreak(int wx, int wz, float intensidad) {
        // División entera con valores negativos trunca hacia cero, así que
        // wx=-1 → qx=0 (no <0). Validamos wx, wz directamente para evitar
        // que un input negativo pase los checks de cuadrante.
        if (wx < 0 || wz < 0) return;
        const int qx = wx / CELDAS_QUAD_X;
        const int qz = wz / CELDAS_QUAD_Z;
        if (qx >= world_.cuadrantes_x || qz >= world_.cuadrantes_z) return;

        const uint32_t qid = static_cast<uint32_t>(qz * world_.cuadrantes_x + qx);
        const int cx = wx - qx * CELDAS_QUAD_X;
        const int cz = wz - qz * CELDAS_QUAD_Z;
        const int idx = cz * CELDAS_QUAD_X + cx;

        Cuadrante& c = world_.cuadrantes[qid];

        const float intensidad_clamp = std::clamp(intensidad, 0.0f, 1.0f);
        const uint64_t key = key_firebreak(qid, idx);
        if (fuel_modificado_.find(key) == fuel_modificado_.end()) {
            fuel_modificado_.emplace(key, c.fuel_coefficient[idx]);
        }

        const float nuevo_fuel = c.fuel_coefficient[idx] * (1.0f - intensidad_clamp);
        c.fuel_coefficient[idx] = nuevo_fuel;

        if (c.estado != EstadoCuadrante::ACTIVO) return;

        const int v_sup = c.y_superficie[idx];
        Celda& sup = c.grid.get(cx, cz, v_sup);
        if (sup.state != EstadoCelda::FUEL) return;  // BURNING/SMOKE/AIR: no tocar

        if (nuevo_fuel <= 0.0f) {
            // Despejada del todo: suelo de cortafuegos, no aire. No arde y
            // es inerte para el fluido, pero distinguible (se emite al cliente).
            sup.state            = EstadoCelda::CORTAFUEGOS;
            sup.fuel_coefficient = 0.0f;
        } else {
            sup.fuel_coefficient = nuevo_fuel;
        }
    }

    // Deshace el cortafuegos en una celda concreta.
    // (wx, wz) son coordenadas mundiales enteras, igual que `pintar_firebreak`.
    //
    // Comportamiento:
    //   - Si la celda no está en `fuel_modificado_` (nunca se pintó, o
    //     ya se deshizo): no-op silencioso.
    //   - Restaura `Cuadrante::fuel_coefficient[idx]` al valor original
    //     guardado en la miguita y borra la entrada del mapa.
    //   - Si el cuadrante está ACTIVO, propaga el restore al SubGrid:
    //     - Celda viva en AIR + fuel original > 0 → la Celda vuelve a
    //       FUEL con `cell.fuel_coefficient = original`.
    //     - Celda viva en FUEL → se actualiza `cell.fuel_coefficient`
    //       al original (caso de pincel parcial deshecho).
    //     - BURNING o SMOKE → la Celda viva NO se toca (decisión 1:
    //       una motosierra no apaga incendios; tampoco "des-apagar"
    //       una celda ya quemada tiene sentido físico).
    void deshacer_firebreak(int wx, int wz) {
        if (wx < 0 || wz < 0) return;
        const int qx = wx / CELDAS_QUAD_X;
        const int qz = wz / CELDAS_QUAD_Z;
        if (qx >= world_.cuadrantes_x || qz >= world_.cuadrantes_z) return;

        const uint32_t qid = static_cast<uint32_t>(qz * world_.cuadrantes_x + qx);
        const int cx = wx - qx * CELDAS_QUAD_X;
        const int cz = wz - qz * CELDAS_QUAD_Z;
        const int idx = cz * CELDAS_QUAD_X + cx;
        const uint64_t key = key_firebreak(qid, idx);

        const auto it = fuel_modificado_.find(key);
        if (it == fuel_modificado_.end()) return;  // nunca se pintó

        const float original = it->second;
        Cuadrante& c = world_.cuadrantes[qid];
        c.fuel_coefficient[idx] = original;
        fuel_modificado_.erase(it);

        if (c.estado != EstadoCuadrante::ACTIVO) return;

        const int v_sup = c.y_superficie[idx];
        Celda& sup = c.grid.get(cx, cz, v_sup);
        if (sup.state == EstadoCelda::FUEL) {
            sup.fuel_coefficient = original;
        } else if (sup.state == EstadoCelda::CORTAFUEGOS && original > 0.0f) {
            // Deshacer el cortafuegos: el suelo despejado vuelve a ser
            // combustible (solo una celda CORTAFUEGOS tuvo fuel original > 0).
            sup.state            = EstadoCelda::FUEL;
            sup.fuel_coefficient = original;
        }
        // BURNING / SMOKE: no tocar.
    }

    // Acceso sólo lectura al mapa de miguitas. Útil para tests y para
    // la (DELETE / restauración en /reset).
    const std::unordered_map<uint64_t, float>& fuel_modificado() const {
        return fuel_modificado_;
    }

private:
    WorldData& world_;
    std::set<uint32_t> activos_;
    // Modificaciones de fuel_coefficient por cortafuegos.
    // key = key_firebreak(qid, idx_celda_local).
    // val = fuel_coefficient ORIGINAL antes de la primera modificación.
    // La lo consume para deshacer y restaurar en /reset.
    std::unordered_map<uint64_t, float> fuel_modificado_;
    // Celdas ya quemadas (key = key_firebreak(qid, idx)). Se registran al
    // desactivar un cuadrante y, al reactivarlo, se reconstruyen inertes (EMPTY)
    // en vez de FUEL → no rearden. reset() lo limpia (vuelve el combustible).
    std::set<uint64_t> quemados_;
    // Viento global, convención INTERNA del motor:
    //   .x → empuje X mundo  (suma a velocity.x)
    //   .y → empuje Z mundo  (suma a velocity.y)  — NO confundir con vertical
    //   .z → vertical: siempre 0 (no aplica al viento)
    // Se modifica únicamente vía `set_viento` (que traduce desde nombres
    // del mundo) o `reset()` (que lo vuelve a 0). El acceso es seguro en
    // el bucle paralelo del tick porque se lee, no se escribe.
    // Modo de física. Ver ModoFisica y set_modo(). Default de clase
    // VOLUMETRICO; el binario del motor lo pone en SUPERFICIE al arrancar.
    ModoFisica modo_ = ModoFisica::VOLUMETRICO;
    int capas_aire_  = CAPAS_AIRE_DEFAULT;
    float enfriamiento_ = ENFRIAMIENTO_SUPERFICIE;  // enfriamiento ambiente superficie

    Vec3 viento_motor_ {0.0f, 0.0f, 0.0f};
    // Un set de buffers por hilo OpenMP. El tamaño efectivo
    // se ajusta lazy en `asegurar_buffers_por_hilo()` al primer tick
    // que detecte un `omp_get_max_threads()` superior al actual.
    //
    // bufs_divergencia_: array de SubGrid::total floats por hilo
    // que cachea la divergencia precomputada para `resolverPresion`.
    std::vector<SubGrid> bufs_adveccion_adelante_;
    std::vector<SubGrid> bufs_adveccion_atras_;
    std::vector<SubGrid> bufs_presion_a_;
    std::vector<SubGrid> bufs_presion_b_;
    std::vector<std::vector<float>> bufs_divergencia_;
    Profile profile_;

    // Asegura que las cuatro colecciones de buffers tienen al menos
    // `omp_get_max_threads()` slots inicializados. Idempotente: solo paga
    // el coste de inicializar SubGrids nuevos cuando crece. Llamado al
    // inicio de cada `tick()`.
    void asegurar_buffers_por_hilo() {
        const std::size_t requeridos = static_cast<std::size_t>(omp_get_max_threads());
        if (bufs_adveccion_adelante_.size() >= requeridos) return;

        const std::size_t inicial = bufs_adveccion_adelante_.size();
        bufs_adveccion_adelante_.resize(requeridos);
        bufs_adveccion_atras_.resize(requeridos);
        bufs_presion_a_.resize(requeridos);
        bufs_presion_b_.resize(requeridos);
        bufs_divergencia_.resize(requeridos);
        for (std::size_t i = inicial; i < requeridos; ++i) {
            bufs_adveccion_adelante_[i].inicializar();
            bufs_adveccion_atras_[i].inicializar();
            bufs_presion_a_[i].inicializar();
            bufs_presion_b_[i].inicializar();
            bufs_divergencia_[i].assign(SubGrid::total, 0.0f);
        }
    }

    // Intercambio de bordes entre cuadrantes activos adyacentes. Se copian
    // velocidad/temperatura/densidad/reacción de la columna borde de A a la
    // columna borde de B (y viceversa) para mantener continuidad física.
    //
    // Hacemos el intercambio mínimo: copia simétrica de la columna
    // 1 celda de espesor en las 4 direcciones cardinales. Diagonales no se
    // tratan en este nivel — se cubren al activarse en cascada.
    void propagar_halos() {
        for (uint32_t id : activos_) {
            Cuadrante& a = world_.cuadrantes[id];
            for (uint32_t nid : a.vecinos) {
                if (nid <= id) continue;  // procesar cada par una vez
                Cuadrante& b = world_.cuadrantes[nid];
                if (b.estado != EstadoCuadrante::ACTIVO) continue;

                const int dx = direccion_x(a, b);
                const int dy = direccion_z(a, b);
                if ((dx != 0) + (dy != 0) != 1) continue;  // solo cardinales

                copiar_borde(a, b, dx, dy);
            }
        }
    }

    // Recorre los bordes externos de cada cuadrante activo y, si la
    // temperatura máxima supera UMBRAL_ACTIVACION, activa al vecino.
    void evaluar_activacion() {
        std::vector<uint32_t> nuevos;
        for (uint32_t id : activos_) {
            Cuadrante& a = world_.cuadrantes[id];
            for (uint32_t nid : a.vecinos) {
                Cuadrante& b = world_.cuadrantes[nid];
                if (b.estado == EstadoCuadrante::ACTIVO) continue;

                const int dx = direccion_x(a, b);
                const int dy = direccion_z(a, b);
                if (max_temp_borde(a, dx, dy) > UMBRAL_ACTIVACION) {
                    nuevos.push_back(nid);
                }
            }
        }
        for (uint32_t id : nuevos) activar(id);
    }

    // Desactiva cuadrantes sin actividad. "Actividad" = al menos una celda
    // BURNING o al menos una celda con temperatura > UMBRAL_ACTIVACION
    // (típicamente calor recibido por halo desde un vecino activo). Un vecino
    // recién activado todavía sin BURNING pero con halos calientes sigue vivo
    // hasta que la reacción lo encienda.
    void evaluar_desactivacion() {
        std::vector<uint32_t> a_quitar;
        for (uint32_t id : activos_) {
            const Cuadrante& c = world_.cuadrantes[id];
            bool actividad = false;
            for (const Celda& cell : c.grid.cells) {
                if (cell.state == EstadoCelda::BURNING ||
                    cell.temperature > UMBRAL_ACTIVACION) {
                    actividad = true;
                    break;
                }
            }
            if (!actividad) a_quitar.push_back(id);
        }
        for (uint32_t id : a_quitar) {
            Cuadrante& c = world_.cuadrantes[id];
            // Registrar las celdas ya quemadas (superficie SMOKE) antes de vaciar
            // el grid. Quemar solo cambia el estado vivo, no el fuel_coefficient
            // estático; sin esto, al reactivar el cuadrante la celda volvería a
            // FUEL y RE-ARDERÍA. quemados_ persiste el quemado (lo limpia reset()).
            for (int idx = 0; idx < CELDAS_QUAD_X * CELDAS_QUAD_Z; ++idx) {
                const int cx = idx % CELDAS_QUAD_X;
                const int cz = idx / CELDAS_QUAD_X;
                if (c.grid.get(cx, cz, c.y_superficie[idx]).state == EstadoCelda::SMOKE)
                    quemados_.insert(key_firebreak(id, idx));
            }
            c.estado = EstadoCuadrante::INACTIVO;
            c.grid.cells.clear();
            activos_.erase(id);
        }
    }

    // Una celda BURNING es un emisor sostenido de calor: tras el paso de
    // advección (que tiende a drenar la temperatura hacia los vecinos), se
    // restaura un mínimo TEMP_IGNICION en cada celda ardiendo para que el
    // foco siga alimentando la propagación.
    static void sostener_burning(SubGrid& g) {
        for (Celda& c : g.cells) {
            if (c.state == EstadoCelda::BURNING && c.temperature < TEMP_IGNICION) {
                c.temperature = TEMP_IGNICION;
            }
        }
    }

    // Ignición por adyacencia (modo superficie). Una celda de superficie FUEL
    // con al menos un vecino de superficie BURNING (8-conexa) se enciende. Da un
    // frente sólido sobre combustible contiguo —la "difusión por adyacencia" de
    // la propuesta— sin las islas que dejaba el calor irregular de la banda K=1.
    //
    // "Recopilar y luego aplicar": se decide con el estado al INICIO (snapshot)
    // y se enciende después, así el frente avanza 1 celda por tick (no cascada).
    // No cruza huecos: CORTAFUEGOS/EMPTY no son FUEL ni BURNING → cortan la
    // adyacencia; el salto sobre cortafuegos lo gobierna la banda + enfriamiento.
    // Vecinos fuera del cuadrante se omiten (los bordes los cubre halo + fluido).
    static void propagar_adyacencia(Cuadrante& c) {
        static const int DX[8] = {1, -1, 0, 0, 1, 1, -1, -1};
        static const int DZ[8] = {0, 0, 1, -1, 1, -1, 1, -1};

        std::vector<int> a_encender;
        for (int cz = 0; cz < CELDAS_QUAD_Z; ++cz) {
            for (int cx = 0; cx < CELDAS_QUAD_X; ++cx) {
                const int idx = cz * CELDAS_QUAD_X + cx;
                const int v_sup = c.y_superficie[idx];
                if (c.grid.get(cx, cz, v_sup).state != EstadoCelda::FUEL) continue;
                for (int k = 0; k < 8; ++k) {
                    const int nx = cx + DX[k];
                    const int nz = cz + DZ[k];
                    if (nx < 0 || nx >= CELDAS_QUAD_X || nz < 0 || nz >= CELDAS_QUAD_Z)
                        continue;
                    const int nv = c.y_superficie[nz * CELDAS_QUAD_X + nx];
                    if (c.grid.get(nx, nz, nv).state == EstadoCelda::BURNING) {
                        a_encender.push_back(idx);
                        break;
                    }
                }
            }
        }
        for (int idx : a_encender) {
            const int cx = idx % CELDAS_QUAD_X;
            const int cz = idx / CELDAS_QUAD_X;
            Celda& sup = c.grid.get(cx, cz, c.y_superficie[idx]);
            sup.state    = EstadoCelda::BURNING;
            sup.reaction = 1.0f;
            if (sup.temperature < TEMP_IGNICION) sup.temperature = TEMP_IGNICION;
        }
    }

    static int direccion_x(const Cuadrante& a, const Cuadrante& b) {
        const float diff = b.origen.x - a.origen.x;
        if (diff > 0.5f * CELDAS_QUAD_X)  return  1;
        if (diff < -0.5f * CELDAS_QUAD_X) return -1;
        return 0;
    }

    static int direccion_z(const Cuadrante& a, const Cuadrante& b) {
        const float diff = b.origen.z - a.origen.z;
        if (diff > 0.5f * CELDAS_QUAD_Z)  return  1;
        if (diff < -0.5f * CELDAS_QUAD_Z) return -1;
        return 0;
    }

    // Devuelve el rango [min, max) en X e Y del borde de A que mira hacia
    // un vecino con desplazamiento (dx, dy).
    static void rango_borde(int dx, int dy,
                            int& x_min, int& x_max,
                            int& y_min, int& y_max) {
        x_min = 0; x_max = CELDAS_QUAD_X;
        y_min = 0; y_max = CELDAS_QUAD_Z;
        if (dx ==  1) x_min = CELDAS_QUAD_X - 1;
        if (dx == -1) x_max = 1;
        if (dy ==  1) y_min = CELDAS_QUAD_Z - 1;
        if (dy == -1) y_max = 1;
    }

    static float max_temp_borde(const Cuadrante& a, int dx, int dy) {
        int xmin, xmax, ymin, ymax;
        rango_borde(dx, dy, xmin, xmax, ymin, ymax);
        float m = 0.0f;
        for (int z = 0; z < NIVELES_Y; ++z) {
            for (int y = ymin; y < ymax; ++y) {
                for (int x = xmin; x < xmax; ++x) {
                    m = std::max(m, a.grid.get(x, y, z).temperature);
                }
            }
        }
        return m;
    }

    // Copia la columna borde de A en la columna borde simétrica de B.
    // (dx, dy) indica la dirección de A hacia B en el grid de cuadrantes.
    static void copiar_borde(Cuadrante& a, Cuadrante& b, int dx, int dy) {
        int axmin, axmax, aymin, aymax;
        rango_borde(dx, dy, axmin, axmax, aymin, aymax);
        int bxmin, bxmax, bymin, bymax;
        rango_borde(-dx, -dy, bxmin, bxmax, bymin, bymax);

        for (int z = 0; z < NIVELES_Y; ++z) {
            for (int dy_idx = 0; dy_idx < (aymax - aymin); ++dy_idx) {
                for (int dx_idx = 0; dx_idx < (axmax - axmin); ++dx_idx) {
                    const int ax = axmin + dx_idx;
                    const int ay = aymin + dy_idx;
                    const int bx = bxmin + dx_idx;
                    const int by = bymin + dy_idx;
                    // Promedio para mantener simetría
                    Celda& ca = a.grid.get(ax, ay, z);
                    Celda& cb = b.grid.get(bx, by, z);
                    const float t = 0.5f * (ca.temperature + cb.temperature);
                    const float d = 0.5f * (ca.density     + cb.density);
                    const float r = 0.5f * (ca.reaction    + cb.reaction);
                    ca.temperature = cb.temperature = t;
                    ca.density     = cb.density     = d;
                    ca.reaction    = cb.reaction    = r;
                }
            }
        }
    }
};
