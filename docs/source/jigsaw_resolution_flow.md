# Resolution & Mesh Density Flow: YAML Config to JIGSAW `spac`

This document traces how spatial resolution and mesh density parameters propagate through **PyEarthMesh**—from the user-facing YAML configuration file, through workflow compilation and feature preprocessing, to the final JIGSAW sizing function (`spac` / `tmp/spac.msh` / `out/spac.vtk`).

---

## 1. End-to-End Overview

```mermaid
flowchart TD
    A["workflow_config.yaml<br/>(resolutions.*, jigsaw.*, preprocessing.*)"]
    --> B["config_manager.py<br/>load_workflow_config() → _workflow_spec_from_config()"]
    --> C["MPASWorkflow.translate_frontend_to_backend()<br/>*_km → dResolution_* & dSpac_value (in km)"]
    --> D["MPASCase.__init__() & setup()<br/>stores aConfig_jigsaw"]
    --> E["MeshCase.preprocess()<br/>vector conditioning + global rasterization"]
    --> F["create_mpas_mesh()<br/>merges JigsawConfig defaults with aConfig_jigsaw"]
    --> G["run_jigsaw()<br/>compute_mask() → spac.value (np.minimum) → spac.slope"]
    --> H["np.flipud() → savemsh(tmp/spac.msh)<br/>→ jigsawpy.cmd.marche() Eikonal smoothing"]
    --> I["jigsawpy.cmd.tetris() / jigsaw()<br/>Triangulation + out/spac.vtk"]
```

### Units at Each Stage

| Stage | Primary Quantity | Unit | Notes |
| --- | --- | --- | --- |
| YAML `resolutions:` | Target cell edge length (`*_km`) | **km** | Single authoritative source of feature resolutions |
| YAML `preprocessing:` | `min_edge_length_*`, `vector_buffer_meter` | **m** | Vector geometry conditioning before meshing |
| Compiled `aConfig_jigsaw` | `dResolution_*`, `dSpac_value`, `FULL_SPHERE_RADIUS` | **km** | `FULL_SPHERE_RADIUS = 6371.0` km |
| Rasterization (`preprocess/`) | `res_deg = (30.0 / 3600.0) * resolution_km` | **degrees** | WGS84 global GeoTIFF (`30"` ≈ 1 km) |
| JIGSAW `spac.xgrid`, `spac.ygrid` | Lon/Lat grid coordinates | **radians** | `[-π, +π]` × `[-π/2, +π/2]` |
| JIGSAW `spac.value` | Mesh sizing function $h(x)$ | **km** | Used with `hfun_scal = "absolute"` on sphere of radius `6371.0` km |
| JIGSAW `spac.slope` | Gradient limit $\|\nabla h(x)\|$ | **dimensionless** (`km/km`) | Default `dhdx_lim = 0.25` |

---

## 2. Stage 1 — User YAML Configuration

In `workflow_config.yaml`, resolution and density controls live across three sections:

```yaml
resolutions:
  ocean_km: 100.0
  land_km: 50.0
  river_network_km: 5.0
  coastline_km: 10.0
  lake_boundary_km: 5.0
  watershed_boundary_km: 5.0
  dam_km: 3.0
  city_km: 3.0

preprocessing:
  min_edge_length_river_network: 5000.0      # meters
  min_edge_length_coastline: 10000.0         # meters
  min_edge_length_lake_boundary: 5000.0      # meters
  min_edge_length_watershed_boundary: 5000.0 # meters
  island_area_multiplier: 10.0
  rasterize: true

jigsaw:
  ncolumn_space: 3600
  nrow_space: 1800
  dhdx_lim: 0.25
  hfun_scal: absolute
  hfun_hmin: 0.0
  hfun_hmax: .inf
  bisection: -1
  iFlag_spac: true
  iFlag_spac_ocean: true
  iFlag_RRS18to6_ocean: false
  iFlag_spac_land: true
  iFlag_spac_coastline: true
  iFlag_spac_river_network: true
  iFlag_spac_watershed_boundary: true
  iFlag_spac_lake_boundary: true
  iFlag_spac_dam: false
  iFlag_spac_city: false
```

---

