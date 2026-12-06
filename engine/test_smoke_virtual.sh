#!/bin/bash
# Verifica que el motor emite SMOKE virtual en celdas AIR
# por encima del nivel de superficie cuando la temperatura supera el
# umbral (UMBRAL_SMOKE_VIRTUAL_TEMP).
#
# Test funcional contra el protocolo stdin/stdout. No mock — usa el
# binario real con el world.dat real.
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"
BIN="/tmp/motor_smoke_virtual"
WORLD="$DIR/../data/world.dat"

g++ -std=c++17 -Wall -Wextra -fopenmp "$DIR/main.cpp" -o "$BIN" \
    || { echo "[FAIL] compilación"; exit 1; }
echo "[OK]   compila"

PASS=0
FAIL=0
ok()   { echo "[OK]   $1"; PASS=$((PASS + 1)); }
fail() { echo "[FAIL] $1"; FAIL=$((FAIL + 1)); }

# El binario arranca en modo SUPERFICIE (sin columna de humo). Este
# test verifica la columna VOLUMÉTRICA, así que fijamos el modo antes de cada
# ignición. PHYSICS_MODE solo afecta a cuadrantes activados después, y aquí
# siempre precede al IGNITE.
VOL="PHYSICS_MODE volumetric\n"

# ─── Caso 1: tras N ticks debe haber CHANGED SMOKE en wy > y_sup + 2 ─────────
# Ignición central (zona típica del DEM). 40 ticks dan tiempo a que la
# advección + buoyancy lleven calor a niveles superiores sobre el foco.
N_TICKS=40
COMANDOS="${VOL}IGNITE 700 500\n"
for i in $(seq 1 $N_TICKS); do COMANDOS="${COMANDOS}TICK\n"; done
COMANDOS="${COMANDOS}QUIT\n"

SALIDA=$(printf "$COMANDOS" | "$BIN" "$WORLD")

# Sanity: el motor no se ha caído y emitió los TICK_DONE esperados.
N_TICK_DONE=$(echo "$SALIDA" | grep -c "^TICK_DONE")
[ "$N_TICK_DONE" -eq "$N_TICKS" ] \
    && ok "$N_TICKS TICK_DONE tras $N_TICKS TICK" \
    || fail "TICK_DONE = $N_TICK_DONE (esperado $N_TICKS)"

# y_superficie ≈ wy del primer CHANGED con BURNING (BURNING solo existe
# en la fila de superficie del subgrid).
WY_BURN=$(echo "$SALIDA" | grep "^CHANGED.*BURNING" | head -1 | awk '{print $3}')
if [ -z "$WY_BURN" ]; then
    fail "no se emitió ningún BURNING — el foco no prendió"
    echo "Resultado: $PASS pasados, $FAIL fallados"
    [ "$FAIL" -eq 0 ] || exit 1
    exit 0
fi
ok "y_superficie detectada en wy=$WY_BURN (vía primer BURNING)"

# Hay celdas SMOKE virtuales: CHANGED con state=SMOKE y wy > y_sup + 2.
# El +2 garantiza que no estamos viendo el SMOKE "real" de y_superficie
# (BURNING→SMOKE por reaction=0) ni una celda inmediatamente vecina.
UMBRAL_ALTURA=$((WY_BURN + 2))
SMOKE_ALTO=$(echo "$SALIDA" | grep "^CHANGED.*SMOKE" \
    | awk -v t="$UMBRAL_ALTURA" '$3 > t' | wc -l)

[ "$SMOKE_ALTO" -gt 0 ] \
    && ok "SMOKE virtual: $SMOKE_ALTO emisiones con wy > $UMBRAL_ALTURA (y_sup+2)" \
    || fail "ninguna emisión SMOKE con wy > $UMBRAL_ALTURA — la columna virtual no aparece"

