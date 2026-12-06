extends Node3D

const API_BASE = "http://localhost:8000"

# ── Constantes del terreno ────────────────────────────────────────────────────
const TERRENO_W = 1598
const TERRENO_D = 1393
const ELEVACION_MIN = 1597.0
const ELEVACION_RANGO = 146.0  # 1743 - 1597

var camara_libre_node: CharacterBody3D
var camara_libre_cam: Camera3D
const VELOCIDAD_LIBRE = 25.0
const GRAVEDAD = 9.8
const VELOCIDAD_CAIDA_MAX = 50.0  # nuevo: velocidad máxima de caída
const SENSIBILIDAD_RATON = 0.003
var velocidad_y := 0.0
var raton_capturado := false

# ── Herramientas ──────────────────────────────────────────────────────────────
enum Herramienta { NINGUNA, IGNITAR, CAMINO, GOMA, AUTO }

# Fases del flujo: PINTAR cortafuegos → QUEMA (tirar fuego) → EVALUADO.
# La primera chispa pasa de PINTAR a QUEMA; al acabar el incendio (5 s sin fuego
# o timer de 5 min) se evalúa automáticamente.
enum Fase { PINTAR, QUEMA, EVALUADO }
const SEG_SIN_FUEGO_FIN := 5.0      # s sin celdas ardiendo → fin del incendio
const SEG_TIMER_INCENDIO := 300.0   # tope de 5 min para el incendio
var herramienta_actual: Herramienta = Herramienta.IGNITAR
const RADIO_BROCHA_CAMINO := 3        # celdas de radio del trazo
var pintando_camino := false
var borrando_camino := false

# Trazado automático: herramienta de 2 clicks (origen → destino). El A*
# corre en el backend (POST /trazar); el vector resultante se pinta y se envía a
# /firebreak como un trazo manual. Marcadores 3D para origen/destino.
var auto_origen := Vector2i(-1, -1)   # celda del 1er click; -1 = esperando origen
var marcador_origen: MeshInstance3D
var marcador_destino: MeshInstance3D

# Esferas rojas que marcan dónde se ha iniciado cada foco de incendio.
var marcadores_foco: Array[MeshInstance3D] = []

# Evaluación: la API recuerda focos/cortafuegos y acumula factores; al
# acabar el incendio se pide POST /resultado y se muestra el panel.
var fase: Fase = Fase.PINTAR
var ha_ardido := false              # ¿ha habido fuego en esta quema?
var tiempo_sin_fuego := 0.0         # s acumulados sin celdas ardiendo
var timer_incendio: Timer           # tope de 5 min
var label_fase: Label
var panel_eval: PanelContainer
var panel_eval_vbox: VBoxContainer
var http_resultado: HTTPRequest
var celdas_firebreak_pintadas := {}   # set: "x,z" -> true (evita duplicados visuales)
var celdas_firebreak_lote := []       # batch a enviar al backend al soltar el click
var celdas_firebreak_borrar_lote := []  # batch a borrar al soltar el click

# Intensidad del cortafuegos pintado. El backend acepta [0, 1]
# (motor.pintar_firebreak: nuevo_fuel = actual * (1 - intensidad)).
# 1.0 = corte total; valores intermedios = raleo / despeje parcial.
# Default 1.0 para no cambiar el comportamiento previo.
var intensidad_cortafuegos := 1.0

# ── Splat de caminos ──────────────────────────────────────────────────────────
var splat_img: Image
var splat_tex: ImageTexture

# Terraformado: textura R-float con la altura normalizada (0-1) a la que
# se nivela cada celda de cortafuegos. El vertex shader la usa solo donde el
# splat marca cortafuegos. Se escribe al pintar (mínimo local del trazo).
var terraform_img: Image
var terraform_tex: ImageTexture
# Offset normalizado que se resta al mínimo local al terraformar: excava la franja
# un poco MÁS abajo del punto más bajo de la huella, para que el corte se note.
# 0-1 ≈ ELEVACION_RANGO (146 m); 0.015 ≈ 2.2 m. Se clampa a 0 (no baja del suelo).
const TERRAFORM_OFFSET_NORM := 0.015

# ── Velocidad de simulación ───────────────────────────────────────────────────
enum VelocidadSim { LENTO, NORMAL, RAPIDO }
const INTERVALOS_TICK = {
	VelocidadSim.LENTO:  2.0,
	VelocidadSim.NORMAL: 0.5,
	VelocidadSim.RAPIDO: 0.2
}
var velocidad_sim: VelocidadSim = VelocidadSim.NORMAL

# ── Viento ────────────────────────────────────────────────────────────────────
var viento_vx := 0.0
var viento_vz := 0.0
const VIENTO_MIN := -30.0
const VIENTO_MAX :=  30.0

# ── Overlay de cuadrantes activos ─────────────────────────────────
# "Debug elegante": cada cuadrante activo del motor se pinta como un
# rectángulo verde semitransparente sobre el terreno. Toggle con tecla Q.
# Justifica visualmente la arquitectura del rediseño (cuadrantes
# activables) y sirve como demostración técnica.
var mm_quadrants: MultiMeshInstance3D
var overlay_quadrants_activo := false
var http_quadrants: HTTPRequest
var quadrants_timer: Timer
const QUADRANTS_REFRESH_S := 1.0    # cada cuánto pedir /quadrants
const QUADRANTS_ALTURA    := 5.0    # offset sobre el terreno
const QUADRANTS_COLOR     := Color(0.20, 1.0, 0.40, 0.22)

# ── HTTP del fuel_map ─────────────────────────────────────────────
# El mapa estático de fuel_coefficient se descarga una sola vez al
# arrancar el cliente. La textura R8 se pasa al shader del terreno
# como uniform `fuel_map`. Hasta entonces el shader usa
# `hint_default_white` (todo tintado de vegetación, comportamiento previo).
var http_fuel_map: HTTPRequest
var fuel_map_tex: ImageTexture

# ── Overlay debug de /stats ─────────────────────────────────────────────
# Tabla compacta en esquina inferior izquierda con el desglose acumulado
# de ms por fase del tick (presión, advección, buoyancy, reacción,
# halos...) + iters medias del Jacobi. Toggle tecla D, oculto por
# defecto. Permite enseñar en la demo dónde está el coste del motor.
var stats_label: Label
var overlay_stats_activo := false
var http_stats: HTTPRequest
var stats_timer: Timer
const STATS_REFRESH_S := 1.0

# ── HUD ───────────────────────────────────────────────────────────────────────
var hud: CanvasLayer
# Control wrapper a pantalla completa dentro del CanvasLayer. Es lo que
# Godot 4 espera para que los anchors/offsets de Controls anidados (HBox,
# SubViewportContainer, etc.) se resuelvan correctamente contra el
# viewport. Sin esto, `set_anchors_preset(PRESET_TOP_RIGHT)` en un hijo
# directo del CanvasLayer no se posiciona como esperaríamos.
var pantalla_hud: Control
var btn_fuego: Button
var btn_camino: Button
var btn_goma: Button
var btn_auto: Button
var btn_lento: Button
var btn_normal: Button
var btn_rapido: Button
var rosa_viento: RosaViento              # widget rosa de vientos
var slider_intensidad: HSlider
var label_intensidad: Label
# Pesos del A*: sliders que ajustan la función de coste del trazado.
# `sliders_peso` mapea el nombre del peso ("w_longitud"…) a su HSlider;
# `pesos_default` guarda el último default recibido del backend (para "Reset").
var sliders_peso := {}
var pesos_default := {}
var btn_reset_pesos: Button
var btn_humo: Button
# HUD usable: toggles técnicos, reset con confirmación, indicador de tiempo
var btn_quadrants: Button
var btn_stats: Button
var btn_reset: Button
var dialogo_reset: ConfirmationDialog
var label_tiempo: Label
const SEGUNDOS_POR_TICK := 0.5           # dt del motor → "≈ N s simulados"

# ── Toggle de humo virtual ──────────────────────────────────────────────
# El motor calcula la columna de humo siempre (advección + buoyancy).
# Este flag controla si lo emite al cliente. Default ON; al apagarlo el
# bench vuelve a baseline (~250ms/tick).
var humo_virtual_activo := true

# ── HTTP firebreak ────────────────────────────────────────────────────────────
var http_firebreak: HTTPRequest
var http_firebreak_delete: HTTPRequest
var http_trazar: HTTPRequest
var http_trazar_defaults: HTTPRequest   # GET /trazar/defaults para inicializar sliders

# ── HTTP viento ───────────────────────────────────────────────────────────────
var http_viento: HTTPRequest

# ── HTTP humo virtual ─────────────────────────────────────────────────────────
var http_humo: HTTPRequest

# ── HTTP ──────────────────────────────────────────────────────────────────────
var http_tick: HTTPRequest
var http_snapshot: HTTPRequest
var http_ignite: HTTPRequest
var http_reset: HTTPRequest
var tick_timer: Timer
var tick_en_curso := false
var tick_count := 0
var celdas_anteriores := 0

# ── Alturas (precalculadas desde heightmap) ───────────────────────────────────
var alturas: PackedFloat32Array  # tamaño TERRENO_W * TERRENO_D (metros sobre el mín)
var alturas_norm: PackedFloat32Array  # misma rejilla, altura normalizada 0-1
									  # (el espacio que muestrea el shader)
var heightmap_w := 0
var heightmap_h := 0

# ── Render de celdas activas ──────────────────────────────────────────────────
# Render del fuego y el humo.
#
# Por qué dos approaches distintos:
#  - BURNING son pocas celdas (~2-3k pico). GPUParticles3D con
#    emission_points da llamaradas vivas y el compute shader no
#    ahoga a ese volumen. Lo recuperamos del MVP anterior.
#  - SMOKE pueden ser cientos de miles con la columna virtual de
#    virtual activa. MultiMesh aquí es obligatorio — un compute shader
#    por partícula con tantas instancias mata la GPU.
var particles_burning: GPUParticles3D
var mm_smoke: MultiMeshInstance3D
var celdas_burning := {}  # "x,y,z" → Vector3 (posición mundo)
var celdas_smoke   := {}  # "x,y,z" → Vector3
var celdas_ardidas := {}  # "x,z" → true (huella permanente para el splat)
var emision_burning_dirty := false
var mm_smoke_dirty   := false
var splat_dirty      := false  # batchea splat_tex.update() a 1/frame
const TAM_QUAD_HUMO  := 3.5  # m (antes 6 — coste pixel-fill bajado al ver penacho real)
const ALTURA_FUEGO   := 3.0  # offset sobre el terreno para BURNING (estática en superficie)
# ── Mapeo nivel vertical motor → altura Godot ─────────────────────────────────
# El motor representa la vertical en NIVELES_Y_MOTOR niveles dentro del rango
# del DEM (146 m). Cada nivel ≈ 7.68 m. Mapeo derivado de tools/build_world.py
# (elevacion_a_y) y validado contra ELEV_MIN / ELEV_MAX.
const NIVELES_Y_MOTOR    := 20
const ALTURA_NIVEL       := ELEVACION_RANGO / float(NIVELES_Y_MOTOR - 1)  # ≈ 7.684 m
# Descarte de niveles bajos del subgrid. Lo dejamos a 0 tras descubrir que
# el motor sólo emite SMOKE en y_superficie (la advección transporta
# temperature/density pero NO transporta `state`). Si descartamos niveles
# bajos, perdemos absolutamente todo el humo del motor — no hay columna
# real que rescatar sin tocar el motor (issue separada).
const WY_DESCARTE_SMOKE  := 0

# Flag para activar prints temporales de diagnóstico del flujo de diffs.
# Útil para verificar qué estados emite el motor por tick y a qué niveles
# verticales. Se imprime cada DEBUG_CADA_N_TICKS ticks. Apagar en demo.
const DEBUG_DIFFS         := true
const DEBUG_CADA_N_TICKS  := 5

# ── Cámaras ───────────────────────────────────────────────────────────────────
# El terreno está centrado en el origen: x∈[-799,799], z∈[-696,696], semidiagonal
# ≈ 1060 m. Para encuadrar el DEM completo el anillo de cámaras debe estar FUERA
# de esa huella (radio > 1060), no dentro como antes (300).
const NUM_CAMARAS = 6
const RADIO_CAMARA = 700.0    # ~50% más cerca que el encuadre completo: prioriza ver el detalle del fuego
const ALTURA_CAMARA = 525.0   # ángulo ≈ 37° sobre el plano: isométrica clásica
const FOV_CAMARA = 58.0       # encuadra buena parte del DEM sin alejar tanto que el fuego pierda detalle
# Cenital ortográfica desde el centro a gran altura (vista de mapa limpia, tecla 8).
const ALTURA_CENITAL = 2000.0 # en ortográfica la altura no afecta al encuadre, solo el size
const SIZE_CENITAL = 1700.0   # span vertical en m: cubre el lado mayor del DEM (1598) con margen
var camaras := []
var cam_activa := 0

