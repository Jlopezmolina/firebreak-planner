#pragma once

#include "cuadrante.h"

#include <cstdint>
#include <cstring>
#include <fstream>
#include <ios>
#include <stdexcept>
#include <string>
#include <vector>

// WorldData — datos estáticos del mundo cargados de data/world.dat.
//
// Formato binario little-endian (sin padding) — debe coincidir exactamente
// con tools/build_world.py:
//
//   HEADER (13 bytes):
//     4s  magic = "WLD1"
//     u16 width_metros, depth_metros
//     u8  cuadrantes_x, cuadrantes_z
//     u8  celdas_por_cuadrante_x, celdas_por_cuadrante_z, niveles_y
//
//   Por cada cuadrante (en orden id ascendente):
//     u32  id
//     f32  origen_x, origen_z
//     f32  pendiente_media, pendiente_dir_x, pendiente_dir_z
//     u8   num_vecinos
//     u32  vecinos[num_vecinos]
//     Por cada celda (cz outer, cx inner):
//       u8   y_superficie
//       f32  fuel_coefficient
struct WorldData {
    static constexpr char MAGIC[4] = {'W', 'L', 'D', '1'};

    uint16_t width_metros = 0;
    uint16_t depth_metros = 0;
    uint8_t  cuadrantes_x = 0;
    uint8_t  cuadrantes_z = 0;
    uint8_t  celdas_por_cuadrante_x = 0;
    uint8_t  celdas_por_cuadrante_z = 0;
    uint8_t  niveles_y = 0;

    std::vector<Cuadrante> cuadrantes;

    static WorldData cargar(const std::string& ruta);
};

namespace world_detail {

inline void leer(std::istream& in, void* dst, std::size_t n) {
    in.read(static_cast<char*>(dst), static_cast<std::streamsize>(n));
    if (!in) {
        throw std::runtime_error("world.dat: lectura truncada");
    }
}

template <typename T>
inline T leer_valor(std::istream& in) {
    T v{};
    leer(in, &v, sizeof(T));
    return v;
}

}  // namespace world_detail

inline WorldData WorldData::cargar(const std::string& ruta) {
    std::ifstream in(ruta, std::ios::binary);
    if (!in) {
        throw std::runtime_error("world.dat: no se pudo abrir '" + ruta + "'");
    }

    using world_detail::leer;
    using world_detail::leer_valor;

    WorldData w;

    char magic[4];
    leer(in, magic, 4);
    if (std::memcmp(magic, WorldData::MAGIC, 4) != 0) {
        throw std::runtime_error("world.dat: magic incorrecto");
    }

    w.width_metros = leer_valor<uint16_t>(in);
    w.depth_metros = leer_valor<uint16_t>(in);
    w.cuadrantes_x = leer_valor<uint8_t>(in);
    w.cuadrantes_z = leer_valor<uint8_t>(in);
    w.celdas_por_cuadrante_x = leer_valor<uint8_t>(in);
    w.celdas_por_cuadrante_z = leer_valor<uint8_t>(in);
    w.niveles_y = leer_valor<uint8_t>(in);

    if (w.celdas_por_cuadrante_x != CELDAS_QUAD_X ||
        w.celdas_por_cuadrante_z != CELDAS_QUAD_Z ||
        w.niveles_y != NIVELES_Y) {
        throw std::runtime_error(
            "world.dat: dimensiones de cuadrante no coinciden con las del binario");
    }

    const std::size_t total = static_cast<std::size_t>(w.cuadrantes_x) *
                              static_cast<std::size_t>(w.cuadrantes_z);
    w.cuadrantes.resize(total);

    for (std::size_t i = 0; i < total; ++i) {
        Cuadrante& c = w.cuadrantes[i];
        c.id = leer_valor<uint32_t>(in);
        c.origen.x = leer_valor<float>(in);
        c.origen.z = leer_valor<float>(in);
        c.pendiente_media = leer_valor<float>(in);
        c.pendiente_dir.x = leer_valor<float>(in);
        c.pendiente_dir.z = leer_valor<float>(in);

        const uint8_t n_vec = leer_valor<uint8_t>(in);
        c.vecinos.resize(n_vec);
        if (n_vec > 0) {
            leer(in, c.vecinos.data(), sizeof(uint32_t) * n_vec);
        }

        for (int idx = 0; idx < CELDAS_SUPERFICIE; ++idx) {
            c.y_superficie[idx] = leer_valor<uint8_t>(in);
            c.fuel_coefficient[idx] = leer_valor<float>(in);
        }
    }

    in.peek();
    if (!in.eof()) {
        throw std::runtime_error("world.dat: bytes sobrantes al final del fichero");
    }

    return w;
}
