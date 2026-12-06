#include "world.h"

#include <cassert>
#include <iostream>
#include <set>
#include <string>

namespace {

constexpr int EXPECTED_WIDTH       = 1598;
constexpr int EXPECTED_DEPTH       = 1393;
constexpr int EXPECTED_QX          = 32;
constexpr int EXPECTED_QZ          = 28;
constexpr int EXPECTED_TOTAL_QUAD  = EXPECTED_QX * EXPECTED_QZ;  // 896

int passed = 0;
int failed = 0;

void check(bool cond, const std::string& nombre) {
    if (cond) {
        std::cout << "[OK]   " << nombre << "\n";
        ++passed;
    } else {
        std::cout << "[FAIL] " << nombre << "\n";
        ++failed;
    }
}

void test_header(const WorldData& w) {
    check(w.width_metros == EXPECTED_WIDTH,           "header: width_metros");
    check(w.depth_metros == EXPECTED_DEPTH,           "header: depth_metros");
    check(w.cuadrantes_x == EXPECTED_QX,              "header: cuadrantes_x");
    check(w.cuadrantes_z == EXPECTED_QZ,              "header: cuadrantes_z");
    check(w.celdas_por_cuadrante_x == CELDAS_QUAD_X,  "header: celdas_por_cuadrante_x");
    check(w.celdas_por_cuadrante_z == CELDAS_QUAD_Z,  "header: celdas_por_cuadrante_z");
    check(w.niveles_y == NIVELES_Y,                   "header: niveles_y");
}

void test_total_cuadrantes(const WorldData& w) {
    check(static_cast<int>(w.cuadrantes.size()) == EXPECTED_TOTAL_QUAD,
          "total cuadrantes = 896");
}

void test_ids_secuenciales(const WorldData& w) {
    bool ok = true;
    for (std::size_t i = 0; i < w.cuadrantes.size(); ++i) {
        if (w.cuadrantes[i].id != i) { ok = false; break; }
    }
    check(ok, "ids secuenciales");
}

void test_origen(const WorldData& w) {
    bool ok = true;
    const int n_qx = w.cuadrantes_x;
    for (const auto& c : w.cuadrantes) {
        const int qx = static_cast<int>(c.id) % n_qx;
        const int qz = static_cast<int>(c.id) / n_qx;
        if (c.origen.x != static_cast<float>(qx * 50) ||
            c.origen.z != static_cast<float>(qz * 50)) {
            ok = false;
            break;
        }
    }
    check(ok, "origen = (qx*50, qz*50)");
}

void test_vecinos_esquinas(const WorldData& w) {
    const int n_qx = w.cuadrantes_x;
    const int n_qz = w.cuadrantes_z;
    const std::size_t inferior_derecha = (n_qz - 1) * n_qx + (n_qx - 1);
    check(w.cuadrantes.front().vecinos.size() == 3,
          "esquina superior izquierda → 3 vecinos");
    check(w.cuadrantes[inferior_derecha].vecinos.size() == 3,
          "esquina inferior derecha → 3 vecinos");
}

void test_vecinos_borde(const WorldData& w) {
    // (qx=5, qz=0) borde superior, no esquina
    check(w.cuadrantes[5].vecinos.size() == 5,
          "borde no esquina → 5 vecinos");
}

void test_vecinos_interior(const WorldData& w) {
    const int n_qx = w.cuadrantes_x;
    const std::size_t idx = 5 * n_qx + 5;  // (qx=5, qz=5)
    check(w.cuadrantes[idx].vecinos.size() == 8,
          "interior → 8 vecinos");
}

void test_vecinos_validos(const WorldData& w) {
    const std::size_t total = w.cuadrantes.size();
    bool ok = true;
    for (const auto& c : w.cuadrantes) {
        std::set<uint32_t> unicos(c.vecinos.begin(), c.vecinos.end());
        if (unicos.size() != c.vecinos.size()) { ok = false; break; }
        for (uint32_t v : c.vecinos) {
            if (v >= total || v == c.id) { ok = false; break; }
        }
        if (!ok) break;
    }
    check(ok, "vecinos: sin duplicados, en rango, distintos del id propio");
}

void test_y_superficie_rango(const WorldData& w) {
    bool ok = true;
    for (const auto& c : w.cuadrantes) {
        for (uint8_t ys : c.y_superficie) {
            if (ys >= NIVELES_Y) { ok = false; break; }
        }
        if (!ok) break;
    }
    check(ok, "y_superficie ∈ [0, niveles_y)");
}

// El fuel_coefficient se deriva de la clasificación
// hiperespectral en data/hyperspectral/color-*.png — ya no es uniforme.
// Los tests pasan a verificar las propiedades estructurales que sí
// deben cumplirse en cualquier world.dat válido:
//   - todo fuel en [0, 1]
//   - existe variación (no es uniforme)
//   - cada celda válida (dentro del DEM) coincide con uno de los valores
//     discretos del MAPEO_ESPECIES de tools/build_world.py.

void test_fuel_en_rango(const WorldData& w) {
    bool ok = true;
    for (const auto& c : w.cuadrantes) {
        for (float fc : c.fuel_coefficient) {
            if (fc < 0.0f || fc > 1.0f) { ok = false; break; }
        }
        if (!ok) break;
    }
    check(ok, "fuel_coefficient ∈ [0, 1] en todas las celdas");
}

void test_fuel_no_uniforme(const WorldData& w) {
    // Debe haber al menos dos valores distintos — si todo es igual,
    // build_world.py no aplicó la clasificación hiperespectral o
    // las imágenes color-*.png no se procesaron.
    std::set<float> valores;
    for (const auto& c : w.cuadrantes) {
        for (float fc : c.fuel_coefficient) {
            valores.insert(fc);
            if (valores.size() >= 3) break;  // suficiente con 3 distintos
        }
        if (valores.size() >= 3) break;
    }
    check(valores.size() >= 2,
          "fuel_coefficient tiene variación (≥2 valores distintos)");
}

void test_fuel_valores_canon(const WorldData& w) {
    // Conjunto de valores legítimos según MAPEO_ESPECIES en build_world.py.
    // Si build_world.py añade un nuevo fuel, actualizar este set.
    const std::set<float> permitidos = {
        0.00f, 0.40f, 0.50f, 0.55f, 0.90f, 0.95f,
    };
    bool ok = true;
    float intruso = -1.0f;
    for (const auto& c : w.cuadrantes) {
        for (float fc : c.fuel_coefficient) {
            if (!permitidos.count(fc)) {
                ok = false;
                intruso = fc;
                break;
            }
        }
        if (!ok) break;
    }
    if (!ok) {
        std::cerr << "    valor intruso: " << intruso << "\n";
    }
    check(ok, "fuel_coefficient ∈ valores canon de MAPEO_ESPECIES");
}

}  // namespace

int main(int argc, char** argv) {
    const std::string ruta = (argc >= 2) ? argv[1] : "data/world.dat";

    WorldData w;
    try {
        w = WorldData::cargar(ruta);
    } catch (const std::exception& e) {
        std::cerr << "Error cargando '" << ruta << "': " << e.what() << "\n";
        return 1;
    }

    test_header(w);
    test_total_cuadrantes(w);
    test_ids_secuenciales(w);
    test_origen(w);
    test_vecinos_esquinas(w);
    test_vecinos_borde(w);
    test_vecinos_interior(w);
    test_vecinos_validos(w);
    test_y_superficie_rango(w);
    test_fuel_en_rango(w);
    test_fuel_no_uniforme(w);
    test_fuel_valores_canon(w);

    std::cout << "\nResultado: " << passed << " pasados, " << failed << " fallados\n";
    return failed == 0 ? 0 : 1;
}