# ─────────────────────────────────────────────────────────────────────────────
func _ready():
	print("=== SIMULACION ===")
	_cargar_alturas()
	_setup_splat()
	_setup_luz()
	_setup_camaras()
	_setup_colision()
	_setup_camara_libre()
	_setup_render_celdas()
	_setup_overlay_quadrants()
	_setup_hud()
	_setup_panel_eval()
	_setup_leyenda()
	_setup_overlay_stats()
	_setup_http()
	call_deferred("_iniciar_async")

func _iniciar_async():
	await get_tree().process_frame
	_pedir_snapshot()
	tick_timer.start()

func _setup_splat():
	# Imagen 1:1 con el grid de la simulación.
	# FORMAT_RG8 = 2 bytes por celda. Canal R = cortafuegos (marrón).
	# Canal G = ceniza (BURNED, negro). Se pinta al detectar BURNING/SMOKE
	# y persiste como huella permanente del incendio.
	splat_img = Image.create(TERRENO_W, TERRENO_D, false, Image.FORMAT_RG8)
	splat_img.fill(Color(0, 0, 0, 1))
	splat_tex = ImageTexture.create_from_image(splat_img)

	# Terraformado: textura R-float, 1:1 con el grid. Se inicializa con la
	# altura real normalizada de cada celda (NO a 0). Clave: el shader muestrea con
	# filtrado lineal, así que en los bordes del cortafuegos terraform_height
	# interpola entre el mínimo aplanado y el vecino; si el vecino fuese 0, el borde
	# se hundía a ≈0 (sumideros). Con la altura real de fondo, el borde interpola
	# entre dos alturas reales → pared de corte suave, sin pozos. Se construye desde
	# alturas_norm (PackedFloat32Array → bytes RF, sin bucle por píxel). Va antes del
	# check de material para que _pintar_camino_en nunca lo encuentre en null.
	terraform_img = Image.create_from_data(
		TERRENO_W, TERRENO_D, false, Image.FORMAT_RF, alturas_norm.to_byte_array())
	terraform_tex = ImageTexture.create_from_image(terraform_img)

	# Buscamos el material del MeshInstance3D y le pasamos el splat
	var mesh_inst: MeshInstance3D = $StaticBody3D/MeshInstance3D
	var mat: ShaderMaterial = mesh_inst.get_active_material(0) as ShaderMaterial
	if mat == null:
		push_error("[SPLAT] El terreno no tiene ShaderMaterial activo")
		return
	mat.set_shader_parameter("path_splat", splat_tex)
	mat.set_shader_parameter("terraform_height", terraform_tex)
	print("[SPLAT] ✓ %dx%d (RG8 — R=cortafuegos, G=ceniza)" % [TERRENO_W, TERRENO_D])
	print("[TERRAFORM] ✓ %dx%d (RF — altura aplanada de cortafuegos)" % [TERRENO_W, TERRENO_D])

	# Mapa hiperespectral RGBA por especie generado offline
	# por tools/build_world.py en data/especies_map.png. Estático: una
	# sola lectura al arrancar la escena. Si el archivo no existe (no se
	# ha ejecutado build_world), el shader cae al tinte por fuel.
	var especies_path = ProjectSettings.globalize_path("res://../data/especies_map.png")
	var especies_img = Image.load_from_file(especies_path)
	if especies_img == null:
		push_warning("[ESPECIES] no se pudo cargar %s — el shader usará solo el tinte por fuel" % especies_path)
	else:
		var especies_tex = ImageTexture.create_from_image(especies_img)
		mat.set_shader_parameter("especies_map", especies_tex)
		print("[ESPECIES] ✓ %dx%d cargado en shader" % [especies_img.get_width(), especies_img.get_height()])

	# Sanidad: el shader del terreno DEBE usar los mismos elev_min/max que
	# el motor C++ (engine/build_world.py: 1597..1743 = 146 m). Si no,
	# el terreno visual queda a una altura distinta de la que _altura()
	# devuelve, y todo lo posicionado con altura_terreno + offset se
	# entierra. Pasó una vez (.tscn lo tenía a 1592.17..1748.32 = 156 m);
	# esta warning lo ataja si vuelve a divergir.
	var emin: float = mat.get_shader_parameter("elev_min")
	var emax: float = mat.get_shader_parameter("elev_max")
	var emax_esperado: float = ELEVACION_MIN + ELEVACION_RANGO
	if absf(emin - ELEVACION_MIN) > 0.01 or absf(emax - emax_esperado) > 0.01:
		push_warning("[SHADER] elev_min/max del shader (%.2f..%.2f) no coinciden con el motor (%.2f..%.2f) — el terreno se verá %s metros desalineado con las celdas." % [
			emin, emax, ELEVACION_MIN, emax_esperado,
			(emax - emin) - ELEVACION_RANGO])

# ── Alturas desde heightmap (instantáneo) ─────────────────────────────────────
func _cargar_alturas():
	var img = Image.load_from_file("res://heightmap_16bit.png")
	if img == null:
		push_error("[ALTURA] heightmap_16bit.png no encontrado")
		return
	heightmap_w = img.get_width()
	heightmap_h = img.get_height()
	alturas = PackedFloat32Array()
	alturas.resize(TERRENO_W * TERRENO_D)
	alturas_norm = PackedFloat32Array()
	alturas_norm.resize(TERRENO_W * TERRENO_D)
	# Mapeamos cada metro del terreno a un píxel del heightmap
	for z in TERRENO_D:
		var pz = int(float(z) / TERRENO_D * heightmap_h)
		for x in TERRENO_W:
			var px = int(float(x) / TERRENO_W * heightmap_w)
			# Píxel en escala de grises 0-1 → altura en metros
			var v = img.get_pixel(px, pz).r
			alturas[z * TERRENO_W + x] = v * ELEVACION_RANGO
			alturas_norm[z * TERRENO_W + x] = v   # Altura normalizada
	print("[ALTURA] ✓ %d puntos desde heightmap" % alturas.size())

func _altura(x_metros: int, z_metros: int) -> float:
	x_metros = clamp(x_metros, 0, TERRENO_W - 1)
	z_metros = clamp(z_metros, 0, TERRENO_D - 1)
	return alturas[z_metros * TERRENO_W + x_metros]

# ── Luz ───────────────────────────────────────────────────────────────────────
func _setup_luz():
	var sol = DirectionalLight3D.new()
	add_child(sol)
	sol.rotation_degrees = Vector3(-55, 30, 0)
	sol.light_energy = 1.4
	sol.shadow_enabled = true
	sol.directional_shadow_max_distance = 3000.0
	var fill = DirectionalLight3D.new()
	add_child(fill)
	fill.rotation_degrees = Vector3(-30, -150, 0)
	fill.light_energy = 0.3
	fill.light_color = Color(0.7, 0.8, 1.0)

# ── 6 cámaras isométricas (anillo) + 1 cenital ortográfica ────────────────────
func _setup_camaras():
	for i in NUM_CAMARAS:
		var angulo = (TAU / NUM_CAMARAS) * i  # 0°, 60°, 120°, 180°, 240°, 300°
		var x = RADIO_CAMARA * cos(angulo)
		var z = RADIO_CAMARA * sin(angulo)
		var cam = Camera3D.new()
		add_child(cam)
		cam.fov = FOV_CAMARA
		cam.position = Vector3(x, ALTURA_CAMARA, z)
		cam.look_at(Vector3.ZERO, Vector3.UP)
		cam.current = (i == 0)
		camaras.append(cam)
	# Cenital: desde el centro a gran altura, mirando recto hacia abajo. Rotación
	# -90° en X en vez de look_at para evitar el up degenerado al mirar vertical.
	# Proyección ortográfica → vista de mapa sin perspectiva (tecla 8).
	var cenital = Camera3D.new()
	add_child(cenital)
	cenital.position = Vector3(0, ALTURA_CENITAL, 0)
	cenital.rotation_degrees = Vector3(-90, 0, 0)
	cenital.projection = Camera3D.PROJECTION_ORTHOGONAL
	cenital.size = SIZE_CENITAL
	cenital.current = false
	camaras.append(cenital)
	print("[CAM] %d isométricas (teclas 1-6) + cenital ortográfica (tecla 8)" % NUM_CAMARAS)

func _setup_camara_libre():
	camara_libre_node = $CamaraLibre
	camara_libre_cam = $CamaraLibre/Camera3D
	camara_libre_cam.current = false
	# Lanzar un raycast hacia abajo desde la posición de la cápsula para ver dónde está el suelo real
	await get_tree().process_frame
	await get_tree().process_frame
	var espacio = get_viewport().get_world_3d().direct_space_state
	var q = PhysicsRayQueryParameters3D.create(
		Vector3(0, 1000, 0), Vector3(0, -1000, 0))
	var r = espacio.intersect_ray(q)
	if r.is_empty():
		print("[DEBUG] NO HAY COLISIÓN en (0,0) — el terreno físico no existe!")
	else:
		print("[DEBUG] Suelo físico en (0,0): y=%.2f" % r["position"].y)
		print("[DEBUG] Altura del heightmap en (799,696): %.2f" % _altura(799, 696))
	print("[CAM] Cámara libre lista — tecla 7")

func _cambiar_camara(i: int):
	if i >= camaras.size(): return
	camaras[cam_activa].current = false
	camara_libre_cam.current = false
	if raton_capturado:
		Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
		raton_capturado = false
	cam_activa = i
	camaras[cam_activa].current = true
	if hud: hud.visible = true
	print("[CAM] → %d" % (i + 1))

func _activar_camara_libre():
	camaras[cam_activa].current = false
	camara_libre_cam.current = true
	Input.mouse_mode = Input.MOUSE_MODE_CAPTURED
	raton_capturado = true
	velocidad_y = 0.0
	if hud: hud.visible = false
	herramienta_actual = Herramienta.NINGUNA   # blindaje: ningún click hace nada
	print("[CAM] → libre (TAB libera el ratón)")

