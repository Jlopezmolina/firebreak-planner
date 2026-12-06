#!/bin/bash
# Compila el motor (main.cpp) y verifica el protocolo stdin/stdout.
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"
BIN="/tmp/motor"
WORLD="$DIR/../data/world.dat"

g++ -std=c++17 -Wall -Wextra -fopenmp "$DIR/main.cpp" -o "$BIN" || { echo "[FAIL] compilación"; exit 1; }
echo "[OK]   compila"

PASS=0
FAIL=0
ok()   { echo "[OK]   $1"; PASS=$((PASS + 1)); }
fail() { echo "[FAIL] $1"; FAIL=$((FAIL + 1)); }

# ─── Caso 1: IGNITE en cuadrante (5,5), dos ticks ────────────────────────────
SALIDA=$(printf "IGNITE 275 275\nTICK\nTICK\nQUIT\n" | "$BIN" "$WORLD")

N_TICK_DONE=$(echo "$SALIDA" | grep -c "^TICK_DONE")
[ "$N_TICK_DONE" -eq 2 ] && ok "2 TICK_DONE para 2 TICK" || fail "TICK_DONE = $N_TICK_DONE (esperado 2)"

echo "$SALIDA" | grep -q "^CHANGED " && ok "se emiten líneas CHANGED" || fail "ninguna línea CHANGED"
echo "$SALIDA" | grep -q "BURNING" && ok "estado BURNING aparece en CHANGED" || fail "BURNING no aparece"

# Formato de TICK_DONE: número entero positivo
PRIMER_TICK_DONE=$(echo "$SALIDA" | grep "^TICK_DONE" | head -1 | awk '{print $2}')
[ "$PRIMER_TICK_DONE" -gt 0 ] && ok "TICK_DONE con N>0 ($PRIMER_TICK_DONE celdas)" || fail "TICK_DONE = $PRIMER_TICK_DONE"

# Formato de CHANGED: 6 campos (CHANGED x y z STATE TEMP)
CHANGED_BIEN=$(echo "$SALIDA" | grep "^CHANGED " | awk 'NF==6' | wc -l)
TOTAL_CHANGED=$(echo "$SALIDA" | grep -c "^CHANGED ")
[ "$CHANGED_BIEN" -eq "$TOTAL_CHANGED" ] && [ "$TOTAL_CHANGED" -gt 0 ] \
    && ok "todas las CHANGED tienen 6 campos ($TOTAL_CHANGED líneas)" \
    || fail "$CHANGED_BIEN/$TOTAL_CHANGED CHANGED con formato correcto"

# Coordenadas en rango: x ∈ [0, 1598), z ∈ [0, 1393), y ∈ [0, 20)
FUERA=$(echo "$SALIDA" | grep "^CHANGED " | awk '{
    if ($2<0 || $2>=1598 || $3<0 || $3>=20 || $4<0 || $4>=1393) print
}' | wc -l)
[ "$FUERA" -eq 0 ] && ok "todas las coordenadas dentro de rango" || fail "$FUERA CHANGED con coordenadas fuera de rango"

# ─── Caso 2: RESET vacía el estado ────────────────────────────────────────────
SALIDA_RESET=$(printf "IGNITE 275 275\nTICK\nRESET\nTICK\nQUIT\n" | "$BIN" "$WORLD")
TICK_DONE_TRAS_RESET=$(echo "$SALIDA_RESET" | grep "^TICK_DONE" | tail -1 | awk '{print $2}')
[ "$TICK_DONE_TRAS_RESET" = "0" ] && ok "tras RESET, TICK_DONE = 0" || fail "tras RESET, TICK_DONE = $TICK_DONE_TRAS_RESET (esperado 0)"

# ─── Caso 3: QUIT cierra limpio ───────────────────────────────────────────────
printf "QUIT\n" | "$BIN" "$WORLD" > /dev/null && ok "QUIT cierra con código 0" || fail "QUIT salió con error"

