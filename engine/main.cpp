// Motor C++ — bucle stdin/stdout del nuevo protocolo de cuadrantes.
//
// Lee comandos línea a línea y responde por stdout:
//
//   API → motor:
//     IGNITE x z              coordenadas mundiales en metros
//     TICK                    avanza un tick
//     RESET                   desactiva todo el estado dinámico
//     STATS                   emite el desglose acumulado de tiempos por fase
//     FIREBREAK_BATCH I N     pinta N celdas con intensidad I ∈ [0, 1].
//                             Tras la cabecera, leer N líneas "<x> <z>" con
//                             coordenadas mundiales enteras de celda.
//     FIREBREAK_UNDO_BATCH N  deshace cortafuegos previos en N celdas.
//                             Tras la cabecera, leer N líneas "<x> <z>".
//                             Restaura fuel_coefficient al valor original.
//     WIND vx vz              fija el viento global en m/s. vx y vz
//                             son coordenadas del MUNDO (X mundo y Z mundo);
//                             la convención interna del motor (Vec3.y → Z
//                             mundo) se aplica dentro de Simulacion::set_viento.
//     SMOKE_VIRTUAL on|off    activa/desactiva la emisión de SMOKE virtual
//                             en celdas AIR calientes. La física del
//                             motor sigue calculándose igual — sólo cambia
//                             qué se emite por stdout. Default: on.
//     PHYSICS_MODE surface|volumetric  fija el modo de física. Default
//                             del binario: surface. Solo afecta a cuadrantes
//                             activados tras el cambio. Responde con MODE.
//     MODE                    consulta el modo de física activo.
//     SURFACE_LAYERS N        nº de capas de aire vivas sobre la superficie en
//                             modo superficie. Responde SURFACE_LAYERS N.
//     QUADRANTS               emite info de la rejilla de cuadrantes y la
//                             lista de ids activos. Pensado como
//                             "debug elegante" para visualizar la
//                             arquitectura del rediseño.
//     FUEL_MAP                emite el mapa estático de fuel_coefficient
//. Cabecera con dimensiones + una
//                             línea hexadecimal con W*H bytes (1 byte
//                             por celda de superficie, cuantizado de
//                             [0,1] a [0,255]).
//     QUIT                    salida limpia
//
//   motor → API:
//     CHANGED wx wy wz STATE TEMP   wy = nivel vertical [0, NIVELES_Y)
//     TICK_DONE N                   N = celdas procesadas en este tick
//     MODE surface|volumetric       modo de física activo, en respuesta
//                                   a PHYSICS_MODE o MODE.
//     FIREBREAK_DONE N              N celdas procesadas por FIREBREAK_BATCH
//     FIREBREAK_UNDO_DONE N         N celdas procesadas por FIREBREAK_UNDO_BATCH
//     STATS ticks=N viento=ns buoyancy=ns presion=ns adveccion=ns reaccion=ns
//           sostener=ns halos=ns desact=ns act=ns presion_iters=N presion_calls=N
//     QUADRANTS qx=N qz=M tam_x=CX tam_z=CZ activos=id1,id2,...
//                                   shape global de la rejilla (qx × qz),
//                                   tamaño de cada cuadrante en celdas
//                                   (CX × CZ) y lista CSV de cuadrantes
//                                   activos. activos= vacío = ninguno.
//     FUEL_MAP_HEADER w=W h=H       cabecera del mapa de combustible.
//     <hex>                         una línea con W*H bytes en hex (2 chars
//                                   por byte). Cada byte = fuel cuantizado
//                                   a uint8 con `round(fuel * 255)`.
//     FUEL_MAP_DONE                 fin del bloque.
//
// Solo se emiten CHANGED para celdas cuya estado o temperatura han cambiado
// de forma significativa respecto al último valor emitido.
//
// — "SMOKE virtual": las celdas AIR con temperatura por encima
// de UMBRAL_SMOKE_VIRTUAL_TEMP se reportan como state=SMOKE en el CHANGED
// (sin tocar c.state real ni el solver). Esto permite que el cliente vea
// la columna de humo física que la advección + buoyancy ya calculan en
// las celdas AIR sobre el foco. Ver estado_aparente() abajo.

#include "simulacion.h"

#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <sstream>
#include <string>
#include <unordered_map>