# ── HUD ───────────────────────────────────────────────────────────────────────
func _setup_hud():
	hud = CanvasLayer.new()
	add_child(hud)

	# Wrapper a pantalla completa. Necesario para que anchors/offsets de
	# los Controls anidados (panel del HUD, indicador de tiempo, etc.) se
	# resuelvan respecto al viewport. Mouse pass-through para no robar
	# clicks al raycast del terreno.
	pantalla_hud = Control.new()
	pantalla_hud.name = "PantallaHUD"
	pantalla_hud.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	pantalla_hud.mouse_filter = Control.MOUSE_FILTER_IGNORE
	hud.add_child(pantalla_hud)

	# Panel principal del HUD (esquina superior izquierda) con fondo propio.
	var panel := PanelContainer.new()
	panel.position = Vector2(16, 16)
	panel.custom_minimum_size = Vector2(300, 0)
	var sb_panel := StyleBoxFlat.new()
	sb_panel.bg_color = Color(0.10, 0.11, 0.13, 0.82)
	sb_panel.set_corner_radius_all(8)
	sb_panel.set_content_margin_all(12)
	panel.add_theme_stylebox_override("panel", sb_panel)
	pantalla_hud.add_child(panel)

	var contenedor := VBoxContainer.new()
	contenedor.add_theme_constant_override("separation", 10)
	panel.add_child(contenedor)

	# Cabecera: fase actual del flujo (PINTAR → QUEMA → EVALUADO).
	label_fase = Label.new()
	label_fase.text = "Fase: pintar cortafuegos"
	label_fase.add_theme_font_size_override("font_size", 16)
	contenedor.add_child(label_fase)

	# ── Herramienta (2×2, una activa a la vez) ──────────────────────────────
	contenedor.add_child(_hud_header("Herramienta"))
	var grid_tools := GridContainer.new()
	grid_tools.columns = 2
	grid_tools.add_theme_constant_override("h_separation", 6)
	grid_tools.add_theme_constant_override("v_separation", 6)
	contenedor.add_child(grid_tools)

	btn_fuego = _crear_boton_modo("Encender fuego",
		"Click izquierdo en el terreno para iniciar un foco (atajo: F)")
	btn_fuego.toggled.connect(func(_on): _set_herramienta(Herramienta.IGNITAR))
	grid_tools.add_child(btn_fuego)

	btn_camino = _crear_boton_modo("Pintar cortafuegos",
		"Dibuja un cortafuegos a mano arrastrando sobre el terreno (atajo: C)")
	btn_camino.toggled.connect(func(_on): _set_herramienta(Herramienta.CAMINO))
	grid_tools.add_child(btn_camino)

	btn_goma = _crear_boton_modo("Borrar",
		"Borra cortafuegos ya pintados (atajo: E)")
	btn_goma.toggled.connect(func(_on): _set_herramienta(Herramienta.GOMA))
	grid_tools.add_child(btn_goma)

	btn_auto = _crear_boton_modo("Trazar (auto)",
		"Cortafuegos automático: click en origen y luego en destino (atajo: A)")
	btn_auto.toggled.connect(func(_on): _set_herramienta(Herramienta.AUTO))
	grid_tools.add_child(btn_auto)

	# ── Velocidad de simulación (segmented) ─────────────────────────────────
	contenedor.add_child(_hud_header("Velocidad de simulación"))
	var fila_vel := HBoxContainer.new()
	fila_vel.add_theme_constant_override("separation", 4)
	contenedor.add_child(fila_vel)
	btn_lento  = _crear_boton_modo("Lento", "1 tick cada 2 s")
	btn_normal = _crear_boton_modo("Normal", "2 ticks por segundo")
	btn_rapido = _crear_boton_modo("Rápido", "5 ticks por segundo")
	for b in [btn_lento, btn_normal, btn_rapido]:
		fila_vel.add_child(b)
	btn_lento.toggled.connect(func(_on): _set_velocidad(VelocidadSim.LENTO))
	btn_normal.toggled.connect(func(_on): _set_velocidad(VelocidadSim.NORMAL))
	btn_rapido.toggled.connect(func(_on): _set_velocidad(VelocidadSim.RAPIDO))

	# ── Cortafuegos: profundidad del corte ────────────────────────────
	# El backend acepta intensidad ∈ [0, 1]: el motor multiplica
	# fuel_coefficient × (1 - intensidad) y el splat se pinta en R = intensidad.
	contenedor.add_child(_hud_header("Cortafuegos"))
	var fila_int := HBoxContainer.new()
	fila_int.add_theme_constant_override("separation", 8)
	contenedor.add_child(fila_int)
	var lbl_int := Label.new()
	lbl_int.text = "Profundidad del corte:"
	fila_int.add_child(lbl_int)
	slider_intensidad = HSlider.new()
	slider_intensidad.min_value = 0.0
	slider_intensidad.max_value = 1.0
	slider_intensidad.step = 0.05
	slider_intensidad.value = intensidad_cortafuegos
	slider_intensidad.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	slider_intensidad.custom_minimum_size = Vector2(120, 0)
	slider_intensidad.tooltip_text = "Superficial (raleo) ←→ tala total"
	slider_intensidad.value_changed.connect(_on_slider_intensidad_changed)
	fila_int.add_child(slider_intensidad)
	label_intensidad = Label.new()
	label_intensidad.custom_minimum_size = Vector2(48, 0)
	fila_int.add_child(label_intensidad)

	# ── Pesos del trazado automático (A*) ────────────────────────────
	# Sliders que ajustan la función de coste del A*. Arrancan en los defaults
	# del backend (GET /trazar/defaults) y se leen en cada trazado, para
	# generar caminos distintos según se prioricen longitud/pendiente/biomasa/especies.
	contenedor.add_child(_hud_header("Pesos del trazado (A*)"))
	contenedor.add_child(_crear_fila_peso("w_longitud", "Longitud:",
		"Penaliza la longitud del camino: más alto ⇒ caminos más cortos"))
	contenedor.add_child(_crear_fila_peso("w_pendiente", "Pendiente:",
		"Penaliza la pendiente: más alto ⇒ el camino evita cuestas"))
	contenedor.add_child(_crear_fila_peso("w_biomasa", "Biomasa:",
		"Penaliza el combustible: más alto ⇒ el camino esquiva vegetación densa"))
	contenedor.add_child(_crear_fila_peso("w_especies", "Especies:",
		"Penaliza especies protegidas: más alto ⇒ el camino las preserva"))
	btn_reset_pesos = Button.new()
	btn_reset_pesos.text = "Reset pesos"
	btn_reset_pesos.focus_mode = Control.FOCUS_NONE
	btn_reset_pesos.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	btn_reset_pesos.tooltip_text = "Devuelve los 4 pesos a su valor por defecto"
	btn_reset_pesos.disabled = true   # se habilita cuando llegan los defaults
	btn_reset_pesos.pressed.connect(_reset_pesos)
	contenedor.add_child(btn_reset_pesos)

	# ── Viento: rosa de vientos arrastrable ──────────────────────────
	contenedor.add_child(_hud_header("Viento"))
	rosa_viento = RosaViento.new()
	rosa_viento.v_max = VIENTO_MAX
	rosa_viento.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	rosa_viento.viento_cambiado.connect(_on_rosa_viento)
	contenedor.add_child(rosa_viento)

	# ── Capas y depuración (toggles siempre visibles) ─────────────────
	contenedor.add_child(_hud_header("Capas y depuración"))

	btn_humo = Button.new()
	btn_humo.focus_mode = Control.FOCUS_NONE
	btn_humo.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	btn_humo.tooltip_text = "Activa/desactiva el pintado del humo. OFF baja la latencia ~2.4× (atajo: H)"
	btn_humo.pressed.connect(_toggle_humo)
	contenedor.add_child(btn_humo)

	btn_quadrants = Button.new()
	btn_quadrants.focus_mode = Control.FOCUS_NONE
	btn_quadrants.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	btn_quadrants.tooltip_text = "Muestra los cuadrantes activos del motor (atajo: Q)"
	btn_quadrants.pressed.connect(_toggle_overlay_quadrants)
	contenedor.add_child(btn_quadrants)

	btn_stats = Button.new()
	btn_stats.focus_mode = Control.FOCUS_NONE
	btn_stats.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	btn_stats.tooltip_text = "Métricas de rendimiento por fase del tick (atajo: D)"
	btn_stats.pressed.connect(_toggle_overlay_stats)
	contenedor.add_child(btn_stats)

	# ── Reiniciar (con confirmación) ────────────────────────────────────────
	btn_reset = Button.new()
	btn_reset.text = "Reiniciar"
	btn_reset.focus_mode = Control.FOCUS_NONE
	btn_reset.tooltip_text = "Borra cortafuegos, focos y progreso (atajo: R)"
	btn_reset.pressed.connect(func(): dialogo_reset.popup_centered())
	contenedor.add_child(btn_reset)

	dialogo_reset = ConfirmationDialog.new()
	dialogo_reset.title = "Reiniciar"
	dialogo_reset.dialog_text = "¿Borrar todo el progreso (cortafuegos, focos e incendio)?"
	dialogo_reset.ok_button_text = "Reiniciar"
	dialogo_reset.get_cancel_button().text = "Cancelar"
	dialogo_reset.confirmed.connect(_reset)
	add_child(dialogo_reset)

	# ── Indicador de tiempo simulado (esquina superior derecha) ─────────────
	label_tiempo = Label.new()
	label_tiempo.set_anchors_and_offsets_preset(Control.PRESET_TOP_RIGHT)
	label_tiempo.offset_left = -280
	label_tiempo.offset_top = 16
	label_tiempo.offset_right = -16
	label_tiempo.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	label_tiempo.add_theme_font_size_override("font_size", 15)
	var sb_t := StyleBoxFlat.new()
	sb_t.bg_color = Color(0.10, 0.11, 0.13, 0.82)
	sb_t.set_corner_radius_all(6)
	sb_t.set_content_margin_all(8)
	label_tiempo.add_theme_stylebox_override("normal", sb_t)
	label_tiempo.mouse_filter = Control.MOUSE_FILTER_IGNORE
	pantalla_hud.add_child(label_tiempo)

	_actualizar_indicador_tiempo()
	_refrescar_hud()

# ── Helpers del HUD ────────────────────────────────────────────────────
func _hud_header(texto: String) -> Label:
	var l := Label.new()
	l.text = texto
	l.add_theme_font_size_override("font_size", 12)
	l.add_theme_color_override("font_color", Color(0.65, 0.7, 0.78))
	return l

# Fila de un peso del A*: etiqueta + slider [0,10] paso 0.5 + valor.
# Registra el slider en `sliders_peso[nombre]` y arranca deshabilitado (se
# habilita al recibir los defaults del backend). Devuelve el HBox de la fila.
func _crear_fila_peso(nombre: String, etiqueta: String, tooltip: String) -> HBoxContainer:
	var fila := HBoxContainer.new()
	fila.add_theme_constant_override("separation", 8)
	var lbl := Label.new()
	lbl.text = etiqueta
	lbl.custom_minimum_size = Vector2(80, 0)
	fila.add_child(lbl)
	var s := HSlider.new()
	s.min_value = 0.0
	s.max_value = 10.0
	s.step = 0.5
	s.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	s.custom_minimum_size = Vector2(90, 0)
	s.tooltip_text = tooltip
	s.editable = false
	fila.add_child(s)
	var val := Label.new()
	val.text = "—"
	val.custom_minimum_size = Vector2(36, 0)
	fila.add_child(val)
	s.value_changed.connect(func(v): val.text = "%.1f" % v)
	sliders_peso[nombre] = s
	return fila

# Botón de modo (herramienta/velocidad): toggle con estados ON/OFF marcados.
# La exclusividad la gestiona _refrescar_hud (set_pressed_no_signal), así que
# da igual que el click llegue desde ratón o desde una hotkey.
func _crear_boton_modo(texto: String, tooltip: String) -> Button:
	var b := Button.new()
	b.text = texto
	b.tooltip_text = tooltip
	b.toggle_mode = true
	b.focus_mode = Control.FOCUS_NONE
	b.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	b.custom_minimum_size = Vector2(0, 34)
	var normal := StyleBoxFlat.new()
	normal.bg_color = Color(0.18, 0.19, 0.22, 0.95)
	normal.set_corner_radius_all(5)
	normal.set_content_margin_all(6)
	var hover := normal.duplicate()
	hover.bg_color = Color(0.24, 0.26, 0.30, 0.95)
	var activo := StyleBoxFlat.new()
	activo.bg_color = Color(0.16, 0.42, 0.62, 0.98)
	activo.set_corner_radius_all(5)
	activo.set_content_margin_all(6)
	activo.set_border_width_all(2)
	activo.border_color = Color(0.5, 0.82, 1.0)
	b.add_theme_stylebox_override("normal", normal)
	b.add_theme_stylebox_override("hover", hover)
	b.add_theme_stylebox_override("pressed", activo)
	b.add_theme_stylebox_override("hover_pressed", activo)
	return b

func _on_rosa_viento(vx: float, vz: float) -> void:
	viento_vx = vx
	viento_vz = vz
	_set_viento(viento_vx, viento_vz)

func _actualizar_indicador_tiempo() -> void:
	if label_tiempo == null: return
	var seg := int(round(tick_count * SEGUNDOS_POR_TICK))
	label_tiempo.text = "Tick %d  ·  ≈ %d s simulados" % [tick_count, seg]

# Alterna pantalla completa ↔ ventana (atajo: F11). El proyecto arranca en
# pantalla completa (project.godot: display/window/size/mode=3).
func _toggle_pantalla_completa() -> void:
	var modo := DisplayServer.window_get_mode()
	if modo == DisplayServer.WINDOW_MODE_FULLSCREEN \
			or modo == DisplayServer.WINDOW_MODE_EXCLUSIVE_FULLSCREEN:
		DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_WINDOWED)
	else:
		DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_FULLSCREEN)

func _set_herramienta(h: Herramienta):
	herramienta_actual = h
	# Cambiar de herramienta cancela una selección de origen a medias.
	if h != Herramienta.AUTO:
		_limpiar_seleccion_auto()
	_refrescar_hud()

func _set_velocidad(v: VelocidadSim):
	velocidad_sim = v
	if tick_timer:
		tick_timer.wait_time = INTERVALOS_TICK[velocidad_sim]
	_refrescar_hud()
	print("[VEL] %s (%.1fs / tick)" % [VelocidadSim.keys()[velocidad_sim], INTERVALOS_TICK[velocidad_sim]])

