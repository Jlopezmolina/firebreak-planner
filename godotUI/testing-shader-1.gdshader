shader_type spatial;

uniform sampler2D heightmap : hint_default_black;
uniform sampler2D path_splat : hint_default_black;
// Terraformado: R = altura normalizada (0-1, mismo espacio que heightmap)
// a la que se nivela cada celda de cortafuegos. Solo se aplica donde
// path_splat.r marca cortafuegos; el resto del terreno la ignora.
// hint_default_black → sin asignar no terraforma nada (comportamiento previo).
uniform sampler2D terraform_height : hint_default_black;
// Mapa de combustibilidad: cada texel = fuel_coefficient cuantizado
// a uint8. Si no se asigna textura, hint_default_white hace que sample
// devuelva 1.0 → el shader se comporta como antes (todo "vegetación").
uniform sampler2D fuel_map : hint_default_white;

// Mapa hiperespectral RGBA por especie. Cada texel "clasificado"
// trae el color de su categoría (azul vegetación alta, naranja quejigo,
// cian pinus, violeta encina, rojo matorral, magenta camino, verde
// suelo desnudo) y alpha=1. Texels no clasificados tienen alpha=0 → el
// shader cae al tinte verde por fuel anterior. hint_default_black =
// (0,0,0,0) sin textura asignada → factor 0, base intacto.
uniform sampler2D especies_map : hint_default_black;

uniform float elev_min = 1592.17;
uniform float elev_max = 1748.32;
uniform float height_scale = 1.0;

// Tamaño del PlaneMesh en metros — debe coincidir con la malla
uniform float terrain_size_x = 1598.0;
uniform float terrain_size_z = 1393.0;

uniform vec4 color_grass    : source_color = vec4(0.30, 0.40, 0.16, 1.0);
uniform vec4 color_dirt     : source_color = vec4(0.42, 0.34, 0.20, 1.0);
uniform vec4 color_rock     : source_color = vec4(0.50, 0.48, 0.44, 1.0);
uniform vec4 color_path     : source_color = vec4(0.55, 0.42, 0.28, 1.0);
uniform vec4 color_burned   : source_color = vec4(0.05, 0.04, 0.04, 1.0);
// Tinte aplicado en zonas con fuel_coefficient alto. Verde más vivo que
// color_grass para que el "mapa de combustibilidad" se lea sobre el base
// natural. Si fuel = 0 (camino, roca), no se aplica tinte.
uniform vec4 color_fuel_alto: source_color = vec4(0.20, 0.55, 0.18, 1.0);
// Cuánto pesa el tinte respecto al base por altura/pendiente. 0 = no
// se ve nada del mapa; 1 = el mapa lo sobreescribe todo. 0.55 = se ve
// claramente sin perder la lectura del relieve.
uniform float fuel_tint_strength = 0.55;
// Peso del tinte hiperespectral donde el píxel está clasificado.
// 0.65 deja ver el relieve (pendiente, noise) por debajo del color de
// especie. Subir a 0.9 si se quiere mapa puro tipo "ortofoto clasificada".
uniform float especies_tint_strength = 0.65;

uniform float noise_scale = 120.0;
uniform float color_variation = 0.25;
uniform float slope_factor = 6.0;

varying vec2 v_uv;
varying float v_slope;

// Noise procedural (sin textura externa)
float hash21(vec2 p) {
	p = fract(p * vec2(123.34, 456.21));
	p += dot(p, p + 45.32);
	return fract(p.x * p.y);
}
float vnoise(vec2 p) {
	vec2 i = floor(p);
	vec2 f = fract(p);
	float a = hash21(i);
	float b = hash21(i + vec2(1.0, 0.0));
	float c = hash21(i + vec2(0.0, 1.0));
	float d = hash21(i + vec2(1.0, 1.0));
	vec2 u = f * f * (3.0 - 2.0 * f);
	return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}
float fbm(vec2 p) {
	float v = 0.0;
	float a = 0.5;
	for (int i = 0; i < 4; i++) {
		v += a * vnoise(p);
		p *= 2.13;
		a *= 0.5;
	}
	return v;
}

// Altura normalizada efectiva en (uv): en celdas de cortafuegos se usa la
// altura aplanada (terraform_height); en el resto, el heightmap original. El
// step sobre path_splat.r conmuta entre ambas sin rama.
float altura_efectiva(vec2 uv) {
	float h  = texture(heightmap, uv).r;
	float cf = texture(path_splat, uv).r;
	float th = texture(terraform_height, uv).r;
	return mix(h, th, step(0.004, cf));
}

