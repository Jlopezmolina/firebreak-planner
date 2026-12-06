extends Control
class_name RosaViento
## Rosa de vientos arrastrable.
##
## Widget circular: el usuario arrastra un punto desde el centro. La dirección
## del punto = dirección del viento; la distancia al centro = intensidad
## (0 en el centro, v_max en el borde). Emite `viento_cambiado(vx, vz)` con las
## componentes en coordenadas del mundo (x = Oeste↔Este, z = Norte↔Sur), las
## mismas que esperaba el HUD anterior con los dos sliders.
##
## Construido 100% por código (lo instancia simulacion.gd). No requiere escena.

signal viento_cambiado(vx: float, vz: float)

@export var v_max := 30.0

var _vx := 0.0
var _vz := 0.0
var _radio := 60.0
var _arrastrando := false

const COL_ANILLO := Color(0.85, 0.88, 0.95, 0.55)
const COL_ANILLO_INT := Color(0.7, 0.73, 0.8, 0.35)
const COL_EJE := Color(0.7, 0.73, 0.8, 0.30)
const COL_TEXTO := Color(0.9, 0.93, 1.0, 0.85)
const COL_LINEA := Color(1.0, 0.85, 0.3)
const COL_KNOB := Color(1.0, 0.55, 0.15)


func _ready() -> void:
	custom_minimum_size = Vector2(150, 150)
	tooltip_text = "Viento: arrastra el punto. Centro = en calma, borde = máximo."


func _draw() -> void:
	var c := size / 2.0
	_radio = minf(size.x, size.y) / 2.0 - 14.0

	# Anillos guía + ejes
	draw_arc(c, _radio, 0.0, TAU, 64, COL_ANILLO, 2.0, true)
	draw_arc(c, _radio * 0.5, 0.0, TAU, 48, COL_ANILLO_INT, 1.0, true)
	draw_line(c + Vector2(0, -_radio), c + Vector2(0, _radio), COL_EJE, 1.0)
	draw_line(c + Vector2(-_radio, 0), c + Vector2(_radio, 0), COL_EJE, 1.0)

	# Cardinales
	var f := get_theme_default_font()
	var fs := 13
	draw_string(f, c + Vector2(-4, -_radio + 2), "N", HORIZONTAL_ALIGNMENT_LEFT, -1, fs, COL_TEXTO)
	draw_string(f, c + Vector2(-4, _radio + 11), "S", HORIZONTAL_ALIGNMENT_LEFT, -1, fs, COL_TEXTO)
	draw_string(f, c + Vector2(_radio + 2, 5), "E", HORIZONTAL_ALIGNMENT_LEFT, -1, fs, COL_TEXTO)
	draw_string(f, c + Vector2(-_radio - 12, 5), "O", HORIZONTAL_ALIGNMENT_LEFT, -1, fs, COL_TEXTO)

	# Punto de viento + línea desde el centro
	var knob := c + Vector2(_vx / v_max, _vz / v_max) * _radio
	if (_vx != 0.0 or _vz != 0.0):
		draw_line(c, knob, COL_LINEA, 2.0, true)
	draw_circle(c, 3.0, COL_ANILLO)
	draw_circle(knob, 8.0, COL_KNOB)


func _gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT:
		if event.pressed:
			_arrastrando = true
			_actualizar_desde_raton(event.position)
		else:
			_arrastrando = false
	elif event is InputEventMouseMotion and _arrastrando:
		_actualizar_desde_raton(event.position)


func _actualizar_desde_raton(pos: Vector2) -> void:
	var d := pos - size / 2.0
	if d.length() > _radio:
		d = d.normalized() * _radio
	_vx = snappedf(d.x / _radio * v_max, 1.0)
	_vz = snappedf(d.y / _radio * v_max, 1.0)
	queue_redraw()
	viento_cambiado.emit(_vx, _vz)


## Fija el viento sin emitir señal (para sincronizar tras un reset).
func set_viento(vx: float, vz: float) -> void:
	_vx = vx
	_vz = vz
	queue_redraw()