func _refrescar_hud():
	if btn_fuego == null: return

	# Herramienta activa (toggle exclusivo, sin re-emitir señal).
	btn_fuego.set_pressed_no_signal(herramienta_actual == Herramienta.IGNITAR)
	btn_camino.set_pressed_no_signal(herramienta_actual == Herramienta.CAMINO)
	btn_goma.set_pressed_no_signal(herramienta_actual == Herramienta.GOMA)
	btn_auto.set_pressed_no_signal(herramienta_actual == Herramienta.AUTO)

	# Velocidad activa.
	btn_lento.set_pressed_no_signal(velocidad_sim == VelocidadSim.LENTO)
	btn_normal.set_pressed_no_signal(velocidad_sim == VelocidadSim.NORMAL)
	btn_rapido.set_pressed_no_signal(velocidad_sim == VelocidadSim.RAPIDO)

	# Etiqueta de profundidad del corte (en %).
	if label_intensidad:
		label_intensidad.text = "%d %%" % int(round(intensidad_cortafuegos * 100.0))

	# Toggles de la vista técnica.
	_refrescar_btn_humo()
	_refrescar_btn_quadrants()
	_refrescar_btn_stats()

func _on_slider_intensidad_changed(v: float):
	intensidad_cortafuegos = v
	if label_intensidad:
		label_intensidad.text = "%d %%" % int(round(v * 100.0))

# ── Render de celdas: GPUParticles3D para fuego, MultiMesh para humo ─────────
# Decisión técnica:
#   * BURNING: pocas celdas (~2-3k pico). GPUParticles3D con
#     emission_points da llamaradas vivas (scatter, gradiente,
#     fadeout). El compute shader no ahoga a ese volumen.
#   * SMOKE:  miles a cientos de miles de celdas con la columna
#     virtual. MultiMesh es obligatorio aquí — un compute
#     shader por partícula con tantas instancias mata la GPU.
func _setup_render_celdas():
	var aabb := AABB(
		Vector3(-TERRENO_W / 2.0, 0.0, -TERRENO_D / 2.0),
		Vector3(TERRENO_W, 400.0, TERRENO_D))

	# ── Fuego: GPUParticles3D con emission_points ──────────────────────
	particles_burning = GPUParticles3D.new()
	add_child(particles_burning)
	particles_burning.amount = 5000
	particles_burning.lifetime = 1.5
	particles_burning.preprocess = 0.3
	particles_burning.explosiveness = 0.0
	particles_burning.fixed_fps = 30
	particles_burning.visibility_aabb = aabb

	var pm := ParticleProcessMaterial.new()
	pm.emission_shape = ParticleProcessMaterial.EMISSION_SHAPE_POINTS
	pm.direction = Vector3(0, 1, 0)
	pm.spread = 25.0
	pm.initial_velocity_min = 8.0
	pm.initial_velocity_max = 15.0
	pm.gravity = Vector3(0, -2, 0)
	pm.scale_min = 1.5
	pm.scale_max = 3.0

	var grad := Gradient.new()
	grad.add_point(0.0, Color(1.0, 0.9, 0.2, 1.0))
	grad.add_point(0.3, Color(1.0, 0.4, 0.0, 1.0))
	grad.add_point(0.7, Color(0.4, 0.1, 0.0, 0.5))
	grad.add_point(1.0, Color(0.1, 0.1, 0.1, 0.0))
	var grad_tex := GradientTexture1D.new()
	grad_tex.gradient = grad
	pm.color_ramp = grad_tex
	particles_burning.process_material = pm

	var sphere := SphereMesh.new()
	sphere.radius = 0.5
	sphere.height = 1.0
	sphere.radial_segments = 6
	sphere.rings = 3
	particles_burning.draw_pass_1 = sphere

	var mat_f := StandardMaterial3D.new()
	mat_f.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat_f.vertex_color_use_as_albedo = true
	mat_f.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat_f.blend_mode = BaseMaterial3D.BLEND_MODE_ADD
	sphere.material = mat_f

	particles_burning.emitting = false

	# ── Humo: MultiMesh ───────────────────────────────────────────────
	var disco := _crear_disco_tex(32)
	mm_smoke = _crear_multimesh(
		TAM_QUAD_HUMO,
		Color(0.40, 0.38, 0.36, 0.40),
		BaseMaterial3D.BLEND_MODE_MIX,
		disco,
		aabb)
	add_child(mm_smoke)

	print("[RENDER] ✓ GPUParticles3D (fuego) + MultiMesh (humo) listos")

# Quad billboard con textura disco. Mesh y material compartidos por todas
# las instancias de cada multimesh.
func _crear_multimesh(tam: float, color: Color, blend: int,
		disco: ImageTexture, aabb: AABB) -> MultiMeshInstance3D:
	var quad := QuadMesh.new()
	quad.size = Vector2(tam, tam)

	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.billboard_mode = BaseMaterial3D.BILLBOARD_ENABLED
	mat.billboard_keep_scale = true
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.blend_mode = blend
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	mat.albedo_texture = disco
	mat.albedo_color = color
	mat.no_depth_test = false
	mat.disable_receive_shadows = true
	quad.material = mat

	var mm := MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.use_colors = false
	mm.mesh = quad
	mm.instance_count = 0

	var mmi := MultiMeshInstance3D.new()
	mmi.multimesh = mm
	mmi.custom_aabb = aabb
	return mmi

# Disco con falloff radial. Se genera una vez y se reusa en ambos
# materiales. 32×32 RGBA8 = 4 KB, despreciable.
func _crear_disco_tex(tam: int) -> ImageTexture:
	var img := Image.create(tam, tam, false, Image.FORMAT_RGBA8)
	var centro := tam / 2.0
	for y in tam:
		for x in tam:
			var dx := x - centro + 0.5
			var dy := y - centro + 0.5
			var d := sqrt(dx * dx + dy * dy) / centro
			var a := clampf(1.0 - d, 0.0, 1.0)
			a = a * a * (3.0 - 2.0 * a)  # smoothstep manual
			img.set_pixel(x, y, Color(1, 1, 1, a))
	return ImageTexture.create_from_image(img)

func _actualizar_render():
	if emision_burning_dirty:
		_volcar_emision_burning()
		emision_burning_dirty = false
	if mm_smoke_dirty:
		_volcar_multimesh(mm_smoke, celdas_smoke)
		mm_smoke_dirty = false
	if splat_dirty and splat_tex:
		splat_tex.update(splat_img)
		splat_dirty = false

# Vuelca las posiciones de celdas_burning como puntos de emisión del
# GPUParticles3D. Cada posición ocupa un texel RGBF (12 bytes); con
# pocos miles de celdas la textura cabe holgadamente.
func _volcar_emision_burning() -> void:
	if particles_burning == null: return
	var n := celdas_burning.size()
	if n == 0:
		particles_burning.emitting = false
		return
	var img := Image.create(n, 1, false, Image.FORMAT_RGBF)
	var i := 0
	for clave in celdas_burning:
		var pos: Vector3 = celdas_burning[clave]
		img.set_pixel(i, 0, Color(pos.x, pos.y, pos.z))
		i += 1
	var tex := ImageTexture.create_from_image(img)
	var pm: ParticleProcessMaterial = particles_burning.process_material
	pm.emission_point_count = n
	pm.emission_point_texture = tex
	# 50 partículas/celda capeado a 30k. Da llamarada visible sin
	# desmadrar la GPU cuando el frente crece.
	particles_burning.amount = mini(50 * n, 30000)
	particles_burning.emitting = true

# Vuelca un dict {clave → Vector3 mundo} en el MultiMesh.
# Reescribimos todas las instancias en cada update; con N ≤ ~50k esto
# va sobrado (cada transform es 12 floats; un dict de 50k items se
# itera en ~5 ms en GDScript). Si en el futuro hace falta optimizar,
# se puede pasar a multimesh.buffer = PackedFloat32Array de golpe.
func _volcar_multimesh(mmi: MultiMeshInstance3D, celdas: Dictionary) -> void:
	if mmi == null: return
	var mm := mmi.multimesh
	var n := celdas.size()
	mm.instance_count = n
	if n == 0:
		mmi.visible = false
		return
	mmi.visible = true
	var i := 0
	for clave in celdas:
		var pos: Vector3 = celdas[clave]
		mm.set_instance_transform(i, Transform3D(Basis(), pos))
		i += 1

# ── Overlay debug de cuadrantes activos ─────────────────────────────────
# Por cada cuadrante activo del motor pintamos un PlaneMesh horizontal
# (50×50 m) translúcido verde sobre el terreno. Usamos MultiMesh para
# que escalen a 800+ instancias sin coste de drawcall por cuadrante.
# Default: oculto. Toggle con tecla Q.
func _setup_overlay_quadrants():
	var plane := PlaneMesh.new()
	# PlaneMesh por defecto ya es horizontal (normal +Y).
	plane.size = Vector2(50.0, 50.0)

	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.albedo_color = QUADRANTS_COLOR
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	mat.disable_receive_shadows = true
	plane.material = mat

	var mm := MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.use_colors = false
	mm.mesh = plane
	mm.instance_count = 0

	mm_quadrants = MultiMeshInstance3D.new()
	mm_quadrants.multimesh = mm
	mm_quadrants.custom_aabb = AABB(
		Vector3(-TERRENO_W / 2.0, 0.0, -TERRENO_D / 2.0),
		Vector3(TERRENO_W, 300.0, TERRENO_D))
	mm_quadrants.visible = false
	add_child(mm_quadrants)

	# HTTP + Timer separados para no acoplarlo al pipeline de tick.
	http_quadrants = HTTPRequest.new()
	add_child(http_quadrants)
	http_quadrants.request_completed.connect(_on_quadrants)

	quadrants_timer = Timer.new()
	add_child(quadrants_timer)
	quadrants_timer.wait_time = QUADRANTS_REFRESH_S
	quadrants_timer.timeout.connect(_pedir_quadrants)
	# El timer no arranca aquí — solo cuando overlay esté activo.

	print("[QUADRANTS] ✓ overlay listo (tecla Q para alternar)")

func _toggle_overlay_quadrants():
	overlay_quadrants_activo = not overlay_quadrants_activo
	mm_quadrants.visible = overlay_quadrants_activo
	if overlay_quadrants_activo:
		_pedir_quadrants()         # primer refresh inmediato
		quadrants_timer.start()
	else:
		quadrants_timer.stop()
		# Vaciar instancias para liberar memoria mientras está oculto.
		mm_quadrants.multimesh.instance_count = 0
	_refrescar_btn_quadrants()
	print("[QUADRANTS] %s" % ("ON" if overlay_quadrants_activo else "OFF"))

func _pedir_quadrants():
	http_quadrants.request(API_BASE + "/quadrants")

func _on_quadrants(_r, code, _h, body):
	if code != 200:
		print("[QUADRANTS] backend respondió %d" % code)
		return
	var json = JSON.new()
	json.parse(body.get_string_from_utf8())
	var data = json.get_data()
	if not overlay_quadrants_activo:
		# Toggle apagado justo antes de que llegara la respuesta.
		return
	_volcar_quadrants(data)

# Vuelca la lista de ids activos al MultiMesh. Calcula la posición
# central de cada cuadrante en coordenadas mundo Godot (terreno
# centrado en (0, 0)) y la altura del DEM bajo el centro.
func _volcar_quadrants(data: Dictionary) -> void:
	var activos: Array = data.get("activos", [])
	var shape: Array = data.get("shape", [0, 0])
	var tam: Array = data.get("tamano_celdas", [50, 50])
	var qx_total: int = shape[0]
	var tam_x: int = tam[0]
	var tam_z: int = tam[1]
	if qx_total <= 0:
		mm_quadrants.multimesh.instance_count = 0
		return

	var mm := mm_quadrants.multimesh
	mm.instance_count = activos.size()

	var i := 0
	for qid_v in activos:
		var qid: int = qid_v
		var qx: int = qid % qx_total
		var qz: int = qid / qx_total
		# Centro del cuadrante en coordenadas mundo (motor / colisión).
		var cx_m: float = qx * tam_x + tam_x / 2.0
		var cz_m: float = qz * tam_z + tam_z / 2.0
		# Pasar a coordenadas Godot (terreno centrado en 0,0).
		var px: float = cx_m - TERRENO_W / 2.0
		var pz: float = cz_m - TERRENO_D / 2.0
		var py: float = _altura_mundo(px, pz) + QUADRANTS_ALTURA
		mm.set_instance_transform(i, Transform3D(Basis(), Vector3(px, py, pz)))
		i += 1