void vertex() {
	float h = altura_efectiva(UV);
	VERTEX.y += h * (elev_max - elev_min) * height_scale;

	// Normal real a partir de las alturas vecinas. Usa la altura efectiva
	// (terraformada) para que la franja del cortafuegos se ilumine plana y
	// las paredes del corte queden marcadas.
	vec2 ts = 1.0 / vec2(textureSize(heightmap, 0));
	float h_l = altura_efectiva(UV - vec2(ts.x, 0.0)) * (elev_max - elev_min) * height_scale;
	float h_r = altura_efectiva(UV + vec2(ts.x, 0.0)) * (elev_max - elev_min) * height_scale;
	float h_d = altura_efectiva(UV - vec2(0.0, ts.y)) * (elev_max - elev_min) * height_scale;
	float h_u = altura_efectiva(UV + vec2(0.0, ts.y)) * (elev_max - elev_min) * height_scale;

	vec3 tx = vec3(2.0 * ts.x * terrain_size_x, h_r - h_l, 0.0);
	vec3 tz = vec3(0.0, h_u - h_d, 2.0 * ts.y * terrain_size_z);
	NORMAL = normalize(cross(tz, tx));

	v_uv = UV;
	float dx_world = 2.0 * ts.x * terrain_size_x;
	v_slope = clamp(length(vec2(h_r - h_l, h_u - h_d)) / max(dx_world, 0.001) * slope_factor, 0.0, 1.0);
}

void fragment() {
	float h = texture(heightmap, v_uv).r;

	// Noise multiescala — rompe la apariencia de banda plana
	float n1 = fbm(v_uv * noise_scale);
	float n2 = fbm(v_uv * noise_scale * 0.32 + 17.7);

	// Color base por altura, con noise rompiendo el límite
	float band = clamp(h + (n1 - 0.5) * 0.18, 0.0, 1.0);
	vec3 ground = mix(color_grass.rgb, color_dirt.rgb, smoothstep(0.35, 0.75, band));

	// Pendientes pronunciadas tienden a roca
	vec3 base = mix(ground, color_rock.rgb, v_slope);

	// Variación de luminosidad por píxel
	base *= 1.0 - color_variation * (0.5 - n2);

	// Tinte por combustibilidad. El fuel_map (R8) trae 1 byte por
	// celda. Si está hint_default_white (sin textura asignada), sample
	// devuelve 1.0 y el tinte se aplica al máximo — útil cuando aún no
	// se ha descargado. Cuando llega la textura real, las zonas con
	// fuel bajo (caminos, roca, magenta=cortafuegos natural) se quedan
	// más cercanas al base natural y las zonas con fuel alto se tintan
	// de verde vegetación.
	float fuel = texture(fuel_map, v_uv).r;
	vec3 tint = mix(base, color_fuel_alto.rgb, fuel_tint_strength * fuel);
	base = mix(base, tint, fuel);

	// Tinte hiperespectral por especie. Donde el clasificador
	// tiene datos (alpha=1), sobreescribe el tinte verde del fuel con
	// el color real de la categoría: azul vegetación alta, naranja
	// quejigo, cian Pinus, violeta encina, rojo matorral, magenta
	// camino, verde suelo desnudo. El peso `especies_tint_strength`
	// preserva una traza del relieve por debajo.
	vec4 especies = texture(especies_map, v_uv);
	// Modulamos por noise para que las parcelas no parezcan stickers
	// recortados — el borde gana variación natural.
	vec3 esp_col = especies.rgb * (0.88 + n2 * 0.24);
	vec3 esp_mixed = mix(base, esp_col, especies_tint_strength);
	base = mix(base, esp_mixed, especies.a);

	// Splat de terreno — canal R: cortafuegos (marrón), canal G: ceniza (negro).
	// Ambos se pintan desde simulacion.gd con set_pixel y se sobreponen al
	// colormap natural. La ceniza se pinta al detectar BURNING/SMOKE en una
	// celda y persiste como huella permanente del incendio.
	vec2 splat = texture(path_splat, v_uv).rg;
	float path = smoothstep(0.15, 0.85, splat.r);
	float ash  = smoothstep(0.15, 0.85, splat.g);

	vec3 path_col = color_path.rgb * (0.85 + n2 * 0.3);
	vec3 ash_col  = color_burned.rgb * (0.85 + n2 * 0.3);

	base = mix(base, path_col, path);
	base = mix(base, ash_col,  ash);

	ALBEDO = base;

	// Roughness varía con noise, pendiente, camino y ceniza
	float r = mix(0.95, 0.78, n1);
	r = mix(r, 0.88, v_slope);
	r = mix(r, 0.96, path);
	r = mix(r, 0.98, ash);
	ROUGHNESS = r;
	METALLIC = 0.0;
}