namespace {

const char* estado_a_str(EstadoCelda s) {
    switch (s) {
        case EstadoCelda::AIR:     return "AIR";
        case EstadoCelda::FUEL:    return "FUEL";
        case EstadoCelda::BURNING: return "BURNING";
        case EstadoCelda::SMOKE:   return "SMOKE";
        case EstadoCelda::EMPTY:   return "EMPTY";
        case EstadoCelda::CORTAFUEGOS: return "CORTAFUEGOS";
    }
    return "AIR";
}

struct LastEmit {
    EstadoCelda state = EstadoCelda::AIR;
    float       temp  = 0.0f;
};

uint64_t key_celda(uint32_t qid, int sx, int sy, int sz) {
    return (static_cast<uint64_t>(qid) << 32) |
           (static_cast<uint64_t>(sz) << 24) |
           (static_cast<uint64_t>(sy) << 12) |
            static_cast<uint64_t>(sx);
}

// Histéresis para evitar re-emisiones por ruido térmico. Antes de
// El humo virtual estaba en 0.5 °C porque sólo aplicaba a BURNING (clampada a
// 800 °C, nunca disparaba el filtro de temp) y SMOKE (poca celdas).
// Con el humo virtual emitiendo todas las AIR > UMBRAL_SMOKE_VIRTUAL_TEMP como
// SMOKE virtual, esas celdas cambian de temp ±1-2 °C por tick por
// advección y disparaban re-emisiones constantes (×62 diffs vs
// baseline). Subimos a 10 °C: la columna sigue refrescándose
// cuando hay cambio real de calor, pero el ruido térmico se ignora.
constexpr float UMBRAL_TEMP_CHANGED = 10.0f;  // °C

// Umbral por encima del cual una celda AIR caliente se
// reporta como SMOKE en la emisión de CHANGED. La advección semi-
// Lagrangiana de adveccion.h transporta `temperature` desde las celdas
// BURNING hacia el aire de arriba; cuando una celda AIR supera este
// umbral, la columna física de humo existe ahí — solo que el motor no
// la marca como SMOKE en `c.state` (eso solo lo hace reaccion.h cuando
// el `reaction` de una celda BURNING llega a 0). Esta función la
// expone al cliente sin tocar el solver.
//
// Calibración (bench 100 ticks contra baseline sin humo virtual):
//   50 °C → ×62 diffs, latencia ×2.5 (cogía todo lo "tibio")
//   200 °C → solo celdas con calor de combustión real, columna
//            limpia y coste manejable
// Si se quiere columna más densa bajar a 150; si demasiado densa,
// subir. Iterar con el [DBG] del cliente.
constexpr float UMBRAL_SMOKE_VIRTUAL_TEMP = 200.0f;  // °C

// Flag para activar/desactivar la emisión de SMOKE virtual.
// Default ON: el cliente recibe la columna física calculada por la
// advección + buoyancy. Cuando se pone OFF (vía comando
// SMOKE_VIRTUAL off), estado_aparente() vuelve a devolver c.state
// crudo y el motor deja de emitir miles de CHANGEDs/tick por las
// celdas AIR calientes. La física del motor no cambia — solo cambia
// qué se reporta. Útil cuando el cliente no quiere pagar el coste
// I/O del humo virtual (bench, demo sin humo, modo de bajo fps).
bool g_smoke_virtual_activo = true;

// Estado "aparente" para el reporte: AIR caliente → SMOKE virtual.
// El resto pasa intacto. NO se llama desde el solver — solo desde el
// bucle de emisión y al actualizar `ultima`. El estado real de la
// celda nunca cambia por esto, así que la física es idéntica al
// motor sin la.
inline EstadoCelda estado_aparente(const Celda& c) {
    if (g_smoke_virtual_activo &&
        c.state == EstadoCelda::AIR &&
        c.temperature > UMBRAL_SMOKE_VIRTUAL_TEMP) {
        return EstadoCelda::SMOKE;
    }
    return c.state;
}

}  // namespace