# ─── Caso 4: FIREBREAK_BATCH responde y procesa N celdas ───────────────
# Coordenadas mundiales (275, 275) están en el cuadrante (5,5), centro.
# Pintamos esa celda con intensidad=1: tras IGNITE en la misma celda + TICK,
# la celda viva queda en BURNING (ignite es posterior y manda), pero el motor
# debe responder FIREBREAK_DONE con N celdas procesadas.
SALIDA_FB=$(printf "FIREBREAK_BATCH 1.0 2\n275 275\n276 275\nQUIT\n" | "$BIN" "$WORLD")
echo "$SALIDA_FB" | grep -q "^FIREBREAK_DONE 2$" \
    && ok "FIREBREAK_DONE 2 tras 2 celdas" \
    || fail "no aparece FIREBREAK_DONE 2 (salida: $SALIDA_FB)"

# Lote vacío: N=0 debe responder FIREBREAK_DONE 0 sin leer líneas adicionales.
SALIDA_FB0=$(printf "FIREBREAK_BATCH 1.0 0\nQUIT\n" | "$BIN" "$WORLD")
echo "$SALIDA_FB0" | grep -q "^FIREBREAK_DONE 0$" \
    && ok "FIREBREAK_DONE 0 con lote vacío" \
    || fail "no aparece FIREBREAK_DONE 0 (salida: $SALIDA_FB0)"

# Pintar antes de IGNITE: si la celda pintada coincide con la encendida,
# IGNITE la pone BURNING (decisión: la motosierra no apaga incendios, pero
# tampoco impide encender después). El test sólo verifica que el comando
# se intercala bien con IGNITE y TICK sin romper nada.
SALIDA_FB_IG=$(printf "FIREBREAK_BATCH 1.0 1\n100 100\nIGNITE 275 275\nTICK\nQUIT\n" | "$BIN" "$WORLD")
echo "$SALIDA_FB_IG" | grep -q "^FIREBREAK_DONE 1$" \
    && ok "FIREBREAK_BATCH se intercala con IGNITE/TICK sin romper" \
    || fail "FIREBREAK_BATCH+IGNITE+TICK falla"
echo "$SALIDA_FB_IG" | grep -q "^TICK_DONE " \
    && ok "TICK sigue funcionando tras FIREBREAK_BATCH" \
    || fail "no hay TICK_DONE tras FIREBREAK_BATCH"

# Coordenadas fuera de mundo no deben crashear.
SALIDA_FB_OUT=$(printf "FIREBREAK_BATCH 1.0 1\n999999 999999\nQUIT\n" | "$BIN" "$WORLD")
echo "$SALIDA_FB_OUT" | grep -q "^FIREBREAK_DONE 1$" \
    && ok "FIREBREAK_BATCH con coordenadas fuera no crashea" \
    || fail "FIREBREAK_BATCH fuera-de-mundo falla"

# ─── Caso 5: FIREBREAK_UNDO_BATCH responde y procesa N celdas ──────────
# Tras pintar 2 celdas, deshacerlas debe responder FIREBREAK_UNDO_DONE 2.
SALIDA_FB_UNDO=$(printf "FIREBREAK_BATCH 1.0 2\n275 275\n276 275\nFIREBREAK_UNDO_BATCH 2\n275 275\n276 275\nQUIT\n" | "$BIN" "$WORLD")
echo "$SALIDA_FB_UNDO" | grep -q "^FIREBREAK_UNDO_DONE 2$" \
    && ok "FIREBREAK_UNDO_DONE 2 tras deshacer 2 celdas" \
    || fail "no aparece FIREBREAK_UNDO_DONE 2"

# Lote vacío de UNDO.
SALIDA_FB_UNDO0=$(printf "FIREBREAK_UNDO_BATCH 0\nQUIT\n" | "$BIN" "$WORLD")
echo "$SALIDA_FB_UNDO0" | grep -q "^FIREBREAK_UNDO_DONE 0$" \
    && ok "FIREBREAK_UNDO_DONE 0 con lote vacío" \
    || fail "no aparece FIREBREAK_UNDO_DONE 0"

