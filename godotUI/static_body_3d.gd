extends StaticBody3D

const ELEV_MIN = 1592.17   # el valor que te imprimió el script
const ELEV_MAX = 1748.32
const MAP_WIDTH = 1598
const MAP_DEPTH = 1393

func _ready():
	var img = Image.load_from_file("res://heightmap_16bit.png")
	img.convert(Image.FORMAT_RF)  # convertir a float

	var shape = HeightMapShape3D.new()
	shape.map_width  = MAP_WIDTH
	shape.map_depth  = MAP_DEPTH

	var heights = PackedFloat32Array()
	heights.resize(MAP_WIDTH * MAP_DEPTH)

	for y in MAP_DEPTH:
		for x in MAP_WIDTH:
			var normalized = img.get_pixel(x, y).r  # canal rojo, valor 0.0-1.0
			heights[y * MAP_WIDTH + x] = normalized * (ELEV_MAX - ELEV_MIN) + ELEV_MIN

	shape.map_data = heights
	$CollisionShape3D.shape = shape
	print("Terreno cargado ✓")