# ── Overlay /stats ──────────────────────────────────────────────────────
# Label monospace en la esquina inferior izquierda con el desglose de
# ms por fase del tick + iters medias del Jacobi. Timer 1 Hz solo
# corre cuando el overlay está visible (cero coste cuando OFF).
func _setup_overlay_stats():
	if pantalla_hud == null:
		push_error("[STATS] pantalla_hud no existe — _setup_hud antes")
		return

	stats_label = Label.new()
	stats_label.text = ""
	stats_label.add_theme_font_size_override("font_size", 13)
	# Fondo semitransparente para legibilidad sobre el terreno.
	var stylebox := StyleBoxFlat.new()
	stylebox.bg_color = Color(0, 0, 0, 0.55)
	stylebox.content_margin_left = 10
	stylebox.content_margin_right = 10
	stylebox.content_margin_top = 8
	stylebox.content_margin_bottom = 8
	stats_label.add_theme_stylebox_override("normal", stylebox)
	stats_label.add_theme_color_override("font_color", Color(0.92, 1.0, 0.92))
	stats_label.set_anchors_and_offsets_preset(Control.PRESET_BOTTOM_LEFT)
	stats_label.offset_left = 20
	stats_label.offset_top = -260
	stats_label.offset_right = 320
	stats_label.offset_bottom = -20
	stats_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	stats_label.visible = false
	pantalla_hud.add_child(stats_label)

	http_stats = HTTPRequest.new()
	add_child(http_stats)
	http_stats.request_completed.connect(_on_stats_overlay)

	stats_timer = Timer.new()
	add_child(stats_timer)
	stats_timer.wait_time = STATS_REFRESH_S
	stats_timer.timeout.connect(_pedir_stats)

	print("[STATS] ✓ overlay listo (tecla D para alternar)")

func _toggle_overlay_stats():
	overlay_stats_activo = not overlay_stats_activo
	stats_label.visible = overlay_stats_activo
	if overlay_stats_activo:
		_pedir_stats()
		stats_timer.start()
	else:
		stats_timer.stop()
	_refrescar_btn_stats()
	print("[STATS] %s" % ("ON" if overlay_stats_activo else "OFF"))

func _pedir_stats():
	http_stats.request(API_BASE + "/stats")

func _on_stats_overlay(_r, code, _h, body):
	if code != 200:
		return
	if not overlay_stats_activo:
		return
	var json = JSON.new()
	if json.parse(body.get_string_from_utf8()) != OK:
		return
	stats_label.text = _formatear_stats(json.get_data())

# Genera la tabla mostrada en el overlay. Convierte ns acumulados desde
# /reset a ms/tick y los ordena por coste descendente. Filtra fases con
# coste despreciable (<0.05 ms/tick) para que la tabla quede limpia.
func _formatear_stats(d: Dictionary) -> String:
	var ticks: int = int(d.get("ticks", 0))
	if ticks <= 0:
		return "STATS\n(sin ticks aún — ignita algo)"

	var fases := ["presion", "adveccion", "buoyancy", "reaccion",
				  "sostener", "halos", "desact", "act", "viento"]
	var items := []
	var total_ms := 0.0
	for f in fases:
		var ns: float = float(d.get(f, 0))
		var ms_tick: float = ns / 1_000_000.0 / float(ticks)
		total_ms += ms_tick
		if ms_tick >= 0.05:
			items.append([f, ms_tick])
	items.sort_custom(func(a, b): return a[1] > b[1])

	var lineas := PackedStringArray()
	lineas.append("── STATS  ticks=%d ──" % ticks)
	for it in items:
		var pct := 0.0
		if total_ms > 0.0:
			pct = it[1] / total_ms * 100.0
		lineas.append("  %-10s %7.2f ms  (%4.1f%%)" % [it[0], it[1], pct])
	lineas.append("  %-10s %7.2f ms" % ["TOTAL", total_ms])

	var calls: int = int(d.get("presion_calls", 0))
	if calls > 0:
		var iters: int = int(d.get("presion_iters", 0))
		lineas.append("")
		lineas.append("Jacobi: %.1f iters/call" % (float(iters) / float(calls)))
	return "\n".join(lineas)

# ── Diffs ─────────────────────────────────────────────────────────────────────
# El motor emite CHANGED con tres coordenadas (x, y, z). `y` es el nivel
# vertical local del subgrid [0, NIVELES_Y_MOTOR). El motor calcula
# flotabilidad (aplicarBuoyancy) + advección, así que el humo sube de
# verdad por la columna. Aquí lo posicionamos en su altura real, no
# aplastado al suelo.
#
# Clave del set: "x,y,z" para no colisionar entre niveles verticales
# (una columna SMOKE de 10 celdas debe verse como 10 quads apilados,
# no como uno solo).
func _aplicar_diffs(changed: Array):
	for celda in changed:
		var x: int = celda["x"]
		var y: int = celda["y"]
		var z: int = celda["z"]
		var estado: String = celda["state"]
		var clave_xyz := "%d,%d,%d" % [x, y, z]
		var altura_terreno := _altura(x, z)
		var px := x - TERRENO_W / 2.0
		var pz := z - TERRENO_D / 2.0

		match estado:
			"BURNING":
				# BURNING está siempre en y_superficie (sólo FUEL arde, y
				# FUEL solo existe en la superficie). Lo posicionamos sobre
				# el terreno Godot — evita el error de redondeo del mapeo
				# elevacion_a_y (~±3.84 m por nivel).
				celdas_burning[clave_xyz] = Vector3(px, altura_terreno + ALTURA_FUEGO, pz)
				_quitar_smoke(clave_xyz)
				emision_burning_dirty = true
				_marcar_ceniza(x, z)

			"SMOKE":
				_marcar_ceniza(x, z)
				_quitar_burning(clave_xyz)
				# Toggle de humo apagado: filtro completo en cliente.
				# El motor sigue emitiendo SMOKE real (BURNING→SMOKE de
				# superficie) aunque SMOKE_VIRTUAL esté off; el usuario
				# no quiere verlo tampoco. Coherente con "Humo: OFF".
				if not humo_virtual_activo:
					_quitar_smoke(clave_xyz)
					continue
				# Niveles muy bajos: residual sobre el suelo donde la
				# ceniza ya está pintada. Sumamos el descarte aquí.
				if y < WY_DESCARTE_SMOKE:
					_quitar_smoke(clave_xyz)
					continue
				# Altura real motor → Godot. Clamp a un mínimo sobre el
				# terreno para que el redondeo no entierre el quad.
				var py := maxf(float(y) * ALTURA_NIVEL, altura_terreno + 1.0)
				celdas_smoke[clave_xyz] = Vector3(px, py, pz)
				mm_smoke_dirty = true

			_:
				# AIR, FUEL — la celda dejó de ser visible. La ceniza ya
				# está en el splat si en algún momento ardió.
				_quitar_burning(clave_xyz)
				_quitar_smoke(clave_xyz)

func _quitar_burning(clave: String) -> void:
	if celdas_burning.erase(clave):
		emision_burning_dirty = true

func _quitar_smoke(clave: String) -> void:
	if celdas_smoke.erase(clave):
		mm_smoke_dirty = true

# Marca una celda como "ya ardió" pintando el canal G del splat. Idempotente:
# si la celda ya estaba marcada, no hace nada. El update real de la textura
# se batchea en _process (splat_dirty) para no llamar a splat_tex.update()
# una vez por celda.
func _marcar_ceniza(x: int, z: int) -> void:
	var clave := "%d,%d" % [x, z]
	if celdas_ardidas.has(clave):
		return
	celdas_ardidas[clave] = true
	if splat_img == null:
		return
	var col := splat_img.get_pixel(x, z)
	splat_img.set_pixel(x, z, Color(col.r, 1.0, 0.0, 1.0))
	splat_dirty = true

func _process(delta):
	_actualizar_render()
	_actualizar_indicador_tiempo()
	if not camara_libre_cam.current:
		if pintando_camino:
			_pintar_camino_en(get_viewport().get_mouse_position())
		elif borrando_camino:
			_borrar_camino_en(get_viewport().get_mouse_position())

	# Fin del incendio: 5 s seguidos sin celdas ardiendo (tras haber ardido).
	if fase == Fase.QUEMA:
		if not celdas_burning.is_empty():
			ha_ardido = true
			tiempo_sin_fuego = 0.0
		elif ha_ardido:
			tiempo_sin_fuego += delta
			if tiempo_sin_fuego >= SEG_SIN_FUEGO_FIN:
				_terminar_incendio()

# ── HTTP ──────────────────────────────────────────────────────────────────────
func _setup_http():
	http_tick = HTTPRequest.new(); add_child(http_tick)
	http_tick.request_completed.connect(_on_tick)
	http_snapshot = HTTPRequest.new(); add_child(http_snapshot)
	http_snapshot.request_completed.connect(_on_snapshot)
	http_ignite = HTTPRequest.new(); add_child(http_ignite)
	http_ignite.request_completed.connect(_on_ignite)
	http_reset = HTTPRequest.new(); add_child(http_reset)
	http_reset.request_completed.connect(_on_reset)

	tick_timer = Timer.new(); add_child(tick_timer)
	tick_timer.wait_time = INTERVALOS_TICK[velocidad_sim]
	tick_timer.timeout.connect(_lanzar_tick)

	http_firebreak = HTTPRequest.new(); add_child(http_firebreak)
	http_firebreak.request_completed.connect(_on_firebreak)
	http_firebreak_delete = HTTPRequest.new(); add_child(http_firebreak_delete)
	http_firebreak_delete.request_completed.connect(_on_firebreak_delete)

	http_trazar = HTTPRequest.new(); add_child(http_trazar)
	http_trazar.request_completed.connect(_on_trazar)

	# Defaults de los pesos del A*: una sola vez al arrancar, son estáticos.
	# Hasta que lleguen, los sliders quedan deshabilitados y el trazado usa los
	# defaults del backend (no se envía 'pesos').
	http_trazar_defaults = HTTPRequest.new(); add_child(http_trazar_defaults)
	http_trazar_defaults.request_completed.connect(_on_trazar_defaults)
	http_trazar_defaults.request(API_BASE + "/trazar/defaults")

	http_resultado = HTTPRequest.new(); add_child(http_resultado)
	http_resultado.request_completed.connect(_on_resultado)
	http_resultado.use_threads = true   # /resultado corre una baseline: no bloquear

	http_viento = HTTPRequest.new(); add_child(http_viento)
	http_viento.request_completed.connect(_on_viento)

	http_humo = HTTPRequest.new(); add_child(http_humo)
	http_humo.request_completed.connect(_on_humo)

	# Descarga del fuel_map. Una sola vez al arrancar, el
	# mapa es estático. Hasta que llegue, el shader usa hint_default_white
	# y el tinte se aplica al máximo (sin clasificación de vegetación).
	http_fuel_map = HTTPRequest.new(); add_child(http_fuel_map)
	http_fuel_map.request_completed.connect(_on_fuel_map)
	# Buffer mayor: el mapa son ~2.2 MB y HTTPRequest los descarga
	# completos en un buffer en memoria.
	http_fuel_map.use_threads = true
	http_fuel_map.body_size_limit = 8 * 1024 * 1024
	http_fuel_map.request(API_BASE + "/fuel_map")

func _on_fuel_map(_result, code, headers, body):
	if code != 200:
		push_warning("[FUEL_MAP] backend respondió %d" % code)
		return
	# Las dimensiones vienen en headers HTTP (X-Width, X-Height).
	var w := 0
	var h := 0
	for header in headers:
		var partes := (header as String).split(":", true, 1)
		if partes.size() != 2:
			continue
		var clave := partes[0].strip_edges().to_lower()
		var valor := partes[1].strip_edges()
		if clave == "x-width":
			w = int(valor)
		elif clave == "x-height":
			h = int(valor)
	if w <= 0 or h <= 0 or body.size() != w * h:
		push_error("[FUEL_MAP] dimensiones inconsistentes w=%d h=%d body=%d" % [w, h, body.size()])
		return
	# Image.create_from_data acepta PackedByteArray con FORMAT_R8.
	var img := Image.create_from_data(w, h, false, Image.FORMAT_R8, body)
	fuel_map_tex = ImageTexture.create_from_image(img)
	# Pasamos la textura al shader del terreno.
	var mesh_inst: MeshInstance3D = $StaticBody3D/MeshInstance3D
	var mat: ShaderMaterial = mesh_inst.get_active_material(0) as ShaderMaterial
	if mat:
		mat.set_shader_parameter("fuel_map", fuel_map_tex)
	print("[FUEL_MAP] ✓ %dx%d cargado en shader" % [w, h])