# UNDO de celdas nunca pintadas: el motor no crashea, devuelve N procesadas
# (procesadas cuenta intentos válidos sintácticamente, no cambios efectivos).
SALIDA_FB_UNDO_NIL=$(printf "FIREBREAK_UNDO_BATCH 1\n100 100\nQUIT\n" | "$BIN" "$WORLD")
echo "$SALIDA_FB_UNDO_NIL" | grep -q "^FIREBREAK_UNDO_DONE 1$" \
    && ok "FIREBREAK_UNDO_BATCH celda nunca pintada no crashea" \
    || fail "FIREBREAK_UNDO_BATCH sobre nunca-pintada falla"

# Caso completo: ignite + tick + reset + tick — tras reset, TICK_DONE = 0.
# Comprueba que pintar previamente no rompe el reset (los SubGrids se
# vacían igual y los cuadrantes vuelven a INACTIVO).
SALIDA_RESET_FB=$(printf "FIREBREAK_BATCH 1.0 1\n100 100\nIGNITE 275 275\nTICK\nRESET\nTICK\nQUIT\n" | "$BIN" "$WORLD")
TICK_TRAS_RESET_FB=$(echo "$SALIDA_RESET_FB" | grep "^TICK_DONE" | tail -1 | awk '{print $2}')
[ "$TICK_TRAS_RESET_FB" = "0" ] \
    && ok "RESET tras pintar+ignite+tick sigue desactivando todo" \
    || fail "RESET tras pintar+ignite+tick deja TICK_DONE=$TICK_TRAS_RESET_FB"

# ─── Caso 6: WIND fija el viento y STATS incluye viento= ───────────────
# WIND no responde (sólo set), así que verificamos su efecto indirecto vía
# STATS: tras varios TICK con cuadrante activo, viento= acumula ns.
SALIDA_WIND=$(printf "IGNITE 275 275\nWIND 10 5\nTICK\nTICK\nSTATS\nQUIT\n" | "$BIN" "$WORLD")
LINEA_WIND_STATS=$(echo "$SALIDA_WIND" | grep "^STATS " | head -1)
echo "$LINEA_WIND_STATS" | grep -q "viento=" \
    && ok "STATS contiene campo viento=" \
    || fail "STATS no contiene viento="

VIENTO_NS=$(echo "$LINEA_WIND_STATS" | grep -oP 'viento=\K[0-9]+')
[ -n "$VIENTO_NS" ] && [ "$VIENTO_NS" -gt 0 ] \
    && ok "STATS reporta viento>0 tras 2 TICK con cuadrante activo" \
    || fail "viento=$VIENTO_NS (esperado > 0)"

# WIND sin argumentos (malformado) NO debe romper el bucle de comandos:
# el motor debe poder seguir procesando TICK después.
SALIDA_WIND_BAD=$(printf "IGNITE 275 275\nWIND\nTICK\nQUIT\n" | "$BIN" "$WORLD")
echo "$SALIDA_WIND_BAD" | grep -q "^TICK_DONE " \
    && ok "WIND malformado se ignora sin romper el motor" \
    || fail "WIND malformado rompe procesamiento posterior"

# ─── Caso 7: STATS expone perfil acumulado ─────────────────────────────
SALIDA_STATS=$(printf "IGNITE 275 275\nTICK\nTICK\nSTATS\nQUIT\n" | "$BIN" "$WORLD")
LINEA_STATS=$(echo "$SALIDA_STATS" | grep "^STATS " | head -1)
[ -n "$LINEA_STATS" ] && ok "STATS emite una línea de perfil" || fail "no aparece línea STATS"

# Cabeceras esperadas (todos los campos del Profile)
for CAMPO in ticks viento buoyancy presion adveccion reaccion sostener halos desact act presion_iters presion_calls; do
    echo "$LINEA_STATS" | grep -q "$CAMPO=" \
        && ok "STATS contiene $CAMPO=" \
        || fail "STATS no contiene $CAMPO="
