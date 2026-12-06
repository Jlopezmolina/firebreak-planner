# firebreak-planner

**Plan forest roads and firebreaks on real terrain, then score them with a fire-spread simulation.**

A research tool for asking *"is this firebreak worth building?"* with numbers instead of intuition. You draw a firebreak (or let A\* route one across the slope and vegetation), light a fire, and the system measures how much area, protected zone and time the firebreak actually saved, and at what cost.

![Firebreak planner — terrain, vegetation classes and planning HUD](docs/media/overview.png)

The fire is the **evaluation function**, not the product: a good firebreak contains or slows the fire; a bad one doesn't.

## How it works

```
 DRAW / ROUTE ─────────────► BURN ─────────────► SCORE
 paint a firebreak or let    ignite one or more   composite metric vs. a
 A* route it (slope,         points; fire spreads  no-firebreak baseline
 biomass, protected species) over fuel + wind      (area, protection, time, cost)
```

1. **Route.** Pick two points and A\* proposes a path over a cost surface of length, slope, biomass and protected species (weights adjustable live from the HUD), or paint one by hand. A firebreak removes fuel and **flattens the terrain** along its strip.
2. **Burn.** Ignite fires; the engine propagates them cell by cell (1 m × 1 m) over the fuel map, with optional global wind.
3. **Score.** When the fire dies out, the run is compared against the same fire without the firebreak.

| Firebreak holds | Wind pushes the fire across |
|---|---|
| ![Fire contained by a firebreak network](docs/media/firebreak-holds.png) | ![With wind, the fire jumps the firebreak](docs/media/wind-jumps-firebreak.png) |

![Evaluation cycle: burn, then score the firebreak](docs/media/evaluation.gif)

### Scoring

Each factor is normalised to `[0, 1]` (1 = ideal) and combined with configurable weights; **higher is better**. Changing the weights is how you run a sensitivity analysis.

| Factor | Meaning | Default weight |
|---|---|---|
| Effectiveness | area saved vs. the no-firebreak baseline | 0.35 |
| Protection | share of high-value cells that did not burn | 0.25 |
| Time | 1 if the fire never reaches protected cells, otherwise how late it gets there | 0.15 |
| Cost-efficiency | area saved per unit of path cost (slope, length, biomass, species) | 0.25 |

A\* step cost: `w_length·step + w_slope·slope + w_biomass·fuel + w_species·[protected species]`, defaults `1 / 5 / 2 / 5`.

![A* route between two points](docs/media/auto-route.png)

## Architecture

```
┌──────────────────────────────────────────────┐
│  Godot 4.6  (godotUI/)                       │  3D view + interaction.
│  Knows nothing about physics.                │  Real-world metres.
└───────────────┬──────────────────────────────┘
                │  HTTP / JSON
┌───────────────▼──────────────────────────────┐
│  FastAPI  (api/)                             │  A* routing, evaluation, scoring.
│  Knows nothing about the solver.             │  Keeps the engine process alive.
└───────────────┬──────────────────────────────┘
                │  line protocol over stdin/stdout
┌───────────────▼──────────────────────────────┐
│  C++17 engine  (engine/, header-only)        │  50×50×20 quadrants, activated on
│  Knows nothing about networking.             │  demand, parallelised with OpenMP.
└──────────────────────────────────────────────┘
```

- **Terrain:** ~1598 × 1393 m at 1 m resolution, stored as 3D (needed to flatten firebreaks).
- **Quadrants** are only simulated while something is happening in them, so a 2.2 M-cell map runs interactively.
- **Surface mode** (default): fire spreads horizontally over the ground layer with ambient cooling. **Volumetric mode** (advection, pressure projection, buoyancy, smoke) is available behind a flag for technical demos.
- `data/world.dat` is the single source of truth, generated offline from the DEM and the vegetation classification.

See [`docs/axis-conventions.md`](docs/axis-conventions.md) for how `x/y/z` map between engine, API and Godot.

## Quick start

Requirements: `g++` with OpenMP, Python 3.11+, and [Godot 4.6+](https://godotengine.org/) for the 3D client.

```bash
# 1. Build the engine
make -C engine motor

# 2. Start the API
python3 -m venv .venv && . .venv/bin/activate
pip install -r api/requirements.txt
cd api && uvicorn main:app --reload        # http://localhost:8000
```

3. Open `godotUI/` in Godot and run the main scene. (The HUD labels are in Spanish.)

Or drive the API directly:

```bash
curl -X POST localhost:8000/ignite -H 'Content-Type: application/json' -d '{"x":523,"z":341}'
curl -X POST localhost:8000/tick
```

### Regenerating the world

`data/world.dat` is committed, but it can be rebuilt deterministically from the sources in `data/`:

```bash
pip install -r tools/requirements.txt
python3 tools/build_world.py      # → data/world.dat, data/especies_map.png
```

The pipeline aligns the hyperspectral vegetation layers onto the DEM (silhouette fit + SIFT homography) and maps each class to a fuel coefficient.

## API

| Method | Path | Description |
|---|---|---|
| `GET` | `/status` | Active physics mode and state |
| `POST` | `/reset` | Reset dynamic state (accepts `physics_mode`) |
| `POST` | `/ignite` | Ignite a cell `{x, z}` (metres) |
| `POST` | `/tick` | Advance one tick; returns only changed cells |
| `GET` | `/snapshot` | Full state of visible cells |
| `POST` / `DELETE` | `/firebreak` | Paint / remove firebreak cells `{cells, intensidad}` |
| `POST` | `/trazar` | A\* route between two points with custom weights |
| `GET` | `/trazar/defaults` | Default A\* weights |
| `POST` | `/evaluar` | Simulate a scenario and return raw factors |
| `POST` | `/puntuar` | Composite score of a path (runs baseline + with path) |
| `POST` | `/resultado` | Score the live fire at the end of the burn phase |
| `POST` | `/viento` | Global wind `{vx, vz}` in m/s |
| `GET` | `/fuel_map` | Static fuel coefficient per cell |
| `GET` | `/quadrants`, `/stats` | Active quadrants and per-phase timings (debug/perf) |

## Tests

```bash
cd api   && python -m pytest -q        # API, A*, scoring, end-to-end
cd tools && python -m pytest -q        # world build + hyperspectral alignment
for t in engine/test_*.sh; do bash "$t"; done   # engine physics and protocol
```

All suites run in CI on every push.

## Repository layout

```
engine/   C++ solver (header-only) + test programs
api/      FastAPI bridge, A* pathfinding, evaluation
godotUI/  Godot 4 client
tools/    offline data pipeline and benchmarks
data/     DEM heightmap, hyperspectral layers, generated world
docs/     technical notes and media
```

## License

[MIT](LICENSE)