func _on_firebreak(_r, code, _h, _body):
	if code != 200:
		print("[FIREBREAK] backend respondió %d" % code)

func _on_firebreak_delete(_r, code, _h, _body):
	if code != 200:
		print("[FIREBREAK DEL] backend respondió %d" % code)

func _on_viento(_r, code, _h, _body):
	if code != 200:
		print("[VIENTO] backend respondió %d" % code)

func _on_humo(_r, code, _h, _body):
	if code != 200:
		print("[HUMO] backend respondió %d" % code)

func _pedir_snapshot():
	http_snapshot.request(API_BASE + "/snapshot")

func _on_snapshot(_r, code, _h, body):
	if code != 200: return
	var json = JSON.new()
	json.parse(body.get_string_from_utf8())
	# Reset duro: si el backend no manda esa celda, no debe existir aquí.
	# Nota: la ceniza no la limpiamos — el splat sigue siendo la huella
	# del historial. Solo /reset (botón R) borra ceniza.
	celdas_burning.clear()
	celdas_smoke.clear()
	emision_burning_dirty = true
	mm_smoke_dirty = true
	for c in json.get_data().get("cells", []):
		_aplicar_diffs([c])
	print("[SNAPSHOT] %d burning / %d smoke" % [celdas_burning.size(), celdas_smoke.size()])

func _lanzar_tick():
	if not tick_en_curso:
		tick_en_curso = true
		http_tick.request(API_BASE + "/tick", [], HTTPClient.METHOD_POST)

func _on_tick(_r, code, _h, body):
	tick_en_curso = false
	tick_count += 1
	if code != 200: return
	var json = JSON.new()
	json.parse(body.get_string_from_utf8())
	var changed = json.get_data().get("changed", [])
	if changed.size() > 0:
		_aplicar_diffs(changed)
	var n = celdas_burning.size() + celdas_smoke.size()
	if n != celdas_anteriores:
		print("[TICK %d] %d activas (%d burning + %d smoke) Δ%+d" % [
			tick_count, n, celdas_burning.size(), celdas_smoke.size(),
			n - celdas_anteriores])
		celdas_anteriores = n
	if DEBUG_DIFFS and tick_count % DEBUG_CADA_N_TICKS == 0:
		_imprimir_debug_diffs(changed)

# Inspecciona los diffs del tick actual: cuántos por estado y cómo se
# distribuye el nivel y de los SMOKE. Sirve para confirmar de dónde
# viene (o no viene) la columna de humo. Cuando se cierre la duda,
# bajar DEBUG_DIFFS a false.
func _imprimir_debug_diffs(changed: Array) -> void:
	if changed.is_empty():
		print("[DBG %d] sin diffs" % tick_count)
		return
	var por_estado := {}
	var y_smoke := []
	var y_burning := []
	for c in changed:
		var st: String = c.get("state", "?")
		por_estado[st] = por_estado.get(st, 0) + 1
		var y: int = c.get("y", -1)
		if st == "SMOKE":
			y_smoke.append(y)
		elif st == "BURNING":
			y_burning.append(y)
	var resumen := PackedStringArray()
	for k in por_estado:
		resumen.append("%s=%d" % [k, por_estado[k]])
	var rango := func(arr: Array) -> String:
		if arr.is_empty(): return "—"
		var mn: int = arr[0]
		var mx: int = arr[0]
		var sum := 0
		for v in arr:
			if v < mn: mn = v
			if v > mx: mx = v
			sum += v
		return "min=%d max=%d avg=%.1f" % [mn, mx, float(sum) / arr.size()]
	print("[DBG %d] diffs(%d): %s | y_BURN[%s] | y_SMOKE[%s]" % [
		tick_count, changed.size(), " ".join(resumen),
		rango.call(y_burning), rango.call(y_smoke)])

func _ignitar(x: int, z: int):
	var b = JSON.stringify({"x": x, "z": z})
	http_ignite.request(API_BASE + "/ignite",
		["Content-Type: application/json"], HTTPClient.METHOD_POST, b)
	print("[IGNITE] (%d, %d)" % [x, z])

func _on_ignite(_r, code, _h, _body):
	if code != 200: print("[IGNITE] ✗ %d" % code)

func _reset():
	tick_count = 0
	celdas_anteriores = 0
	celdas_burning.clear()
	celdas_smoke.clear()
	celdas_ardidas.clear()
	emision_burning_dirty = true
	mm_smoke_dirty = true
	# Splat: limpiar imagen y textura (cortafuegos R + ceniza G)
	if splat_img:
		splat_img.fill(Color(0, 0, 0, 1))
		if splat_tex:
			splat_tex.update(splat_img)
		splat_dirty = false
	# Terraformado: restaurar la altura real (no 0) al resetear.
	if terraform_img and not alturas_norm.is_empty():
		terraform_img = Image.create_from_data(
			TERRENO_W, TERRENO_D, false, Image.FORMAT_RF, alturas_norm.to_byte_array())
		if terraform_tex:
			terraform_tex.update(terraform_img)
	celdas_firebreak_pintadas.clear()
	celdas_firebreak_lote.clear()
	celdas_firebreak_borrar_lote.clear()
	_limpiar_seleccion_auto()   # Cancela selección y quita marcadores
	_limpiar_marcadores_foco()  # quita las esferas rojas de los focos
	# Vuelve a la fase de pintado.
	fase = Fase.PINTAR
	ha_ardido = false
	tiempo_sin_fuego = 0.0
	if timer_incendio:
		timer_incendio.stop()
	if tick_timer:
		tick_timer.start()       # reanuda el bucle (se paró al evaluar)
	if label_fase:
		label_fase.text = "Fase: pintar cortafuegos"
	if panel_eval:
		panel_eval.visible = false
	pintando_camino = false
	borrando_camino = false
	# Viento: a (0,0) local (la API ya se resetea ella)
	viento_vx = 0.0
	viento_vz = 0.0
	if rosa_viento:
		rosa_viento.set_viento(0.0, 0.0)
	# Intensidad cortafuegos vuelve al default
	intensidad_cortafuegos = 1.0
	if slider_intensidad:
		slider_intensidad.set_value_no_signal(1.0)
		label_intensidad.text = "100 %"
	# Velocidad: vuelve a NORMAL
	_set_velocidad(VelocidadSim.NORMAL)
	http_reset.request(API_BASE + "/reset", [], HTTPClient.METHOD_POST)
	print("=== RESET ===")

func _on_reset(_r, code, _h, _body):
	if code == 200:
		_pedir_snapshot()

# ── Input ─────────────────────────────────────────────────────────────────────
func _input(event):
	# `not event.echo`: las teclas que se mantienen pulsadas disparan
	# eventos eco a 30+ Hz que provocaban toggles aleatorios (Q, H,
	# velocidad…). Con este filtro cada pulsación física = un disparo.
	if event is InputEventKey and event.pressed and not event.echo:
		match event.keycode:
			KEY_1: _cambiar_camara(0)
			KEY_2: _cambiar_camara(1)
			KEY_3: _cambiar_camara(2)
			KEY_4: _cambiar_camara(3)
			KEY_5: _cambiar_camara(4)
			KEY_6: _cambiar_camara(5)
			KEY_7: _activar_camara_libre()
			KEY_8: _cambiar_camara(6)   # cenital ortográfica
			KEY_R: _reset()
			KEY_F11: _toggle_pantalla_completa()
			KEY_F:
				if not camara_libre_cam.current:
					_set_herramienta(Herramienta.IGNITAR)
			KEY_C:
				if not camara_libre_cam.current:
					_set_herramienta(Herramienta.CAMINO)
			KEY_E:
				if not camara_libre_cam.current:
					_set_herramienta(Herramienta.GOMA)
			KEY_A:
				if not camara_libre_cam.current:
					_set_herramienta(Herramienta.AUTO)
			KEY_V:
				if not camara_libre_cam.current:
					var siguiente := (velocidad_sim + 1) % 3
					_set_velocidad(siguiente as VelocidadSim)
			KEY_H:
				if not camara_libre_cam.current:
					_toggle_humo()
			KEY_Q:
				if not camara_libre_cam.current:
					_toggle_overlay_quadrants()
			KEY_D:
				if not camara_libre_cam.current:
					_toggle_overlay_stats()
			KEY_TAB:
				if camara_libre_cam.current:
					if raton_capturado:
						Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
						raton_capturado = false
					else:
						Input.mouse_mode = Input.MOUSE_MODE_CAPTURED
						raton_capturado = true

	if event is InputEventMouseMotion and raton_capturado and camara_libre_cam.current:
		camara_libre_node.rotate_y(-event.relative.x * SENSIBILIDAD_RATON)
		var rot_x = camara_libre_cam.rotation.x - event.relative.y * SENSIBILIDAD_RATON
		rot_x = clamp(rot_x, -PI/2 + 0.1, PI/2 - 0.1)
		camara_libre_cam.rotation.x = rot_x


func _unhandled_input(event):
	if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT:
		if camara_libre_cam.current:
			return  # cámara libre nunca actúa sobre el terreno
		if event.pressed:
			match herramienta_actual:
				Herramienta.IGNITAR:
					_click_ignitar(event.position)
				Herramienta.CAMINO:
					pintando_camino = true
					_pintar_camino_en(event.position)
				Herramienta.GOMA:
					borrando_camino = true
					_borrar_camino_en(event.position)
				Herramienta.AUTO:
					_click_auto(event.position)
		else:
			if pintando_camino:
				pintando_camino = false
				_enviar_lote_firebreak()
			if borrando_camino:
				borrando_camino = false
				_enviar_lote_firebreak_borrar()

func _click_ignitar(screen_pos: Vector2):
	if fase == Fase.EVALUADO:
		return   # incendio terminado: reset (R) para volver a empezar
	var celda = _raycast_a_celda(screen_pos)
	if celda.x < 0: return
	# La primera chispa pasa de PINTAR a QUEMA.
	if fase == Fase.PINTAR:
		_entrar_quema()
	_ignitar(celda.x, celda.y)
	_marcar_foco(celda.x, celda.y)


# ── Trazado automático ──────────────────────────────────────────────────
func _click_auto(screen_pos: Vector2):
	if fase != Fase.PINTAR: return   # trazado solo en fase de pintado
	var celda = _raycast_a_celda(screen_pos)
	if celda.x < 0: return
	if auto_origen.x < 0:
		# 1er click: fijar origen. Limpia una selección previa por si acaso.
		_limpiar_seleccion_auto()
		auto_origen = celda
		marcador_origen = _crear_marcador(Color(0.2, 0.8, 1.0))   # cian = origen
		_poner_marcador(marcador_origen, celda.x, celda.y)
		print("[AUTO] origen (%d, %d) — marca el destino" % [celda.x, celda.y])
	else:
		# 2º click: fijar destino y pedir el camino al backend.
		marcador_destino = _crear_marcador(Color(1.0, 0.5, 0.2))  # naranja = destino
		_poner_marcador(marcador_destino, celda.x, celda.y)
		_pedir_trazado(auto_origen, celda)
		auto_origen = Vector2i(-1, -1)   # listo para una nueva selección


func _pedir_trazado(origen: Vector2i, destino: Vector2i):
	# Los pesos del A* se leen aquí, en el momento del trazado. Solo se
	# envían si los defaults ya llegaron; si no, se omite 'pesos' y el backend
	# usa sus propios defaults (no mandamos ceros de sliders sin inicializar).
	var cuerpo := {
		"origen":  {"x": origen.x, "z": origen.y},
		"destino": {"x": destino.x, "z": destino.y},
	}
	var pesos := {}
	if not pesos_default.is_empty():
		for nombre in sliders_peso:
			pesos[nombre] = sliders_peso[nombre].value
		cuerpo["pesos"] = pesos
	http_trazar.request(API_BASE + "/trazar",
		["Content-Type: application/json"], HTTPClient.METHOD_POST, JSON.stringify(cuerpo))
	print("[AUTO] pidiendo camino (%d,%d)→(%d,%d) pesos=%s" % [
		origen.x, origen.y, destino.x, destino.y, str(pesos) if pesos else "(default)"])