done

# ticks=2 (dos TICK antes del STATS)
TICKS_STATS=$(echo "$LINEA_STATS" | grep -oP 'ticks=\K[0-9]+')
[ "$TICKS_STATS" = "2" ] && ok "STATS reporta ticks=2 tras 2 TICK" || fail "ticks=$TICKS_STATS (esperado 2)"

# Tras RESET, los acumuladores vuelven a 0
SALIDA_RESET_STATS=$(printf "IGNITE 275 275\nTICK\nRESET\nSTATS\nQUIT\n" | "$BIN" "$WORLD")
LINEA_RESET=$(echo "$SALIDA_RESET_STATS" | grep "^STATS " | head -1)
TICKS_RESET=$(echo "$LINEA_RESET" | grep -oP 'ticks=\K[0-9]+')
[ "$TICKS_RESET" = "0" ] && ok "STATS reporta ticks=0 tras RESET" || fail "ticks=$TICKS_RESET tras RESET (esperado 0)"

# ─── QUADRANTS: introspección de la rejilla y cuadrantes activos ───────
# Motor frío: QUADRANTS reporta la shape pero activos= vacío.
SALIDA_Q_FRIO=$(printf "QUADRANTS\nQUIT\n" | "$BIN" "$WORLD")
LINEA_Q_FRIO=$(echo "$SALIDA_Q_FRIO" | grep "^QUADRANTS " | head -1)
[ -n "$LINEA_Q_FRIO" ] && ok "QUADRANTS emite línea con motor frío" \
    || fail "QUADRANTS no emite nada"

QX=$(echo "$LINEA_Q_FRIO" | grep -oP 'qx=\K[0-9]+')
QZ=$(echo "$LINEA_Q_FRIO" | grep -oP 'qz=\K[0-9]+')
[ "$QX" -gt 0 ] && [ "$QZ" -gt 0 ] \
    && ok "QUADRANTS shape qx=$QX qz=$QZ (>0)" \
    || fail "shape de cuadrantes inválida: qx=$QX qz=$QZ"

TAM_X=$(echo "$LINEA_Q_FRIO" | grep -oP 'tam_x=\K[0-9]+')
TAM_Z=$(echo "$LINEA_Q_FRIO" | grep -oP 'tam_z=\K[0-9]+')
[ "$TAM_X" = "50" ] && [ "$TAM_Z" = "50" ] \
    && ok "QUADRANTS tam_x=tam_z=50 (CELDAS_QUAD)" \
    || fail "tam_x=$TAM_X tam_z=$TAM_Z (esperado 50)"

ACTIVOS_FRIO=$(echo "$LINEA_Q_FRIO" | grep -oP 'activos=\K[^ ]*')
[ -z "$ACTIVOS_FRIO" ] \
    && ok "QUADRANTS activos= vacío con motor frío" \
    || fail "motor frío reporta activos='$ACTIVOS_FRIO' (esperado vacío)"

# Tras IGNITE + TICK, al menos un cuadrante debe estar activo.
SALIDA_Q_VIVO=$(printf "IGNITE 275 275\nTICK\nQUADRANTS\nQUIT\n" | "$BIN" "$WORLD")
LINEA_Q_VIVO=$(echo "$SALIDA_Q_VIVO" | grep "^QUADRANTS " | head -1)
ACTIVOS_VIVO=$(echo "$LINEA_Q_VIVO" | grep -oP 'activos=\K[^ ]*')
[ -n "$ACTIVOS_VIVO" ] \
    && ok "QUADRANTS reporta activos tras IGNITE: '$ACTIVOS_VIVO'" \
    || fail "tras IGNITE no hay activos en QUADRANTS"