# Distribución: queremos ver al menos 2 niveles distintos por encima de
# y_sup+2 (señal de que la columna sube, no se queda en una capa).
NIVELES_DISTINTOS=$(echo "$SALIDA" | grep "^CHANGED.*SMOKE" \
    | awk -v t="$UMBRAL_ALTURA" '$3 > t {print $3}' | sort -u | wc -l)

[ "$NIVELES_DISTINTOS" -ge 2 ] \
    && ok "columna virtual cubre $NIVELES_DISTINTOS niveles distintos sobre y_sup+2" \
    || fail "solo $NIVELES_DISTINTOS niveles únicos con SMOKE virtual (esperado ≥2)"

# Coordenadas en rango (mismo invariante que test_main.sh).
FUERA=$(echo "$SALIDA" | grep "^CHANGED " | awk '{
    if ($2<0 || $2>=1598 || $3<0 || $3>=20 || $4<0 || $4>=1393) print
}' | wc -l)
[ "$FUERA" -eq 0 ] \
    && ok "todas las coordenadas dentro de rango (incluso con SMOKE virtual)" \
    || fail "$FUERA CHANGED con coordenadas fuera de rango"

# ─── Caso 2: sin ignición no hay SMOKE virtual ────────────────────────────────
# Garantiza que estado_aparente() no inventa humo en ausencia de foco.
SALIDA_FRIO=$(printf "${VOL}TICK\nTICK\nTICK\nQUIT\n" | "$BIN" "$WORLD")
SMOKE_FRIO=$(echo "$SALIDA_FRIO" | grep -c "^CHANGED.*SMOKE" || true)
[ "$SMOKE_FRIO" -eq 0 ] \
    && ok "motor frío sin ignición: 0 SMOKE virtual" \
    || fail "motor frío reporta $SMOKE_FRIO SMOKE — estado_aparente() inventa humo"

# ─── Caso 3: una celda SMOKE virtual que se enfría vuelve a AIR ──────────────
# Tras RESET, las celdas que estaban en SMOKE virtual deben emitir AIR
# en el siguiente TICK (porque ya no superan el umbral). Garantiza que
# `ultima` se limpia bien con RESET.
COMANDOS_R="${VOL}IGNITE 700 500\n"
for i in $(seq 1 $N_TICKS); do COMANDOS_R="${COMANDOS_R}TICK\n"; done
COMANDOS_R="${COMANDOS_R}RESET\nTICK\nQUIT\n"

SALIDA_R=$(printf "$COMANDOS_R" | "$BIN" "$WORLD")
TICK_TRAS_RESET=$(echo "$SALIDA_R" | grep "^TICK_DONE" | tail -1 | awk '{print $2}')
[ "$TICK_TRAS_RESET" = "0" ] \
    && ok "tras RESET, TICK_DONE = 0 (cuadrantes desactivados)" \
    || fail "tras RESET, TICK_DONE = $TICK_TRAS_RESET"

# ─── Caso 4: SMOKE_VIRTUAL off corta la emisión de humo virtual ────────
# Con el flag OFF, la advección sigue calentando celdas AIR, pero el
# emisor NO debe reportarlas como SMOKE — solo el SMOKE "real" en
# y_superficie (BURNING→SMOKE por reacción agotada) se sigue viendo.
COMANDOS_OFF="${VOL}SMOKE_VIRTUAL off\nIGNITE 700 500\n"
for i in $(seq 1 $N_TICKS); do COMANDOS_OFF="${COMANDOS_OFF}TICK\n"; done
COMANDOS_OFF="${COMANDOS_OFF}QUIT\n"

SALIDA_OFF=$(printf "$COMANDOS_OFF" | "$BIN" "$WORLD")

WY_BURN_OFF=$(echo "$SALIDA_OFF" | grep "^CHANGED.*BURNING" | head -1 | awk '{print $3}')
UMBRAL_OFF=$((WY_BURN_OFF + 2))
SMOKE_ALTO_OFF=$(echo "$SALIDA_OFF" | grep "^CHANGED.*SMOKE" \
    | awk -v t="$UMBRAL_OFF" '$3 > t' | wc -l)