func _on_trazar(_r, code, _h, body):
	if code != 200:
		print("[AUTO] backend respondió %d" % code)
		return
	var datos = JSON.parse_string(body.get_string_from_utf8())
	if datos == null or not datos.has("cells"):
		print("[AUTO] respuesta inválida")
		return
	var celdas: Array = datos["cells"]
	if celdas.is_empty():
		print("[AUTO] sin camino entre los puntos")
		return
	# Reutiliza el flujo manual: pinta cada celda del camino con la brocha (mismo
	# código que el pincel) y envía el lote a /firebreak. Un solo update de textura.
	var dirty := false
	for c in celdas:
		if _pintar_celda_brocha(int(c[0]), int(c[1])):
			dirty = true
	if dirty:
		splat_tex.update(splat_img)
		terraform_tex.update(terraform_img)
	_enviar_lote_firebreak()
	print("[AUTO] camino de %d celdas pintado y enviado" % celdas.size())


func _on_trazar_defaults(_r, code, _h, body):
	# Inicializa los sliders de pesos con los defaults del backend.
	if code != 200:
		print("[PESOS] no se pudieron cargar los defaults (%d); sliders deshabilitados" % code)
		return
	var datos = JSON.parse_string(body.get_string_from_utf8())
	if typeof(datos) != TYPE_DICTIONARY:
		print("[PESOS] respuesta de /trazar/defaults inválida")
		return
	pesos_default = datos
	for nombre in sliders_peso:
		if datos.has(nombre):
			var s: HSlider = sliders_peso[nombre]
			s.value = float(datos[nombre])   # dispara value_changed → actualiza el label
			s.editable = true
	if btn_reset_pesos:
		btn_reset_pesos.disabled = false
	print("[PESOS] defaults del A* cargados: ", datos)


func _reset_pesos():
	# Devuelve los 4 sliders al último default recibido del backend.
	for nombre in sliders_peso:
		if pesos_default.has(nombre):
			sliders_peso[nombre].value = float(pesos_default[nombre])


func _crear_marcador(color: Color) -> MeshInstance3D:
	var m := MeshInstance3D.new()
	var esfera := SphereMesh.new()
	esfera.radius = 5.0
	esfera.height = 10.0
	m.mesh = esfera
	var mat := StandardMaterial3D.new()
	mat.albedo_color = color
	mat.emission_enabled = true
	mat.emission = color
	mat.emission_energy_multiplier = 2.0
	m.material_override = mat
	add_child(m)
	return m


func _poner_marcador(m: MeshInstance3D, cx: int, cz: int):
	# Misma transformación celda→mundo que el resto de la escena.
	m.position = Vector3(cx - TERRENO_W / 2.0, _altura(cx, cz) + 8.0, cz - TERRENO_D / 2.0)


func _limpiar_seleccion_auto():
	auto_origen = Vector2i(-1, -1)
	if marcador_origen:
		marcador_origen.queue_free()
		marcador_origen = null
	if marcador_destino:
		marcador_destino.queue_free()
		marcador_destino = null


func _marcar_foco(cx: int, cz: int):
	# Esfera roja en cada punto de ignición (reutiliza el marcador de la
	# herramienta Auto). Se limpian en _reset.
	var m := _crear_marcador(Color(1.0, 0.15, 0.1))   # rojo = foco
	_poner_marcador(m, cx, cz)
	marcadores_foco.append(m)


func _limpiar_marcadores_foco():
	for m in marcadores_foco:
		if is_instance_valid(m):
			m.queue_free()
	marcadores_foco.clear()


# ── Evaluación / puntuación ──────────────────────────────────────────────
func _setup_panel_eval():
	# Contenedor a pantalla completa que CENTRA el panel de evaluación.
	# Mouse pass-through para no robar clicks fuera de la fase de evaluación.
	var centro := CenterContainer.new()
	centro.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	centro.mouse_filter = Control.MOUSE_FILTER_IGNORE
	pantalla_hud.add_child(centro)

	panel_eval = PanelContainer.new()
	panel_eval.custom_minimum_size = Vector2(380, 0)
	panel_eval.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var sb := StyleBoxFlat.new()
	sb.bg_color = Color(0.08, 0.09, 0.11, 0.96)
	sb.set_corner_radius_all(10)
	sb.set_content_margin_all(20)
	sb.set_border_width_all(2)
	sb.border_color = Color(0.42, 0.6, 0.86)
	panel_eval.add_theme_stylebox_override("panel", sb)
	panel_eval.visible = false
	panel_eval_vbox = VBoxContainer.new()
	panel_eval_vbox.add_theme_constant_override("separation", 8)
	panel_eval.add_child(panel_eval_vbox)
	centro.add_child(panel_eval)

	# Timer tope de 5 min del incendio. One-shot; se arranca en _entrar_quema.
	timer_incendio = Timer.new()
	timer_incendio.one_shot = true
	timer_incendio.timeout.connect(_terminar_incendio)
	add_child(timer_incendio)


# Leyenda de especies: color en el terreno + combustibilidad (fuel_coefficient).
# Anclada arriba a la derecha, justo debajo del indicador de tiempo. Colores y
# fuel son los de tools/alinear_hiperespectral.py (los que pinta especies_map.png).
func _setup_leyenda():
	var datos := [
		{"nombre": "Pino carrasco", "color": Color(0.0, 1.0, 1.0), "fuel": 0.95},
		{"nombre": "Vegetación alta", "color": Color(0.0, 0.0, 1.0), "fuel": 0.90},
		{"nombre": "Matorral", "color": Color(1.0, 0.0, 0.0), "fuel": 0.55},
		{"nombre": "Quejigo", "color": Color(1.0, 0.5, 0.0), "fuel": 0.50},
		{"nombre": "Encina", "color": Color(0.5, 0.0, 1.0), "fuel": 0.40},
		{"nombre": "Suelo desnudo", "color": Color(0.0, 1.0, 0.0), "fuel": 0.00},
		{"nombre": "Camino / cortafuegos", "color": Color(1.0, 0.0, 1.0), "fuel": 0.00},
	]

	var panel := PanelContainer.new()
	panel.set_anchors_and_offsets_preset(Control.PRESET_TOP_RIGHT)
	panel.offset_left = -300
	panel.offset_right = -16
	panel.offset_top = 54   # debajo del indicador de tiempo
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var sb := StyleBoxFlat.new()
	sb.bg_color = Color(0.10, 0.11, 0.13, 0.82)
	sb.set_corner_radius_all(6)
	sb.set_content_margin_all(10)
	panel.add_theme_stylebox_override("panel", sb)
	pantalla_hud.add_child(panel)

	var vbox := VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 4)
	vbox.mouse_filter = Control.MOUSE_FILTER_IGNORE
	panel.add_child(vbox)

	var titulo := Label.new()
	titulo.text = "Especies y combustibilidad"
	titulo.add_theme_font_size_override("font_size", 13)
	titulo.mouse_filter = Control.MOUSE_FILTER_IGNORE
	vbox.add_child(titulo)

	# Cabecera de columnas (un hueco del ancho del swatch + "especie" + "fuel").
	var cab := HBoxContainer.new()
	cab.add_theme_constant_override("separation", 8)
	cab.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var cab_pad := Control.new()
	cab_pad.custom_minimum_size = Vector2(16, 0)
	cab_pad.mouse_filter = Control.MOUSE_FILTER_IGNORE
	cab.add_child(cab_pad)
	var cab_nom := Label.new()
	cab_nom.text = "especie"
	cab_nom.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	cab_nom.add_theme_color_override("font_color", Color(0.65, 0.7, 0.78))
	cab_nom.mouse_filter = Control.MOUSE_FILTER_IGNORE
	cab.add_child(cab_nom)
	var cab_fuel := Label.new()
	cab_fuel.text = "fuel"
	cab_fuel.custom_minimum_size = Vector2(40, 0)
	cab_fuel.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	cab_fuel.add_theme_color_override("font_color", Color(0.65, 0.7, 0.78))
	cab_fuel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	cab.add_child(cab_fuel)
	vbox.add_child(cab)

	for e in datos:
		var fila := HBoxContainer.new()
		fila.add_theme_constant_override("separation", 8)
		fila.mouse_filter = Control.MOUSE_FILTER_IGNORE
		var sw := ColorRect.new()
		sw.color = e["color"]
		sw.custom_minimum_size = Vector2(16, 16)
		sw.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		sw.mouse_filter = Control.MOUSE_FILTER_IGNORE
		fila.add_child(sw)
		var nom := Label.new()
		nom.text = e["nombre"]
		nom.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		nom.mouse_filter = Control.MOUSE_FILTER_IGNORE
		fila.add_child(nom)
		var fl := Label.new()
		fl.text = "%.2f" % e["fuel"]
		fl.custom_minimum_size = Vector2(40, 0)
		fl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
		fl.mouse_filter = Control.MOUSE_FILTER_IGNORE
		fila.add_child(fl)
		vbox.add_child(fila)


func _entrar_quema():
	# La primera chispa cierra la fase de pintado y abre el incendio.
	fase = Fase.QUEMA
	ha_ardido = false
	tiempo_sin_fuego = 0.0
	timer_incendio.start(SEG_TIMER_INCENDIO)   # tope de 5 min
	if label_fase:
		label_fase.text = "Fase: incendio en curso"
	_refrescar_hud()


func _terminar_incendio():
	# Fin del incendio (5 s sin fuego o timer): evaluar lo que pasó.
	if fase != Fase.QUEMA:
		return
	fase = Fase.EVALUADO
	timer_incendio.stop()
	tick_timer.stop()        # congelar la vista mientras se evalúa
	if label_fase:
		label_fase.text = "Fase: evaluado (R para reiniciar)"
	_eval_mensaje("Evaluando el incendio…")
	http_resultado.request(API_BASE + "/resultado",
		["Content-Type: application/json"], HTTPClient.METHOD_POST, "{}")


func _on_resultado(_r, code, _h, body):
	if code != 200:
		_eval_mensaje("Error de evaluación (%d)" % code)
		return
	var d = JSON.parse_string(body.get_string_from_utf8())
	if d == null or not d.has("puntuacion"):
		_eval_mensaje("Respuesta inválida del backend")
		return
	_mostrar_puntuacion(d)


func _eval_mensaje(txt: String):
	for c in panel_eval_vbox.get_children():
		c.queue_free()
	var l := Label.new()
	l.text = txt
	panel_eval_vbox.add_child(l)
	panel_eval.visible = true


func _mostrar_puntuacion(d: Dictionary):
	for c in panel_eval_vbox.get_children():
		c.queue_free()
	var titulo := Label.new()
	titulo.text = "Resultado del incendio"
	titulo.add_theme_font_size_override("font_size", 20)
	titulo.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	panel_eval_vbox.add_child(titulo)

	var subt := Label.new()
	subt.text = "Puntuación: %.3f  (mayor = mejor)" % float(d["puntuacion"])
	subt.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	panel_eval_vbox.add_child(subt)

	var desg: Dictionary = d.get("desglose", {})
	for nombre in ["eficacia", "proteccion", "tiempo", "coste_eficiencia"]:
		if not desg.has(nombre):
			continue
		var fila := HBoxContainer.new()
		var etq := Label.new()
		etq.text = nombre
		etq.custom_minimum_size = Vector2(120, 0)
		fila.add_child(etq)
		var bar := ProgressBar.new()
		bar.min_value = 0.0
		bar.max_value = 1.0
		bar.value = float(desg[nombre]["valor"])
		bar.custom_minimum_size = Vector2(150, 0)
		fila.add_child(bar)
		panel_eval_vbox.add_child(fila)

	var crudos: Dictionary = d.get("factores_crudos", {})
	var info := Label.new()
	info.text = "salvada %d / sin cortafuegos %d · contenido: %s" % [
		int(crudos.get("area_salvada", 0)), int(crudos.get("area_baseline", 0)),
		("sí" if crudos.get("contenido", false) else "no")]
	info.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	panel_eval_vbox.add_child(info)

	var sep := HSeparator.new()
	panel_eval_vbox.add_child(sep)
	var footer := Label.new()
	footer.text = "Pulsa  R  para reiniciar"
	footer.add_theme_font_size_override("font_size", 17)
	footer.add_theme_color_override("font_color", Color(1.0, 0.85, 0.4))
	footer.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	panel_eval_vbox.add_child(footer)

	panel_eval.visible = true


func _pintar_camino_en(screen_pos: Vector2):
	if fase != Fase.PINTAR: return   # cortafuegos solo en fase de pintado
	var celda = _raycast_a_celda(screen_pos)
	if celda.x < 0: return
	if _pintar_celda_brocha(celda.x, celda.y):
		splat_tex.update(splat_img)
		terraform_tex.update(terraform_img)


