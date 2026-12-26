# Unified Coastline & Land-Ocean Mask Interface Matrix

This document defines how the connected coastline parameters interact across all mesh types supported by `pyearthmesh` (`MESH_TYPE_MAP` in [generate_mesh.py](file:///Users/changliao/workspace/python/pyearthmesh/pyearthmesh/meshes/generate_mesh.py)), based on the current codebase and the planned unified interface shared with `pyflowline`.

---

## 1. Core Concept

- **`sFilename_coastline_boundary` is the single unified interface** for coastline / land-polygon vector input and mask output.
- Data sources such as **Natural Earth**, **HydroSHEDS**, or any user-supplied polygon file are simply **data source instances** that populate `sFilename_coastline_boundary`—not separate interface parameters or aliases.
- If `iFlag_preprocess_coastline = 1` and `sFilename_coastline_boundary` is `None`, `pyearthmesh` defaults to downloading **Natural Earth** at `naturalearth_resolution` (`"110m"`, `"50m"`, `"10m"`).

### Canonical Parameters

| Parameter (Canonical) | Legacy Names to Remove/Consolidate | Role |
|---|---|---|
| `iFlag_global` | — | Global (`1`) vs. regional (`0`) domain. |
| `iFlag_land_ocean_mask` | — | Master switch for land-ocean / coastline masking (`0` = disabled, `1` = enabled). |
| `iFlag_preprocess_coastline` | — | Whether `pyearthmesh` should run [preprocess_coastline_and_land_ocean_mask()](file:///Users/changliao/workspace/python/pyearthmesh/pyearthmesh/utility/coastline/preprocess_coastline.py) to clean/reconcile the coastline vector (and optional raster). |
| `sFilename_coastline_boundary` | `sFilename_land_ocean_mask`, `sFilename_coastline_boundary_geojson` | Single unified path to any coastline/land polygon source (Natural Earth, HydroSHEDS, custom file). Used directly when `iFlag_preprocess_coastline = 0`, or as input to preprocessing when `iFlag_preprocess_coastline = 1`. **Never falls back to `sFilename_mesh_boundary`.** (`naturalearth_land` is kept as the Natural Earth path key; `sFilename_land_vector`, `land_vector_in`, and `land_vector` are removed.) |
| `naturalearth_resolution` | — | Default Natural Earth resolution (`"110m"`, `"50m"`, `"10m"`, default `"110m"`) used **only** when `iFlag_preprocess_coastline = 1` and `sFilename_coastline_boundary` is `None`. |
| `sFilename_coastline_raster` | — | Optional GeoTIFF mask produced when `rasterize = True`; used only by JIGSAW spacing (`iFlag_spac_coastline`). |

---

## 2. Option Combinations (Decision Table)

For **unstructured meshes** (`mpas`, `tin`) where coastline masking applies:

| `iFlag_land_ocean_mask` | `iFlag_preprocess_coastline` | `sFilename_coastline_boundary` | `naturalearth_resolution` | Behavior | `check_mesh_parameters()` Result |
|---:|---:|---|---|---|---|
| `0` | `0` or `1` | any / `None` | ignored | Coastline masking and preprocessing are skipped completely. | Valid. |
| `1` | `0` | exists on disk | ignored | Uses `sFilename_coastline_boundary` (any source: Natural Earth, HydroSHEDS, custom) directly as the mask. | Valid. |
| `1` | `0` | missing / `None` | `"110m"` / `"50m"` / `"10m"` | **No fallback** to `sFilename_mesh_boundary`. Turns on `iFlag_preprocess_coastline = 1` to download from **Natural Earth** at `naturalearth_resolution` by default. | **Warning**: enables `iFlag_preprocess_coastline=1` (still **Error** if `expect_coastline_file=True` at `generate_mesh()` time). |
| `1` | `1` | exists on disk | ignored | Runs preprocessing using `sFilename_coastline_boundary` as input (skips Natural Earth download); outputs cleaned `coastline_vector` (and optional `coastline_raster`). | Valid when `expect_coastline_file=False` (or `None`). |
| `1` | `1` | missing / `None` | `"110m"` / `"50m"` / `"10m"` | Falls back to downloading **Natural Earth** at `naturalearth_resolution`; outputs cleaned `coastline_vector` (and optional `coastline_raster`). | Valid when `None`; **Warning** when a missing path was passed; **Error** if `expect_coastline_file=True` at `generate_mesh()` time. |

For **structured meshes** (`hexagon`, `square`, `latlon`, `dggrid`, `triangular`, `cubicsphere`, `healpix`, `isea`, `rhealpix`):
- Coastline masking is **not needed** during mesh generation whether `iFlag_global = 1` or `iFlag_global = 0`.
- If `iFlag_land_ocean_mask = 1`, `check_mesh_parameters()` emits a **warning** noting that coastline masking is ignored for structured mesh generation.

---

## 3. Matrix Across All Mesh Types

Status legend:
- **Used** — actively consumed by the mesh generator today.
- **Partial** — accepted in signature or forwarded, not wired through `generate_mesh()`.
- **Ignored** — not used by this mesh type during generation.

| Mesh Type (`iMesh_type` / `sMesh_type`) | Category | `iFlag_global = 1` Needs Coastline? | `iFlag_global = 0` Domain Boundary (`sFilename_mesh_boundary` / `pBoundary_wkt`) | `iFlag_land_ocean_mask` | `sFilename_coastline_boundary` | `naturalearth_resolution` | JIGSAW Coastline (`iFlag_run_jigsaw = 1`) |
|---|---|---|---|---|---|---|---|
| `hexagon` (`1`) | Structured | No | Used (`resolved_wkt`) | Ignored (warn) | Ignored | Ignored | N/A |
| `square` (`2`) | Structured | No | Used (`resolved_wkt`) | Ignored (warn) | Ignored | Ignored | N/A |
| `latlon` (`3`) | Structured | No | Used (`resolved_wkt`) | Ignored (warn) | Ignored | Ignored | N/A |
| `dggrid` (`5`) | Structured | No | Used (`sFilename_boundary_in`) | Ignored (warn) | Ignored | Ignored | N/A |
| `triangular` (`6`) | Structured | No | Ignored in `generate_mesh()` | Ignored (warn) | Ignored | Ignored | N/A |
| `cubicsphere` (`8`) | Structured | No | Used (`resolved_wkt`) | Ignored (warn) | Ignored | Ignored | N/A |
| `healpix` (`9`) | Structured | No | Used (`resolved_wkt`) | Ignored (warn) | Ignored | Ignored | N/A |
| `isea` (`10`) | Structured | No | Used (`resolved_wkt`) | Ignored (warn) | Ignored | Ignored | N/A |
| `rhealpix` (`11`) | Structured | No | Used (`resolved_wkt`) | Ignored (warn) | Ignored | Ignored | N/A |
| `mpas` (`4`, `iFlag_run_jigsaw = 0`) | Unstructured | When `iFlag_land_ocean_mask = 1` | Used (`resolved_wkt` unless polar) | **Used** | **Used** (`sFilename_land_ocean_mask_in`) | Default source if `iFlag_preprocess_coastline = 1` & path is `None` | N/A |
| `mpas` (`4`, `iFlag_run_jigsaw = 1`) | Unstructured | When `iFlag_land_ocean_mask = 1` | Used (`resolved_wkt` unless polar) | **Used** | **Used** (`saveesm` + `aConfig_jigsaw["sFilename_coastline_vector"]`) | Default source if `iFlag_preprocess_coastline = 1` & path is `None` | **Used** (`iFlag_geom_coastline`, `iFlag_spac_coastline`) |
| `tin` (`7`, `iFlag_run_jigsaw = 0`) | Unstructured | No (reads netCDF) | Used (`resolved_wkt` unless polar) | Ignored | Ignored | Ignored | N/A |
| `tin` (`7`, `iFlag_run_jigsaw = 1`) | Unstructured | When `iFlag_land_ocean_mask = 1` | Used (`resolved_wkt` unless polar) | Partial | Partial (`aFilename_coastline_in` in `create_tin_mesh`, not forwarded by `generate_mesh()`) | Default source if `iFlag_preprocess_coastline = 1` & path is `None` | Partial |

---

## 4. Proposed Unified Interface (Zero-Alias Target)

1. **One canonical parameter set**:
   - `iFlag_global: int` (`0` or `1`)
   - `iFlag_land_ocean_mask: int` (`0` or `1`)
   - `iFlag_preprocess_coastline: int` (`0` or `1`)
   - `sFilename_coastline_boundary: str | None` (any source: Natural Earth, HydroSHEDS, custom)
   - `naturalearth_resolution: str` (`"110m"`, `"50m"`, `"10m"`)
2. **One check entry point**: `check_mesh_parameters(case_or_config, *, strict=False, expect_coastline_file=None)`
   - Distinguishes structured meshes (warn if `iFlag_land_ocean_mask = 1`, never require coastline) from unstructured meshes (`mpas`, `tin` with JIGSAW).
   - Understands whether `iFlag_preprocess_coastline = 1` means `sFilename_coastline_boundary` is an optional local source file (defaulting to Natural Earth when `None`).
   - Never mutates the config dict and never falls back to `sFilename_mesh_boundary`.
3. **One preprocessing entry point**: `preprocess_coastline_and_land_ocean_mask(...)`
   - Called whenever `iFlag_land_ocean_mask = 1` and `iFlag_preprocess_coastline = 1`.
   - Returns `{"coastline_vector", "coastline_raster", "nrow_space", "ncolumn_space"}`.
4. **Update `pyflowline` directly** to pass the canonical keys and drop duplicate coastline/boundary checks from `pycase.py`.
