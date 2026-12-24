# PyEarthMesh Configuration Architecture

## 1. Overview

`pyearthmesh` uses a **YAML-only, two-tier configuration subsystem** rooted in `pyearthmesh/config/config_manager.py`, backed by mesh-specific workflow compilers (`pyearthmesh/config/workflows/`) and native parameter providers (`pyearthmesh/classes/meshconfig.py`).

It serves both:
1. **Standalone mesh generation** in `pyearthmesh` (`load_configuration` / `create_workflow`).
2. **Compositional downstream workflows** when referenced via `paths.mesh` or `paths.mesh_configuration` from `pyflowline` (and transitively from `pyhexwatershed`).

```mermaid
flowchart TD
    HW["pyhexwatershed_<region>.yaml\n(DEM, breach/elevation, hexwatershed binary)"]
    FL["pyflowline_<region>_<mesh>.yaml\n(river simplification, intersection, basins)"]
    EM["pyearthmesh_<region>_<mesh>.yaml\n(mesh type, resolutions, bbox, boundaries, coastline, JIGSAW)"]
    CM["pyearthmesh.config.config_manager\n(load_workflow_config, compile_workflow, create_workflow)"]
    WF["pyearthmesh.config.workflows\n(MPAS, LatLon, Healpix, RHealpix, ISEA)"]
    MC["pyearthmesh.classes.meshconfig.ConfigManager\n(BaseMeshConfig: Jigsaw, MPAS, Healpix, ISEA, LatLon)"]

    HW -- "paths.flowline" --> FL
    FL -- "paths.mesh / paths.mesh_configuration" --> EM
    EM --> CM
    CM --> WF
    WF --> MC
```

---

## 2. Canonical 9-Function Config API

Exposed on both `pyearthmesh` and `pyearthmesh.config` (zero legacy aliases or `sys.modules` shims):

| Function | Layer | Responsibility |
| :--- | :--- | :--- |
| `create_configuration(filename, ...)` | Template | Write a sectioned `.yaml` template (rejects `.json` / non-YAML with `ValueError`). |
| `load_configuration(filename, **kwargs)` | Execution | Load `.yaml`, apply in-memory overrides, and return an instantiated workflow/case object. |
| `create_workflow(config_or_path, **kwargs)` | Execution | Build and return a registered workflow (`MPASWorkflow`, `LatLonWorkflow`, `HealpixWorkflow`, `RHealpixWorkflow`, `ISEAWorkflow`) from a YAML path, `WorkflowSpec`, or `dict`. |
| `load_workflow_config(filename)` | Data | Load `.yaml` (or directory / extensionless stem), resolve platform & relative paths, normalize `date`, and return `dict`. |
| `dump_workflow_config(config, filename)` | Data | Clean `Path`/NumPy values, strip internal runtime keys, and write `.yaml` (rejects `.json` with `ValueError`). |
| `compile_workflow(spec_or_config)` | Compiler | Compile sectioned YAML (`workflow`, `resolutions`, `region`, `flags`, `paths`, `jigsaw`) into backend-native mesh keys. |
| `package_root()` | Path | Locate installed `pyearthmesh` directory via `importlib.resources.files`. |
| `project_root()` | Path | Walk upward for `setup.py` or `pyproject.toml`. |
| `join_project_path(*args)` | Path | Join path components relative to `project_root()`. |

---

## 3. Sectioned YAML Schema (`DEFAULT_CONFIG` & `DEFAULT_MESH_CONFIG`)

User-facing configuration files use **YAML only (`.yaml` / `.yml`)** with `#` comments and cross-platform path mappings (`Darwin`, `Linux`, `Windows`, `default`):

```yaml
workflow:
  mesh_type: mpas                 # mpas | latlon | healpix | rhealpix | isea | hexagon | square | dggrid | tin
  case_index: 1
  date: "20261224"                # YYYYMMDD (defaults to today if omitted/null)
  model: jigsaw
  job: mpas
  region: mississippi
  standalone: true                # Overridden to 1 (pyflowline) or 0 (pyhexwatershed) when composed
  run_on_hpc: false
  debug: false

resolutions:
  degree: 0.05
  meter: 5000.0
  ocean_km: 100.0
  land_km: 50.0
  river_network_km: 5.0
  coastline_km: 10.0
  lake_boundary_km: 5.0
  watershed_boundary_km: 5.0

region:
  bbox:
    left: -113.9333
    right: -77.8417
    bottom: 29.0873
    top: 50.6421

flags:
  create_mesh: true
  save_mesh: true
  mesh_boundary: true
  global: false
  rotation: false
  visualization: false
  run_jigsaw: true

paths:
  workspace_input:
    Darwin: /Users/user/data/mississippi/input
    Linux: /public/home/user/data/mississippi/input
    default: ./input
  workspace_output:
    Darwin: /Users/user/scratch/04model/pyearthmesh/mississippi
    Linux: /data/share/user/04model/pyearthmesh/mississippi
    default: ./output
  mesh_boundary: ./input/watershed_boundary/watershed_boundary.geojson
  spatial_reference: ./input/watershed_boundary/watershed_boundary.geojson
  river_network_vector: ./input/river/rivers_simplified.geojson
  river_network_raster: ./input/river/river_network_mask.tif
  watershed_boundary_vector: ./input/watershed_boundary/watershed_boundary.geojson
  watershed_boundary_raster: ./input/watershed_boundary/watershed_boundary_mask.tif
  coastline_vector: ./input/coastline/land_ocean_mask.geojson
  coastline_raster: ./input/coastline/land_ocean_mask.tif
  region_geometry: ./input/region.geojson
  naturalearth_land: ./input/naturalearth_land.geojson

jigsaw:
  standalone: true
  dhdx_lim: 0.12
  optm_iter: 64
  hfun_hmin: 2.0
  iFlag_geom: true
  iFlag_spac: true
  iFlag_geom_river_network: true
  iFlag_spac_river_network: true
  iFlag_spac_watershed_boundary: true
  iFlag_spac_coastline: true
```

