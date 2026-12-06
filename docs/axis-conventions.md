# Axis conventions — C++ engine / JSON API / Godot

The simulated space has three axes: two horizontal (the DEM plane) and one
vertical (height). **The names `x`, `y`, `z` mean different things in each
layer.** Nothing is transformed on the way engine → API → Godot: each layer
just renames the components, and the rename happens once, when the engine
prints its `CHANGED` lines.

## Summary

| Physical meaning | Engine (`SubGrid` / `Vec3`) | API JSON (`cell`) | Godot |
|---|---|---|---|
| Vertical (height, ↑) | `SubGrid.z` ∈ [0, 20)<br>`Vec3.velocity.z` | `cell.y` ∈ [0, 20) | `Y` |
| Horizontal 1 (world X) | `SubGrid.x` ∈ [0, 50) per quadrant<br>`Vec3.velocity.x` | `cell.x` ∈ [0, 1598) | `X` |
| Horizontal 2 (world Z) | `SubGrid.y` ∈ [0, 50) per quadrant<br>`Vec3.velocity.y` (!) | `cell.z` ∈ [0, 1393) | `Z` |

**The trap:** inside the engine, `velocity.y` is the *horizontal* world-Z
axis, not the vertical one. Vertical is always `velocity.z`.

## Engine (`engine/`)

From `engine/cuadrante.h`:

```cpp
//   sizeX = CELDAS_QUAD_X = 50  → world X (horizontal)
//   sizeY = CELDAS_QUAD_Z = 50  → world Z (horizontal)
//   sizeZ = NIVELES_Y     = 20  → vertical
```

`SubGrid::get(x, y, z)` takes (world X, world Z, vertical). The solver code
relies on it:

```cpp
// adveccion.h — semi-Lagrangian backtrace
float ox = x - dt * vel.x;   // world X
float oy = y - dt * vel.y;   // world Z
float oz = z - dt * vel.z;   // vertical

// buoyancy.h — vertical lift
c.velocity.z += A * c.temperature - B * c.density;
```

`Cuadrante::origen` is a `Vec2{x, z}`: in the horizontal plane the engine
uses world names `x` and `z`, never `y`.

## API (`api/`)

Cells sent to clients look like:

```json
{ "x": 523, "y": 0, "z": 341, "state": "BURNING", "temperature": 812.4 }
```

The rename happens in `engine/main.cpp` when it prints a `CHANGED` line:

| Position | C++ expression | API key | Meaning |
|---|---|---|---|
| 1 | `origen_x + sx` | `cell.x` | world X (m) |
| 2 | `sz` | `cell.y` | vertical level ∈ [0, 20) |
| 3 | `origen_z + sy` | `cell.z` | world Z (m) |

`api/motor.py` reads the three numbers in order and names them `x, y, z`.

## Godot (`godotUI/`)

Godot is Y-up, so the client uses the API fields as they are:

```gdscript
var pos = Vector3(cell.x, cell.y, cell.z)
```

## Wind

The API takes wind in **world** names, in m/s:

```json
POST /viento
{ "vx": 10.0, "vz": 5.0 }
```

`Simulacion::set_viento(vx, vz)` stores it in engine convention
(`.x` = world X, `.y` = world Z, `.z` = 0), so `engine/viento.h` can add it
component by component:

```cpp
c.velocity.x += viento.x * dt * acoplamiento;  // world X
c.velocity.y += viento.y * dt * acoplamiento;  // world Z
```

Adding horizontal wind to `velocity.z` would push smoke *up* instead of
sideways. `api/test_e2e.py` checks the wind direction using API
coordinates for this reason.

## Keeping this up to date

If the engine's internal `Vec3` convention changes, update this document
first and the code second.