## 3. Stage 2 — Workflow Compilation

Files:
- `pyearthmesh/config/config_manager.py` (`_workflow_spec_from_config`, `compile_workflow`)
- `pyearthmesh/config/workflows/mpas_workflow.py` (`MPASWorkflow.translate_frontend_to_backend`)

1. `_workflow_spec_from_config()` reads the YAML `resolutions` block into `WorkflowSpec.resolution` and the `jigsaw` block into `WorkflowSpec.features["jigsaw"]`.
2. `MPASWorkflow.translate_frontend_to_backend()` maps every `*_km` key into native `dResolution_*` keys (keeping units in **km**):

| YAML `resolutions` key | Compiled native key | Default (km) | Also sets |
| --- | --- | --- | --- |
| `ocean_km` | `dResolution_ocean` | `100.0` | `dSpac_value = ocean_res` |
| `land_km` | `dResolution_land` | `45.0` | — |
| `river_network_km` | `dResolution_river_network` | `4.0` | — |
| `coastline_km` | `dResolution_coastline` | `4.0` | — |
| `lake_boundary_km` | `dResolution_lake_boundary` | `4.0` | — |
| `watershed_boundary_km` | `dResolution_watershed_boundary` | `4.0` | — |
| `dam_km` | `dResolution_dam` | `4.0` | — |
| `city_km` | `dResolution_city` | `4.0` | — |

3. **Precedence rule**: Any `dResolution_*` or `dSpac_value` keys placed inside the YAML `jigsaw:` section are stripped via `excluded_keys` in `MPASWorkflow.translate_frontend_to_backend()`, ensuring the top-level `resolutions:` section is the single authoritative source.
4. All other `jigsaw:` parameters (`ncolumn_space`, `nrow_space`, `dhdx_lim`, `hfun_*`, `iFlag_spac_*`, etc.) are copied directly into the compiled config dict.

---

## 4. Stage 3 — Preprocessing & Feature Rasterization

Files:
- `pyearthmesh/meshes/unstructured/mpas/mpascase.py` (`MPASCase.setup`)
- `pyearthmesh/classes/meshcase.py` (`MeshCase.preprocess`, `preprocess_river_network`, `preprocess_coastline`, `preprocess_polygon_feature`)
- `pyearthmesh/utility/preprocess/river_network.py`
- `pyearthmesh/utility/preprocess/polygon_feature.py`
- `pyearthmesh/utility/coastline/preprocess_coastline.py`

When `case.setup()` runs, `MeshCase.preprocess()` first resolves **one unified target `spac` grid** via `MeshCase.resolve_spac_grid()`:

1. If `ncolumn_space` and `nrow_space` are explicitly set in `jigsaw:` (positive integers), those exact dimensions are used (`spac_res_deg = 360.0 / ncolumn_space`).
2. Otherwise (the default `None`), `resolve_spac_grid()` takes the **finest active spacing resolution** `min_res_km` across all enabled `iFlag_spac_*` features, computes `res_deg = (30.0 / 3600.0) * min_res_km`, derives `(ncolumn_space, nrow_space)`, and stores them once on `aConfig_jigsaw`.
3. If no spacing features are enabled, it falls back to `360 × 180` (`1.0°`).

`MeshCase.preprocess()` then passes `resolution_deg=spac_res_deg` to **all** feature rasterizers in dependency order so every generated GeoTIFF mask shares the exact same `(nrow_space, ncolumn_space)` global grid:

### 4.1 River Network (`preprocess_river_network.py`)
- Uses `resolution_deg` from the unified `spac` grid when called by `MeshCase.preprocess()` (or `30.0 / 3600.0 * resolution_km` when called standalone).
- Calls `convert_vector_to_global_raster(vec, tif, res_deg, res_deg)` and writes `aConfig_jigsaw["sFilename_river_network_raster"]`.
- If `min_edge_length_river_network` (meters) is set, conditions vector segment lengths before rasterization.