### Path Resolution Rules
- **Platform selection:** String/`Path` values are used directly; dicts select `platform.system()` (`Darwin`, `Linux`, `Windows`), falling back to `default`.
- **Relative paths:** Resolved relative to the **YAML file's parent directory**, not the current working directory.

---

## 4. Workflow & Native Config Architecture

### 4.1 Workflow Registry (`pyearthmesh/config/workflows/`)
- `BaseWorkflow` (`base.py`): Shared orchestration interface (`.setup()`, `.run()`, `.export()`).
- Registered mesh workflows:
  - `MPASWorkflow` (`mpas_workflow.py`)
  - `LatLonWorkflow` (`latlon_workflow.py`)
  - `HealpixWorkflow` (`healpix_workflow.py`)
  - `RHealpixWorkflow` (`rhealpix_workflow.py`)
  - `ISEAWorkflow` (`isea_workflow.py`)

### 4.2 Native Parameter Provider (`pyearthmesh/classes/meshconfig.py`)

```text
BaseMeshConfig (Abstract Base Class)
├── JigsawConfig   (ncolumn_space, nrow_space, hfun_hmin/hmax, iFlag_geom_*, iFlag_spac_*, dResolution_*)
├── MPASConfig     (sFilename_mpas_mesh_netcdf, sFilename_jigsaw_mesh_netcdf, iFlag_run_jigsaw, pBoundary_wkt)
├── HealpixConfig  (nside [power of 2], nest)
├── ISEAConfig     (resolution, aperture [3 for ISEA3H, 4 for ISEA4H])
└── LatLonConfig   (dLongitude_degree, dLatitude_degree, dLongitude_left/right, dLatitude_bot/top)

ConfigManager (Registry & Orchestrator)
```

- `ConfigManager.get_available_mesh_types()` returns `['jigsaw', 'mpas', 'healpix', 'isea', 'latlon']`.
- Extend with a custom mesh by subclassing `BaseMeshConfig` and calling `ConfigManager.register_mesh_config("mymesh", MyMeshConfig)`.

---

## 5. Usage Examples

### Modern Workflow Pipeline (Recommended)

```python
from pyearthmesh.config import compile_workflow, create_workflow, load_workflow_config

# 1. Inspect resolved YAML config dictionary
cfg = load_workflow_config("pyearthmesh_mississippi_mesh.yaml")

# 2. Compile sectioned spec to backend-native keys
native = compile_workflow(cfg)

# 3. Instantiate and run workflow with optional in-memory overrides
workflow = create_workflow("pyearthmesh_mississippi_mesh.yaml", debug=True)
workflow.setup()
mesh = workflow.run()
```

### Low-Level `ConfigManager` (Native Defaults & Validation)

```python
from pyearthmesh.classes.meshconfig import ConfigManager

manager = ConfigManager("mpas")
defaults = manager.get_default_config()
manager.validate_config(defaults)
```

---

## 6. Integration with `pyflowline` & `pyhexwatershed`

When `pyflowline` loads a case YAML referencing `paths.mesh` (or `paths.mesh_configuration`):
1. `pyflowline` loads the file via `pyearthmesh.config.config_manager.load_workflow_config(...)`, resolving all mesh paths relative to the `pyearthmesh` YAML directory.
2. Registered workflows (`mpas`, `latlon`, `healpix`, `rhealpix`, `isea`) are compiled via `pyearthmesh`'s `compile_workflow(...)`, preserving `jigsaw:` (plus `dResolution_*`) under `compiled["aConfig_jigsaw"]`.
3. `flowlinecase` constructs `MeshCase(mesh_config)` and overrides shared runtime fields (`iFlag_standalone`, `sJob`, `sRegion`, `sWorkspace_output`, `iMesh_type`, `sMesh_type`) in memory without modifying `mesh.yaml` on disk.
4. `pyhexwatershed` delegates mesh type (`sMesh_type`), resolution (`dResolution_meter`), and mesh path (`sFilename_mesh`) to `pPyFlowline` / `pMesh_case` rather than duplicating mesh settings in its own YAML.

---

## 7. Related Documentation
- [PyHexWatershed Unified YAML Configuration Architecture](../../../pyhexwatershed/docs/source/yaml_configuration_architecture.md)
- [PyFlowline Architecture Reference](../../../pyflowline/docs/source/architecture.md)
- [PyEarthMesh Architecture Reference](architecture.md)