# Pinta la huella de la brocha (cortafuegos + terraformado) centrada en (cx, cz)
# y acumula las celdas en el lote. NO actualiza las texturas (lo hace el caller,
# para poder batear varias brochas — p. ej. un camino A* entero — en un update).
# Devuelve true si pintó algo nuevo. Lo usan el pincel manual y el trazado automático (A*).
func _pintar_celda_brocha(cx: int, cz: int) -> bool:
	if splat_img == null: return false

	# Mínimo local del trazo: la franja se nivela (excava) a la altura más
	# baja de la huella. 1er barrido halla ese mínimo; 2º pinta con ese valor.
	var min_norm := 1.0
	for dz in range(-RADIO_BROCHA_CAMINO, RADIO_BROCHA_CAMINO + 1):
		for dx in range(-RADIO_BROCHA_CAMINO, RADIO_BROCHA_CAMINO + 1):
			if dx*dx + dz*dz > RADIO_BROCHA_CAMINO*RADIO_BROCHA_CAMINO:
				continue
			var x: int = cx + dx
			var z: int = cz + dz
			if x < 0 or x >= TERRENO_W or z < 0 or z >= TERRENO_D:
				continue
			min_norm = minf(min_norm, alturas_norm[z * TERRENO_W + x])

	# Excavar un poco por debajo del mínimo local para que el corte se note.
	var terra_norm := maxf(0.0, min_norm - TERRAFORM_OFFSET_NORM)

	var dirty := false
	for dz in range(-RADIO_BROCHA_CAMINO, RADIO_BROCHA_CAMINO + 1):
		for dx in range(-RADIO_BROCHA_CAMINO, RADIO_BROCHA_CAMINO + 1):
			if dx*dx + dz*dz > RADIO_BROCHA_CAMINO*RADIO_BROCHA_CAMINO:
				continue
			var x: int = cx + dx
			var z: int = cz + dz
			if x < 0 or x >= TERRENO_W or z < 0 or z >= TERRENO_D:
				continue
			var clave := "%d,%d" % [x, z]
			if celdas_firebreak_pintadas.has(clave):
				continue
			celdas_firebreak_pintadas[clave] = true
			# R = intensidad pintada (el shader hace smoothstep). Preserva G (ceniza).
			var col_actual := splat_img.get_pixel(x, z)
			splat_img.set_pixel(x, z,
				Color(intensidad_cortafuegos, col_actual.g, 0.0, 1.0))
			# Altura aplanada = mínimo local menos el offset de excavado.
			terraform_img.set_pixel(x, z, Color(terra_norm, 0.0, 0.0, 1.0))
			celdas_firebreak_lote.append([x, z])
			dirty = true
	return dirty


func _borrar_camino_en(screen_pos: Vector2):
	if fase != Fase.PINTAR: return
	if splat_img == null: return
	var celda = _raycast_a_celda(screen_pos)
	if celda.x < 0: return
	var dirty := false
	for dz in range(-RADIO_BROCHA_CAMINO, RADIO_BROCHA_CAMINO + 1):
		for dx in range(-RADIO_BROCHA_CAMINO, RADIO_BROCHA_CAMINO + 1):
			if dx*dx + dz*dz > RADIO_BROCHA_CAMINO*RADIO_BROCHA_CAMINO:
				continue
			var x: int = celda.x + dx
			var z: int = celda.y + dz
			if x < 0 or x >= TERRENO_W or z < 0 or z >= TERRENO_D:
				continue
			var clave := "%d,%d" % [x, z]
			if not celdas_firebreak_pintadas.has(clave):
				continue
			# Quitar marca local y restaurar splat a 0
			celdas_firebreak_pintadas.erase(clave)
			splat_img.set_pixel(x, z, Color(0, 0, 0, 1))
			# Al borrar, devolver la altura real de la celda (no 0, para
			# no dejar un sumidero si el shader la muestrea en el borde).
			terraform_img.set_pixel(x, z, Color(alturas_norm[z * TERRENO_W + x], 0.0, 0.0, 1.0))
			celdas_firebreak_borrar_lote.append([x, z])
			dirty = true
	if dirty:
		splat_tex.update(splat_img)
		terraform_tex.update(terraform_img)


func _raycast_a_celda(screen_pos: Vector2) -> Vector2i:
	var cam = get_viewport().get_camera_3d()
	if cam == null: return Vector2i(-1, -1)
	var espacio = get_viewport().get_world_3d().direct_space_state
	var origen = cam.project_ray_origin(screen_pos)
	var direccion = cam.project_ray_normal(screen_pos)
	var q = PhysicsRayQueryParameters3D.create(origen, origen + direccion * 10000.0)
	var r = espacio.intersect_ray(q)
	if r.is_empty(): return Vector2i(-1, -1)
	var hit: Vector3 = r["position"]
	var xm: int = clamp(int(hit.x + TERRENO_W / 2.0), 0, TERRENO_W - 1)
	var zm: int = clamp(int(hit.z + TERRENO_D / 2.0), 0, TERRENO_D - 1)
	return Vector2i(xm, zm)


func _enviar_lote_firebreak():
	if celdas_firebreak_lote.is_empty():
		return
	var payload = JSON.stringify({
		"cells": celdas_firebreak_lote,
		"intensidad": intensidad_cortafuegos
	})
	http_firebreak.request(API_BASE + "/firebreak",
		["Content-Type: application/json"], HTTPClient.METHOD_POST, payload)
	print("[FIREBREAK] enviadas %d celdas con intensidad %.2f" % [
		celdas_firebreak_lote.size(), intensidad_cortafuegos])
	celdas_firebreak_lote.clear()


func _enviar_lote_firebreak_borrar():
	if celdas_firebreak_borrar_lote.is_empty():
		return
	var payload = JSON.stringify({"cells": celdas_firebreak_borrar_lote})
	http_firebreak_delete.request(API_BASE + "/firebreak",
		["Content-Type: application/json"], HTTPClient.METHOD_DELETE, payload)
	print("[FIREBREAK DEL] borradas %d celdas al backend" % celdas_firebreak_borrar_lote.size())
	celdas_firebreak_borrar_lote.clear()


func _set_viento(vx: float, vz: float):
	var payload = JSON.stringify({"vx": vx, "vz": vz})
	http_viento.request(API_BASE + "/viento",
		["Content-Type: application/json"], HTTPClient.METHOD_POST, payload)


# Toggle del SMOKE virtual. Apaga el cuello I/O cuando no se
# quiere ver columna. El motor sigue calculando física igual.
func _toggle_humo():
	humo_virtual_activo = not humo_virtual_activo
	# 1) Notificar al motor para que deje de emitir / vuelva a emitir.
	var payload = JSON.stringify({"activo": humo_virtual_activo})
	http_humo.request(API_BASE + "/humo_virtual",
		["Content-Type: application/json"], HTTPClient.METHOD_POST, payload)
	# 2) Ocultar/mostrar el multimesh local. Esto es instantáneo, no
	#    espera al siguiente tick.
	if mm_smoke:
		mm_smoke.visible = humo_virtual_activo
	# 3) Si se apaga, vaciar el set local — el motor ya no nos va a
	#    avisar de los que estén actualmente como SMOKE virtual hasta
	#    que vuelvan a transitar.
	if not humo_virtual_activo:
		celdas_smoke.clear()
		mm_smoke_dirty = true
	else:
		# Al re-encender, pedimos snapshot para repoblar inmediatamente.
		_pedir_snapshot()
	_refrescar_btn_humo()
	print("[HUMO] %s" % ("ON" if humo_virtual_activo else "OFF"))


func _refrescar_btn_humo():
	if btn_humo == null: return
	btn_humo.text = "Humo: ON" if humo_virtual_activo else "Humo: OFF"
	btn_humo.modulate = Color(1.3, 1.3, 1.3) if humo_virtual_activo else Color(0.75, 0.75, 0.75)

func _refrescar_btn_quadrants():
	if btn_quadrants == null: return
	btn_quadrants.text = "Cuadrantes activos: ON" if overlay_quadrants_activo else "Cuadrantes activos: OFF"
	btn_quadrants.modulate = Color(1.3, 1.3, 1.3) if overlay_quadrants_activo else Color(0.75, 0.75, 0.75)

func _refrescar_btn_stats():
	if btn_stats == null: return
	btn_stats.text = "Rendimiento (ms/fase): ON" if overlay_stats_activo else "Rendimiento (ms/fase): OFF"
	btn_stats.modulate = Color(1.3, 1.3, 1.3) if overlay_stats_activo else Color(0.75, 0.75, 0.75)


func _altura_mundo(world_x: float, world_z: float) -> float:
	if alturas.is_empty():
		return 0.0
	# mundo (centrado en 0,0) → grid (0..W-1, 0..D-1)
	var fx := world_x + TERRENO_W / 2.0
	var fz := world_z + TERRENO_D / 2.0
	fx = clamp(fx, 0.0, float(TERRENO_W - 1))
	fz = clamp(fz, 0.0, float(TERRENO_D - 1))

	var x0 := int(fx)
	var z0 := int(fz)
	var x1 := mini(x0 + 1, TERRENO_W - 1)
	var z1 := mini(z0 + 1, TERRENO_D - 1)
	var tx := fx - float(x0)
	var tz := fz - float(z0)

	var h00 := alturas[z0 * TERRENO_W + x0]
	var h10 := alturas[z0 * TERRENO_W + x1]
	var h01 := alturas[z1 * TERRENO_W + x0]
	var h11 := alturas[z1 * TERRENO_W + x1]

	var h0 := lerpf(h00, h10, tx)
	var h1 := lerpf(h01, h11, tx)
	return lerpf(h0, h1, tz)

const ALTURA_OJOS = 15.0    # offset cámara sobre el suelo (mitad cápsula + ojo)
const FUERZA_SALTO = 20.0

func _physics_process(delta):
	if not camara_libre_cam.current:
		return
	if alturas.is_empty():
		return  # aún no se ha cargado el heightmap

	var pos := camara_libre_node.global_position

	# Movimiento horizontal según orientación de la cámara
	var input_dir := Vector3.ZERO
	if Input.is_key_pressed(KEY_W) or Input.is_key_pressed(KEY_UP):
		input_dir -= camara_libre_cam.global_transform.basis.z
	if Input.is_key_pressed(KEY_S) or Input.is_key_pressed(KEY_DOWN):
		input_dir += camara_libre_cam.global_transform.basis.z
	if Input.is_key_pressed(KEY_A) or Input.is_key_pressed(KEY_LEFT):
		input_dir -= camara_libre_cam.global_transform.basis.x
	if Input.is_key_pressed(KEY_D) or Input.is_key_pressed(KEY_RIGHT):
		input_dir += camara_libre_cam.global_transform.basis.x
	input_dir.y = 0.0
	if input_dir.length_squared() > 0.0:
		input_dir = input_dir.normalized() * VELOCIDAD_LIBRE * delta
	pos.x += input_dir.x
	pos.z += input_dir.z

	# Suelo desde el vector de alturas (NO raycast)
	var altura_minima := _altura_mundo(pos.x, pos.z) + ALTURA_OJOS

	# Gravedad / salto
	if pos.y > altura_minima:
		velocidad_y -= GRAVEDAD * delta
		velocidad_y = max(velocidad_y, -VELOCIDAD_CAIDA_MAX)
		pos.y += velocidad_y * delta
		if pos.y < altura_minima:
			pos.y = altura_minima
			velocidad_y = 0.0
	else:
		pos.y = altura_minima
		velocidad_y = 0.0
		if Input.is_key_pressed(KEY_SPACE):
			velocidad_y = FUERZA_SALTO

	camara_libre_node.global_position = pos

func _setup_colision():
	var img = Image.load_from_file("res://heightmap_16bit.png")
	if img == null:
		push_error("[COLISION] heightmap_16bit.png no encontrado")
		return
	img.convert(Image.FORMAT_RH)
	var forma = HeightMapShape3D.new()
	forma.update_map_data_from_image(img, 0.0, 146.0)
	$StaticBody3D/CollisionShape3D.shape = forma
	$StaticBody3D.scale = Vector3(1598.0 / img.get_width(), 1.0, 1393.0 / img.get_height())
	print("[COLISION] heightmap=%dx%d, scale=%s" % [img.get_width(), img.get_height(), $StaticBody3D.scale])
	print("[COLISION] HeightMapShape: %dx%d" % [forma.map_width, forma.map_depth])