### 4.2 Coastline & Land-Ocean Mask (`preprocess_coastline.py`)
- Reads `ocean_km`, `land_km`, `coastline_km` from `preprocessing` (falling back to `aConfig_jigsaw["dResolution_ocean"]`, `dResolution_land`, `dResolution_coastline`).
- Uses resolutions in three places:
  1. **Island removal threshold**: `dThreshold_area_island = ocean_km² * island_area_multiplier * 1e6` ($\text{m}^2$).
  2. **Coastline vector buffer width** (if `buffer_vector=True`): defaults to `coast_km * 1000.0` m.
  3. **Global rasterization**: uses the unified `resolution_deg` from `resolve_spac_grid()` (or `30.0 / 3600.0 * coast_km` when called standalone).
- Writes `aConfig_jigsaw["sFilename_coastline_raster"]` (pixel codes: `missingValue` = ocean, `1` = coastline, `2` = land) and sets `iFlag_spac_coastline = True`, without overwriting an already-resolved `(ncolumn_space, nrow_space)`.

### 4.3 Watershed & Lake Boundaries (`polygon_feature.py`)
- Uses `resolution_deg` from the unified `spac` grid (or `30.0 / 3600.0 * resolution_km` standalone).
- Calls `convert_vector_to_global_raster(vec, tif, res_deg, res_deg)` and writes `aConfig_jigsaw["sFilename_<feature>_raster"]`.

---

## 5. Stage 4 — Handoff to `run_jigsaw()`

Files:
- `pyearthmesh/meshes/unstructured/mpas/create_mpas_mesh.py`
- `pyearthmesh/classes/meshconfig.py` (`JigsawConfig.get_default_config`)

In `create_mpas_mesh()`:
```python
default_config = JigsawConfig().get_default_config()
default_config.update(aConfig_jigsaw_in)
aConfig_jigsaw_in = default_config
```
Any key not explicitly set in YAML or preprocessing falls back to `JigsawConfig` defaults (`ncolumn_space=360`, `nrow_space=180`, `dSpac_value=100.0`, `dResolution_ocean=100.0`, `dResolution_land=45.0`, feature resolutions `4.0`, `dhdx_lim=0.25`).

---

## 6. Stage 5 — Building JIGSAW `spac` Inside `run_jigsaw.py`

File: `pyearthmesh/meshes/unstructured/jigsaw/run_jigsaw.py`

### 6.1 Base Grid Resolution & `compute_mask()`