# Cada id debe ser un entero en [0, qx*qz)
N_TOTAL=$((QX * QZ))
INVALIDOS=$(echo "$ACTIVOS_VIVO" | tr ',' '\n' | awk -v n="$N_TOTAL" '$1 < 0 || $1 >= n' | wc -l)
[ "$INVALIDOS" -eq 0 ] \
    && ok "todos los ids activos están en rango [0, $N_TOTAL)" \
    || fail "$INVALIDOS ids activos fuera de rango"

# RESET vacía activos otra vez
SALIDA_Q_RESET=$(printf "IGNITE 275 275\nTICK\nRESET\nQUADRANTS\nQUIT\n" | "$BIN" "$WORLD")
ACTIVOS_RESET=$(echo "$SALIDA_Q_RESET" | grep "^QUADRANTS " | grep -oP 'activos=\K[^ ]*')
[ -z "$ACTIVOS_RESET" ] \
    && ok "QUADRANTS activos= vacío tras RESET" \
    || fail "tras RESET activos='$ACTIVOS_RESET'"

# ─── FUEL_MAP: dump del mapa estático de fuel_coefficient ──────────────
SALIDA_FM=$(printf "FUEL_MAP\nQUIT\n" | "$BIN" "$WORLD")

# Header presente y bien formado
LINEA_H=$(echo "$SALIDA_FM" | grep "^FUEL_MAP_HEADER" | head -1)
[ -n "$LINEA_H" ] && ok "FUEL_MAP_HEADER emitido" || fail "no hay FUEL_MAP_HEADER"

W=$(echo "$LINEA_H" | grep -oP 'w=\K[0-9]+')
H=$(echo "$LINEA_H" | grep -oP 'h=\K[0-9]+')
[ "$W" = "1598" ] && [ "$H" = "1393" ] \
    && ok "FUEL_MAP dimensiones w=$W h=$H" \
    || fail "dimensiones inesperadas: w=$W h=$H"

# Done presente
echo "$SALIDA_FM" | grep -q "^FUEL_MAP_DONE$" \
    && ok "FUEL_MAP_DONE marca fin del bloque" \
    || fail "no aparece FUEL_MAP_DONE"

# Línea hex con longitud esperada (2 chars por byte = 2 * W * H).
HEX=$(echo "$SALIDA_FM" | grep -E "^[0-9a-f]+$" | head -1)
ESPERADO=$((2 * W * H))
HEX_LEN=${#HEX}
[ "$HEX_LEN" -eq "$ESPERADO" ] \
    && ok "FUEL_MAP hex: $HEX_LEN chars (esperado $ESPERADO)" \
    || fail "longitud hex $HEX_LEN ≠ esperada $ESPERADO"

# world.dat tiene fuel derivado de la clasificación
# hiperespectral, ya no es uniforme. Verificamos en su lugar:
#   - hay al menos 2 bytes distintos (no es uniforme)
#   - todos los bytes están en [0x00, 0xff] (siempre cierto en hex, pero
#     comprobamos que no haya chars fuera de [0-9a-f]).
HEX_VALIDOS=$(echo "$HEX" | grep -c '^[0-9a-f]*$')
[ "$HEX_VALIDOS" -eq 1 ] \
    && ok "FUEL_MAP hex sólo contiene chars [0-9a-f]" \
    || fail "FUEL_MAP tiene chars no hex"

# Cuenta bytes únicos en pares de 2 chars sobre TODO el mapa. Tras cuadrar la
# textura sobre el DEM la clasificación respeta la huella del escaneo, así
# que las filas superiores (sobre la huella) son fuel=0; muestrear solo el inicio
# daría un único valor.
DISTINTOS=$(echo "$HEX" | fold -w2 | sort -u | wc -l)
[ "$DISTINTOS" -ge 2 ] \
    && ok "FUEL_MAP tiene $DISTINTOS bytes distintos (no uniforme)" \
    || fail "FUEL_MAP uniforme ($DISTINTOS único) — ¿build_world.py no aplicó hiperespectrales?"

echo ""
echo "Resultado: $PASS pasados, $FAIL fallados"
[ "$FAIL" -eq 0 ] && exit 0 || exit 1