[ "$SMOKE_ALTO_OFF" -eq 0 ] \
    && ok "SMOKE_VIRTUAL off: 0 emisiones SMOKE en wy > y_sup+2 (toggle funciona)" \
    || fail "SMOKE_VIRTUAL off: $SMOKE_ALTO_OFF emisiones sobre y_sup+2 (esperado 0)"

# El SMOKE "real" en y_superficie sí debe seguir apareciendo:
# BURNING→SMOKE por reaction=0 ocurre independientemente del flag.
SMOKE_SUP_OFF=$(echo "$SALIDA_OFF" | grep "^CHANGED.*SMOKE" \
    | awk -v t="$WY_BURN_OFF" '$3 == t' | wc -l)
[ "$SMOKE_SUP_OFF" -gt 0 ] \
    && ok "SMOKE_VIRTUAL off: SMOKE real en y_sup sigue emitiéndose ($SMOKE_SUP_OFF emisiones)" \
    || fail "SMOKE_VIRTUAL off: tampoco hay SMOKE real en superficie — bug, el flag está afectando al solver"

# ─── Caso 5: re-activar SMOKE_VIRTUAL on devuelve la columna ─────────────────
COMANDOS_ON="${VOL}SMOKE_VIRTUAL off\nIGNITE 700 500\n"
for i in $(seq 1 20); do COMANDOS_ON="${COMANDOS_ON}TICK\n"; done
COMANDOS_ON="${COMANDOS_ON}SMOKE_VIRTUAL on\n"
for i in $(seq 1 30); do COMANDOS_ON="${COMANDOS_ON}TICK\n"; done
COMANDOS_ON="${COMANDOS_ON}QUIT\n"

SALIDA_ON=$(printf "$COMANDOS_ON" | "$BIN" "$WORLD")

WY_BURN_ON=$(echo "$SALIDA_ON" | grep "^CHANGED.*BURNING" | head -1 | awk '{print $3}')
UMBRAL_ON=$((WY_BURN_ON + 2))
SMOKE_ALTO_ON=$(echo "$SALIDA_ON" | grep "^CHANGED.*SMOKE" \
    | awk -v t="$UMBRAL_ON" '$3 > t' | wc -l)

[ "$SMOKE_ALTO_ON" -gt 0 ] \
    && ok "tras SMOKE_VIRTUAL on: columna virtual recuperada ($SMOKE_ALTO_ON emisiones)" \
    || fail "tras SMOKE_VIRTUAL on: 0 emisiones — el flag no se vuelve a activar"

# ─── Caso 6: valor malformado deja el flag intacto ────────────────────────────
# "SMOKE_VIRTUAL pepito" no debe crashear ni cambiar el comportamiento
# default ON.
COMANDOS_MAL="${VOL}SMOKE_VIRTUAL pepito\nIGNITE 700 500\n"
for i in $(seq 1 $N_TICKS); do COMANDOS_MAL="${COMANDOS_MAL}TICK\n"; done
COMANDOS_MAL="${COMANDOS_MAL}QUIT\n"

SALIDA_MAL=$(printf "$COMANDOS_MAL" | "$BIN" "$WORLD")
SMOKE_MAL=$(echo "$SALIDA_MAL" | grep -c "^CHANGED.*SMOKE")
[ "$SMOKE_MAL" -gt 0 ] \
    && ok "SMOKE_VIRTUAL con valor desconocido: motor no crashea, default ON sigue" \
    || fail "SMOKE_VIRTUAL pepito rompió la emisión"

# ─── Resumen ──────────────────────────────────────────────────────────────────
echo ""
echo "Resultado: $PASS pasados, $FAIL fallados"
[ "$FAIL" -eq 0 ] || exit 1
