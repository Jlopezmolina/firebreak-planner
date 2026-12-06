#pragma once

// Estado físico posible de una celda dentro del motor.
//
//   AIR     — celda por encima de la superficie. Transporta calor y humo. No arde.
//   FUEL    — celda de superficie con combustible. Arde si la temperatura supera el umbral.
//   BURNING — ardiendo activamente. Emite calor a vecinos.
//   SMOKE   — combustible agotado. Solo transporta.
//   EMPTY   — celda inerte (modo superficie). El solver no la toca: ni
//             reacciona, ni transporta calor/humo, ni se emite al cliente. Es
//             el estado del aire cuando la física volumétrica está apagada.
//   CORTAFUEGOS — celda de superficie despejada por un cortafuegos.
//             Suelo sin combustible: no arde nunca. Es inerte para el solver
//             (igual que EMPTY: no transporta calor ni participa en el fluido),
//             PERO sí se emite al cliente para poder verla y para medir la
//             contención del fuego. Una celda FUEL pasa a CORTAFUEGOS al
//             pintarla con intensidad 1.0.
//
// En modo volumétrico toda celda de un cuadrante activo representa volumen
// físico real (AIR/FUEL/BURNING/SMOKE). EMPTY y CORTAFUEGOS se añaden al final
// del enum para no alterar los ordinales existentes.
enum class EstadoCelda {
    AIR,
    FUEL,
    BURNING,
    SMOKE,
    EMPTY,
    CORTAFUEGOS
};

// Una celda inerte no participa en el fluido (advección/presión): campo a 0,
// sin advectar, sin corrección de velocidad. EMPTY (aire apagado en superficie)
// y CORTAFUEGOS (suelo despejado) lo son. La diferencia entre ambas es de
// emisión al cliente, no de física: ver el serializador en main.cpp.
inline bool es_inerte(EstadoCelda s) {
    return s == EstadoCelda::EMPTY || s == EstadoCelda::CORTAFUEGOS;
}

struct Vec3 {
    float x = 0.0f;
    float y = 0.0f;
    float z = 0.0f;
};

struct Vec2 {
    float x = 0.0f;
    float z = 0.0f;
};

// Una celda del grid volumétrico. Solo datos, sin lógica.
struct Celda {
    Vec3  velocity;                    // velocidad del aire (m/s)
    float pressure         = 0.0f;     // presión del fluido (Pa)
    float density          = 0.0f;     // densidad del humo (kg/m³)
    float temperature      = 0.0f;     // temperatura (°C)
    float reaction         = 0.0f;     // coordenada de reacción Y ∈ [0, 1]
    float fuel_coefficient = 1.0f;     // 1.0 = arde normal, 0.0 = no arde

    EstadoCelda state = EstadoCelda::AIR;
};