When `iFlag_spac=True`, `run_jigsaw()` uses `(ncolumn_space, nrow_space)` from `aConfig_in` (or infers it from the primary loaded raster's shape if `None`, falling back to `360 × 180`). No silent `down=4` coarsening is applied—the configured/resolved `spac` grid is honored directly.

`compute_mask()` handles three cases cleanly:
1. **Exact shape match** (`aData.shape == (nrow_space, ncolumn_space)`): direct boolean comparison `aData == value` (fast path—always taken when all rasters were produced by `MeshCase.preprocess()` on the unified `spac` grid).
2. **Coarser external raster** (`aData.shape[0] < nrow_space` or `aData.shape[1] < ncolumn_space`): maps target cell centers `(lon, lat)` back into source pixel indices so solid masks (ocean, land, lakes) never develop stippled holes.
3. **Finer external raster**: forward OR-projection using source pixel centers `(+ 0.5 * pixelWidth/Height)` so thin 1-pixel features (rivers, coastlines) are preserved without half-pixel drift.

### 6.2 Initializing the `spac` Object

```python
spac = jigsawpy.jigsaw_msh_t()
spac.mshID = "ellipsoid-grid"
spac.radii = np.full(3, FULL_SPHERE_RADIUS, dtype=spac.REALS_t)  # 6371.0 km
spac.xgrid = np.linspace(-np.pi, +np.pi, ncolumn_space)           # West -> East (rad)
spac.ygrid = np.linspace(-0.5 * np.pi, +0.5 * np.pi, nrow_space)  # South -> North (rad)
spac.value = np.full((nrow_space, ncolumn_space), dSpac_value, dtype=spac.REALS_t)
```

> If `iFlag_spac=False`, `spac.value` remains a uniform field equal to `dSpac_value` and no Eikonal smoothing is performed.

### 6.3 Compositing Feature Densities (`np.minimum`)

Each enabled feature layer updates `spac.value` using **element-wise minimum**, so the **finest (smallest km) resolution always wins** where features overlap:

| Order | Flag | Mask Source & Pixel Value | Spacing Value Applied (km) |
| --- | --- | --- | --- |
| 0 (Base) | always | full grid | `dSpac_value` (from `ocean_km`) |
| 1 | `iFlag_spac_ocean` (requires `iFlag_spac_coastline`) | `coastline_raster == missingValue` | `mdt.RRS_CellWidthVsLat(lat, 18, 6)` if `iFlag_RRS18to6_ocean`, else `mdt.EC_CellWidthVsLat(lat, cellWidthEq=dResolution_ocean)` |
| 2 | `iFlag_spac_coastline` | `coastline_raster == 1` | `dResolution_coastline` |
| 3 | `iFlag_spac_land` | `coastline_raster == 2` | `dResolution_land` |
| 4 | `iFlag_spac_dam` | `dam_raster == 1` | `dResolution_dam` |
| 5 | `iFlag_spac_city` | `city_raster == 1` | `dResolution_city` |
| 6 | `iFlag_spac_river_network` | `river_network_raster == 1` | `dResolution_river_network` |
| 7 | `iFlag_spac_watershed_boundary` | `watershed_boundary_raster == 1` | `dResolution_watershed_boundary` |
| 8 | `iFlag_spac_lake_boundary` | `lake_boundary_raster == 1` | `dResolution_lake_boundary` |

### 6.4 Slope Limit, Orientation Flip, and Eikonal Smoothing

1. **Slope array**:
   ```python
   spac.slope = np.full(spac.value.shape, dhdx_lim, dtype=spac.REALS_t)
   ```
2. **Row orientation flip** (GDAL North-to-South → JIGSAW South-to-North):
   ```python
   spac.value = np.flipud(spac.value)
   spac.slope = np.flipud(spac.slope)
   ```
3. **Write raw spacing file**: `jigsawpy.savemsh("tmp/spac.msh", spac, "precision = 9")`.
4. **Eikonal gradient limiting** (when `iFlag_spac=True`):
   ```python
   jigsawpy.cmd.marche(opts, spac)
   ```
   `marche` solves the spherical Eikonal equation in-place on `spac.value` so that $|\nabla h(x)| \le \text{dhdx\_lim}$ everywhere. This propagates fine feature resolutions smoothly outward into coarser land/ocean regions.

### 6.5 Consuming `spac` During Triangulation

- JIGSAW options set from config:
  - `opts.hfun_file = "<workspace>/tmp/spac.msh"`
  - `opts.hfun_scal = "absolute"` (interprets `spac.value` directly in km on the `6371.0` km sphere)
  - `opts.hfun_hmin`, `opts.hfun_hmax` (optional global lower/upper clamps)
- When `opts.bisection < 0` (default heuristic), `spac.value` also determines the multi-level `tetris` subdivision depth:
  ```python
  rbar = np.mean(geom.radii)
  hbar = np.mean(spac.value)
  nlev = round(math.log2(rbar / math.sin(0.4 * math.pi) / hbar)) - 1
  jigsawpy.cmd.tetris(opts, nlev, mesh)
  ```
- Finally, the smoothed spacing field is exported to `<workspace>/out/spac.vtk` for inspection in ParaView.

---

## 7. Key Design Notes

1. **Single authoritative `spac` grid**:
   Set `jigsaw.ncolumn_space` and `jigsaw.nrow_space` explicitly in YAML when you want a specific global spacing grid size (e.g., `7200 × 3600` for ~5 km, or `14400 × 7200` for ~2.5 km to bound RAM/runtime), or leave them unset (`None`) to auto-derive from the finest active `iFlag_spac_*` feature resolution.
2. **Memory sizing reminder**:
   Each `float64` spacing array (`spac.value`, `spac.slope`) uses `8 × nrow_space × ncolumn_space` bytes (e.g., `14400 × 7200` ≈ 830 MB per array; `43200 × 21600` ≈ 7.5 GB per array).
3. **`iFlag_spac_land` dependency**:
   `iFlag_spac_land` reads `aLand_ocean_mask` (pixel value `2`), which is populated only when `iFlag_spac_coastline` is enabled.
