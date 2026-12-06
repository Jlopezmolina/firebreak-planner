#pragma once

#include "celda.h"

#include <array>
#include <cstdint>
#include <vector>

// Tamaño del grid local de un cuadrante. Estos valores son fijos y deben
// coincidir con los del world.dat generado por tools/build_world.py.
constexpr int CELDAS_QUAD_X = 50;
constexpr int CELDAS_QUAD_Z = 50;
constexpr int NIVELES_Y     = 20;
constexpr int CELDAS_SUPERFICIE = CELDAS_QUAD_X * CELDAS_QUAD_Z;
constexpr int CELDAS_VOLUMEN    = CELDAS_QUAD_X * CELDAS_QUAD_Z * NIVELES_Y;

// Grid 3D fijo de un cuadrante. Mantiene la misma interfaz que el `Grid`
// monolítico antiguo (sizeX, sizeY, sizeZ, get, isValid) para que las
// cabeceras de física existentes (buoyancy, reaccion, adveccion, presion)
// sigan funcionando sin cambios.
//
// Convenio de ejes:
//   sizeX = CELDAS_QUAD_X = 50  → world X (horizontal)
//   sizeY = CELDAS_QUAD_Z = 50  → world Z (horizontal)
//   sizeZ = NIVELES_Y     = 20  → vertical (la física asume Z = vertical)
struct SubGrid {
    static constexpr int sizeX = CELDAS_QUAD_X;
    static constexpr int sizeY = CELDAS_QUAD_Z;
    static constexpr int sizeZ = NIVELES_Y;
    static constexpr std::size_t total =
        static_cast<std::size_t>(sizeX) * sizeY * sizeZ;

    std::vector<Celda> cells;  // vacío hasta inicializar()

    void inicializar() { cells.assign(total, Celda{}); }
    bool inicializado() const { return cells.size() == total; }

    Celda& get(int x, int y, int z) { return cells[index(x, y, z)]; }
    const Celda& get(int x, int y, int z) const { return cells[index(x, y, z)]; }
    bool isValid(int x, int y, int z) const {
        return x >= 0 && x < sizeX && y >= 0 && y < sizeY && z >= 0 && z < sizeZ;
    }

private:
    static int index(int x, int y, int z) {
        return x + sizeX * (y + sizeY * z);
    }
};

// Estado de procesamiento de un cuadrante.
//
//   INACTIVO — no se procesa, sus celdas dinámicas no existen en RAM.
//   ACTIVO   — se procesa en cada tick.
//   HALO     — borde compartido con cuadrante activo, se procesa para evitar
//              discontinuidades físicas en las fronteras.
enum class EstadoCuadrante {
    INACTIVO,
    ACTIVO,
    HALO
};

// Cuadrante: bloque de 50×50×20 celdas con datos estáticos cargados de
// world.dat y un grid 3D dinámico que solo se rellena al activarse.
struct Cuadrante {
    uint32_t id = 0;
    Vec2     origen;                 // coordenada mundial del origen (m)
    float    pendiente_media = 0.0f;
    Vec2     pendiente_dir;          // gradiente medio del DEM (XZ)
    std::vector<uint32_t> vecinos;   // ids de cuadrantes adyacentes (Moore)

    EstadoCuadrante estado = EstadoCuadrante::INACTIVO;

    // Datos estáticos por celda de superficie. Cargados de world.dat.
    // Indexado como [cz * CELDAS_QUAD_X + cx].
    std::array<uint8_t, CELDAS_SUPERFICIE> y_superficie{};
    std::array<float,   CELDAS_SUPERFICIE> fuel_coefficient{};

    // Grid 3D dinámico (SubGrid). Vacío hasta que el cuadrante pase a ACTIVO.
    // Mapeo de coordenadas:
    //   SubGrid.x = world X horizontal  (0..CELDAS_QUAD_X-1)
    //   SubGrid.y = world Z horizontal  (0..CELDAS_QUAD_Z-1)
    //   SubGrid.z = nivel vertical      (0..NIVELES_Y-1)
    // El eje vertical se llama "z" en SubGrid para que las cabeceras de física
    // (buoyancy/adveccion/presion) que asumen Z=vertical sigan operando sin
    // cambios.
    SubGrid grid;
};
