extends CharacterBody3D

const VELOCIDAD = 200.0
const VELOCIDAD_RAPIDA = 600.0
const SENSIBILIDAD_RATON = 0.003
const GRAVEDAD = 980.0
const ALTURA_JUGADOR = 30.0

var capturar_raton := false
var camara : Camera3D

func _ready():
	# Crear cámara hija
	camara = Camera3D.new()
	add_child(camara)
	camara.current = true
	camara.position = Vector3(0, ALTURA_JUGADOR, 0)
	position = Vector3(0, 300, 0)
	print("[CAM] Iniciada en posición: ", position)

func _input(event):
	if event is InputEventMouseButton:
		if event.button_index == MOUSE_BUTTON_RIGHT:
			capturar_raton = event.pressed
			Input.set_mouse_mode(
				Input.MOUSE_MODE_CAPTURED if capturar_raton
				else Input.MOUSE_MODE_VISIBLE
			)
			print("[CAM] Ratón capturado: ", capturar_raton)

	if event is InputEventMouseMotion and capturar_raton:
		rotate_y(-event.relative.x * SENSIBILIDAD_RATON)
		camara.rotate_object_local(Vector3.RIGHT, -event.relative.y * SENSIBILIDAD_RATON)

func _physics_process(delta):
	# Gravedad
	if not is_on_floor():
		velocity.y -= GRAVEDAD * delta
	else:
		velocity.y = 0.0

	# Movimiento horizontal
	if capturar_raton:
		var vel = VELOCIDAD_RAPIDA if Input.is_key_pressed(KEY_SHIFT) else VELOCIDAD
		var dir = Vector3.ZERO
		var basis = camara.global_transform.basis
		if Input.is_key_pressed(KEY_W): dir -= basis.z
		if Input.is_key_pressed(KEY_S): dir += basis.z
		if Input.is_key_pressed(KEY_A): dir -= basis.x
		if Input.is_key_pressed(KEY_D): dir += basis.x
		dir.y = 0.0
		if dir.length() > 0:
			var mov = dir.normalized() * vel
			velocity.x = mov.x
			velocity.z = mov.z
		else:
			velocity.x = 0.0
			velocity.z = 0.0
	else:
		velocity.x = 0.0
		velocity.z = 0.0

	move_and_slide()

	# Debug cada 60 frames
	if Engine.get_process_frames() % 60 == 0:
		print("[CAM] pos=", position, " en_suelo=", is_on_floor(), " vel=", velocity)