int main(int argc, char** argv) {
    std::string ruta = "data/world.dat";
    if (argc >= 2) ruta = argv[1];

    WorldData world;
    try {
        world = WorldData::cargar(ruta);
    } catch (const std::exception& e) {
        std::cerr << "Error cargando world.dat: " << e.what() << "\n";
        return 1;
    }

    Simulacion sim(world);
    // El binario del motor arranca en modo SUPERFICIE (default del
    // producto): el fuego se confina al suelo y no se calcula la columna de
    // aire. El modo VOLUMETRICO queda disponible vía "PHYSICS_MODE volumetric".
    sim.set_modo(ModoFisica::SUPERFICIE);
    std::unordered_map<uint64_t, LastEmit> ultima;

    std::string linea;
    while (std::getline(std::cin, linea)) {
        std::istringstream iss(linea);
        std::string cmd;
        if (!(iss >> cmd)) continue;

        if (cmd == "IGNITE") {
            float wx = 0.0f, wz = 0.0f;
            if (iss >> wx >> wz) sim.ignite(wx, wz);
        } else if (cmd == "TICK") {
            sim.tick();

            uint64_t total = 0;
            for (uint32_t id : sim.activos()) {
                const Cuadrante& c = world.cuadrantes[id];
                total += SubGrid::total;

                const int origen_x = static_cast<int>(c.origen.x);
                const int origen_z = static_cast<int>(c.origen.z);

                for (int sz = 0; sz < SubGrid::sizeZ; ++sz) {
                    for (int sy = 0; sy < SubGrid::sizeY; ++sy) {
                        for (int sx = 0; sx < SubGrid::sizeX; ++sx) {
                            const Celda& cell = c.grid.get(sx, sy, sz);
                            const EstadoCelda aparente = estado_aparente(cell);
                            // EMPTY es inerte: nunca se emite. No aparece
                            // en los diffs ni, por tanto, en el snapshot que la
                            // API reconstruye a partir de los CHANGED.
                            if (aparente == EstadoCelda::EMPTY) continue;
                            const uint64_t k = key_celda(id, sx, sy, sz);
                            const LastEmit prev = (ultima.count(k) ? ultima[k] : LastEmit{});
                            const bool cambio =
                                prev.state != aparente ||
                                std::fabs(prev.temp - cell.temperature) > UMBRAL_TEMP_CHANGED;
                            if (!cambio) continue;

                            std::cout << "CHANGED "
                                      << (origen_x + sx) << " "
                                      << sz             << " "
                                      << (origen_z + sy) << " "
                                      << estado_a_str(aparente) << " "
                                      << cell.temperature << "\n";
                            ultima[k] = {aparente, cell.temperature};
                        }
                    }
                }
            }
            std::cout << "TICK_DONE " << total << "\n";
            std::cout.flush();
        } else if (cmd == "RESET") {
            sim.reset();
            ultima.clear();
        } else if (cmd == "FIREBREAK_BATCH") {
            // Cabecera: FIREBREAK_BATCH <intensidad> <N>
            // Después, N líneas con "<x> <z>" enteros (índices de celda
            // mundial). Si la cabecera está malformada, ignoramos el
            // comando entero (no consumimos líneas) — comportamiento
            // consistente con los demás comandos no reconocidos.
            float intensidad = 1.0f;
            int n = 0;
            if (!(iss >> intensidad >> n) || n < 0) continue;

            int procesadas = 0;
            for (int i = 0; i < n; ++i) {
                std::string lc;
                if (!std::getline(std::cin, lc)) break;
                std::istringstream iss_lc(lc);
                int x = 0, z = 0;
                if (!(iss_lc >> x >> z)) continue;
                sim.pintar_firebreak(x, z, intensidad);
                ++procesadas;
            }
            std::cout << "FIREBREAK_DONE " << procesadas << "\n";
            std::cout.flush();
        } else if (cmd == "FIREBREAK_UNDO_BATCH") {
            // Cabecera: FIREBREAK_UNDO_BATCH <N>
            // Después, N líneas con "<x> <z>" enteros. Sin intensidad —
            // el restore consulta el valor original guardado en miguitas.
            int n = 0;
            if (!(iss >> n) || n < 0) continue;

            int procesadas = 0;
            for (int i = 0; i < n; ++i) {
                std::string lc;
                if (!std::getline(std::cin, lc)) break;
                std::istringstream iss_lc(lc);
                int x = 0, z = 0;
                if (!(iss_lc >> x >> z)) continue;
                sim.deshacer_firebreak(x, z);
                ++procesadas;
            }
            std::cout << "FIREBREAK_UNDO_DONE " << procesadas << "\n";
            std::cout.flush();
        } else if (cmd == "WIND") {
            // Cabecera: WIND <vx_mundo> <vz_mundo>
            // Si la línea está malformada (no llegan dos floats), se
            // ignora el comando — comportamiento consistente con IGNITE.
            float vx = 0.0f, vz = 0.0f;
            if (iss >> vx >> vz) sim.set_viento(vx, vz);
        } else if (cmd == "SMOKE_VIRTUAL") {
            // Cabecera: SMOKE_VIRTUAL <on|off>
            // Fire-and-forget como WIND. Cualquier valor distinto de
            // "off" se trata como "on" (default ON, fail-open hacia
            // visualizar). Tokens malformados se ignoran y dejan el
            // flag como estaba.
            std::string val;
            if (iss >> val) {
                g_smoke_virtual_activo = (val != "off");
            }
        } else if (cmd == "QUADRANTS") {
            // Snapshot de la rejilla + ids activos. CSV en una sola línea
            // por simplicidad de parsing en cliente.
            // world.cuadrantes_x / z son uint8_t → cast a unsigned para
            // imprimir como número (sin cast salen como char).
            std::cout << "QUADRANTS"
                      << " qx="     << static_cast<unsigned>(world.cuadrantes_x)
                      << " qz="     << static_cast<unsigned>(world.cuadrantes_z)
                      << " tam_x="  << CELDAS_QUAD_X
                      << " tam_z="  << CELDAS_QUAD_Z
                      << " activos=";
            bool primero = true;
            for (uint32_t id : sim.activos()) {
                if (!primero) std::cout << ",";
                std::cout << id;
                primero = false;
            }
            std::cout << "\n";
            std::cout.flush();
        } else if (cmd == "FUEL_MAP") {
            // Dumpea el mapa estático de fuel_coefficient.
            // Reconstruye el grid global (W × H) leyendo cada cuadrante
            // y copiando los CELDAS_QUAD_X × CELDAS_QUAD_Z floats a su
            // posición en el grid. Cuantiza a uint8 y emite en hex.
            //
            // Coste: una sola pasada de O(W*H). Pensado para llamarse
            // una vez al arrancar el cliente, no por tick. Fuera del
            // bucle paralelo del solver, así que no afecta a la
            // latencia del tick.
            const int W = world.width_metros;
            const int H = world.depth_metros;
            std::vector<uint8_t> mapa(static_cast<size_t>(W) * H, 0);
            for (const Cuadrante& c : world.cuadrantes) {
                const int ox = static_cast<int>(c.origen.x);
                const int oz = static_cast<int>(c.origen.z);
                for (int cz = 0; cz < CELDAS_QUAD_Z; ++cz) {
                    for (int cx = 0; cx < CELDAS_QUAD_X; ++cx) {
                        const int wx = ox + cx;
                        const int wz = oz + cz;
                        if (wx < 0 || wx >= W || wz < 0 || wz >= H) continue;
                        const float f = c.fuel_coefficient[cz * CELDAS_QUAD_X + cx];
                        const float clamped = std::max(0.0f, std::min(1.0f, f));
                        mapa[wz * W + wx] = static_cast<uint8_t>(clamped * 255.0f + 0.5f);
                    }
                }
            }
            std::cout << "FUEL_MAP_HEADER w=" << W << " h=" << H << "\n";
            // Una sola línea hex; cada byte ocupa 2 chars. Suficientemente
            // rápido en cliente con bytes.fromhex().
            static const char HEX[] = "0123456789abcdef";
            std::string out;
            out.reserve(static_cast<size_t>(W) * H * 2);
            for (uint8_t b : mapa) {
                out.push_back(HEX[b >> 4]);
                out.push_back(HEX[b & 0x0F]);
            }
            std::cout << out << "\n";
            std::cout << "FUEL_MAP_DONE\n";
            std::cout.flush();
        } else if (cmd == "STATS") {
            const auto& p = sim.profile();
            std::cout << "STATS"
                      << " ticks="         << p.ticks
                      << " viento="        << p.viento
                      << " buoyancy="      << p.buoyancy
                      << " presion="       << p.presion
                      << " adveccion="     << p.adveccion
                      << " reaccion="      << p.reaccion
                      << " sostener="      << p.sostener
                      << " halos="         << p.halos
                      << " desact="        << p.desact
                      << " act="           << p.act
                      << " presion_iters=" << p.presion_iters
                      << " presion_calls=" << p.presion_calls
                      << "\n";
            std::cout.flush();
        } else if (cmd == "PHYSICS_MODE") {
            // Cabecera: PHYSICS_MODE <surface|volumetric>
            // Fija el modo de física. Solo afecta a los cuadrantes que se
            // activen DESPUÉS (la API hace PHYSICS_MODE + RESET para limpio).
            // Cualquier valor distinto de "volumetric" se trata como surface
            // (fail hacia el modo del producto). Tokens malformados se ignoran.
            std::string val;
            if (iss >> val) {
                sim.set_modo((val == "volumetric" || val == "volumetrico")
                                 ? ModoFisica::VOLUMETRICO
                                 : ModoFisica::SUPERFICIE);
            }
            std::cout << "MODE "
                      << (sim.modo() == ModoFisica::SUPERFICIE ? "surface" : "volumetric")
                      << "\n";
            std::cout.flush();
        } else if (cmd == "SURFACE_LAYERS") {
            // Cabecera: SURFACE_LAYERS <N>. Nº de capas de aire vivas sobre la
            // superficie en modo superficie. Solo afecta a cuadrantes
            // activados después. Responde con el valor efectivo.
            int k = 0;
            if (iss >> k) sim.set_capas_aire(k);
            std::cout << "SURFACE_LAYERS " << sim.capas_aire() << "\n";
            std::cout.flush();
        } else if (cmd == "MODE") {
            // Consulta el modo de física activo. Pensado para que la
            // API exponga el modo sin tener que recordarlo por su lado.
            std::cout << "MODE "
                      << (sim.modo() == ModoFisica::SUPERFICIE ? "surface" : "volumetric")
                      << "\n";
            std::cout.flush();
        } else if (cmd == "QUIT") {
            break;
        }
        // comandos no reconocidos: se ignoran silenciosamente
    }

    return 0;
}
