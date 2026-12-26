# PyEarthMesh Architecture Reference

`pyearthmesh` (v0.1.1) is a lightweight, high-performance mesh generation and spatial modeling package for Earth science applications, developed by Dr. Chang Liao (Pacific Northwest National Laboratory / E3SM project).

It is a member of the **PyEarthSuite** ecosystem, providing regular grids, discrete global grid systems (DGGS), and unstructured Voronoi/Delaunay meshes with a unified configuration, validation, boundary/coastline preprocessing, and execution interface.

---

## 1. Architectural Philosophy & Design Principles

PyEarthMesh is built around five core design principles:

1. **Two-Tier Compiler Architecture (Frontend vs. Backend Separation)**:
   - **Tier 1 (Frontend Intent)**: Users express mesh requirements in mesh-agnostic scientific terms (domain boundary, target cell sizes in km, feature refinement flags) via a YAML file (`workflow_config.yaml`) or a `WorkflowSpec` object.
   - **Compiler Boundary**: [`compile_workflow()`](../../pyearthmesh/config/config_manager.py) lowers high-level intent into the specific parameter vocabulary, units, and flags required by low-level mesh generators.
   - **Tier 2 (Backend Execution)**: Runtime adapters (`MeshCase`, `MPASCase`, etc.) orchestrate validation, coastline/boundary preprocessing, binary workspace setup, and mesh generation.

2. **Single Owner of Mesh State, Config & Validation**:
   - `pyearthmesh_<region>_<mesh>.yaml` is standalone-runnable in `pyearthmesh` and is composed via `paths.mesh` or `paths.mesh_configuration` from `pyflowline` (and transitively via `paths.flowline` from `pyhexwatershed`).
   - Upstream orchestrators (`pyflowline`, `pyhexwatershed`) keep only their own domain attributes (flowline/basin or watershed/DEM state) and delegate mesh state to `MeshCase`; runtime-shared fields (`iFlag_standalone`, `sJob`, `sRegion`, `sWorkspace_output`, `iMesh_type`, `sMesh_type`) are overridden in memory without mutating `mesh.yaml` on disk.
   - `pyearthmesh` owns `DEFAULT_MESH_CONFIG`, mesh-type normalization (`resolve_mesh_type()`), parameter checking (`check_mesh_parameters()`), derived intermediate paths (`*_boundary.geojson`), external binary setup (`setup_mesh_binaries()`), and nested JIGSAW configuration.

3. **Unified Coastline & Land-Ocean Mask Interface**:
   - `sFilename_coastline_boundary` is the canonical coastline/land polygon vector path; `naturalearth_land` is supported as a local Natural Earth source path inside `aConfig_preprocessing` (legacy `sFilename_land_vector`, `land_vector_in`, and `land_vector` are removed).
   - Structured meshes (and `tin` without JIGSAW) ignore land-ocean masking during generation and emit a warning when `iFlag_land_ocean_mask = 1`.
   - For unstructured meshes (`mpas`, and `tin` with `iFlag_run_jigsaw = 1`), `check_mesh_parameters()` never falls back to `sFilename_mesh_boundary`. When `iFlag_land_ocean_mask` is `None`, it infers `1` if `sFilename_coastline_boundary` exists on disk and `0` otherwise. When `iFlag_land_ocean_mask = 1` and neither a local `sFilename_coastline_boundary` nor an existing `naturalearth_land` is available (outside `expect_coastline_file=True`), it warns and enables `iFlag_preprocess_coastline = 1` to download from Natural Earth by default.

4. **Mesh Family Modularity**:
   - Distinct mesh families live in dedicated subpackages:
     - **Structured Grids**: `latlon`, `square`, `hexagon`, `triangular`, `cubicsphere`
     - **Spherical DGGS**: `healpix`, `rhealpix`, `isea`, `dggrid`
     - **Unstructured Meshes**: `mpas`, `tin`, `jigsaw`

5. **Multi-Scale & High-Resolution Storage**:
   - Meshes scale from regional watersheds to global domains with 100M+ cells.
   - Outputs span GIS vectors (GeoJSON, GeoParquet, Shapefile, KML), climate-model NetCDF, and chunked/compressed Zarr.

---

## 2. High-Level System Architecture

```mermaid
flowchart TD
    subgraph Upstream ["Upstream Callers / Frontend"]
        YAML["pyearthmesh_<region>_<mesh>.yaml"]
        Spec["WorkflowSpec (In-Memory)"]
        Caller["pyflowline / pyhexwatershed\n(paths.mesh / paths.mesh_configuration)"]
    end

    subgraph Config ["pyearthmesh.config"]
        CM["config_manager.py\n(YAML-only, compile_workflow)"]
        WFs["Workflows (BaseWorkflow)\nMPAS, LatLon, HEALPix, ISEA, rHEALPix"]
    end

    subgraph Runtime ["Unified Runtime & Preprocessing"]
        MC["MeshCase (classes/meshcase.py)\npreprocess() / preprocess_boundaries()\nupdate_river_network() / run()"]
        GM["generate_mesh.py\ncheck_mesh_parameters\nresolve_mesh_type\nsetup_mesh_binaries\ndetermine_mesh_boundary\nresolve_reference_projection\nset_boundary_based_on_dem\ngenerate_mesh"]
    end

    subgraph Engines ["Mesh Engines (pyearthmesh.meshes)"]
        Structured["Structured Grids\nhexagon, square, latlon,\ntriangular, cubicsphere"]
        DGGS["Spherical DGGS\nhealpix, rhealpix, isea, dggrid"]
        Unstructured["Unstructured\nmpas, tin, jigsaw"]
    end

    subgraph Utils ["pyearthmesh.utility"]
        Coast["coastline/\npreprocess, buffer, river mask"]
        Conv["conversion/\nZarr, vector, coordinates"]
        Geom["geometry/ & mpas_tools/\n& potentiometric/"]
    end

    subgraph Outputs ["Outputs"]
        Vec["GeoJSON / Parquet / KML"]
        NC["NetCDF"]
        Zarr["Chunked Zarr"]
    end

    YAML --> CM
    Spec --> CM
    CM --> WFs
    WFs --> MC
    Caller --> MC
    Caller --> GM
    MC --> GM
    MC --> PB
    PB --> Coast
    GM --> Structured
    GM --> DGGS
    GM --> Unstructured
    Engines --> Utils
    Engines --> Outputs
```

---

## 3. Subsystem Breakdown

### 3.1 `pyearthmesh.config` & `pyearthmesh.config.workflows`
YAML-only configuration management, two-tier workflow compilation, and workflow factories.

| Module / Class | Key Functions & Responsibilities | Description |
| :--- | :--- | :--- |
| [`config_manager.py`](../../pyearthmesh/config/config_manager.py) | `create_configuration()`, `load_configuration()`, `create_workflow()`, `load_workflow_config()`, `dump_workflow_config()`, `compile_workflow()`, `package_root()`, `project_root()`, `join_project_path()` | Canonical configuration subsystem (YAML-only user configs; workflow registry and factory). |
| [`base.py`](../../pyearthmesh/config/workflows/base.py) (`WorkflowSpec`, `BaseWorkflow`) | `from_dict()`, `to_dict()`, `validate()`, `compile_frontend_to_backend()`, `build_case()`, `setup()`, `run()`, `create_hpc_job()` | Frontend contract and abstract workflow lifecycle base class. |
| [`mpas_workflow.py`](../../pyearthmesh/config/workflows/mpas_workflow.py) (`MPASWorkflow`) | `translate_frontend_to_backend()`, `build_case()` | Compiles ocean/land/river/coastline resolutions to JIGSAW sizing parameters and builds `MPASCase`. |
| [`latlon_workflow.py`](../../pyearthmesh/config/workflows/latlon_workflow.py) (`LatLonWorkflow`) | `translate_frontend_to_backend()`, `build_case()` | Computes grid extents and bounds from bounding box and degree resolution. |
| [`healpix_workflow.py`](../../pyearthmesh/config/workflows/healpix_workflow.py) (`HealpixWorkflow`) | `translate_frontend_to_backend()`, `build_case()` | Translates meter resolution to HEALPix `nside` level and nesting/tiling options. |
| [`isea_workflow.py`](../../pyearthmesh/config/workflows/isea_workflow.py) (`ISEAWorkflow`) | `translate_frontend_to_backend()`, `build_case()` | Maps meter resolution and aperture modes (`ISEA3H`, `ISEA4H`) to DGGAL/DGGRID parameters. |
| [`rhealpix_workflow.py`](../../pyearthmesh/config/workflows/rhealpix_workflow.py) (`RHEALPixWorkflow`) | `translate_frontend_to_backend()`, `build_case()` | Configures rHEALPix DGGS planar projections and hierarchical tiling. |

---

### 3.2 `pyearthmesh.classes`
Runtime case adapters, backend configuration registries, and mesh topology primitives.

| Module / Class | Key Attributes & Methods | Description |
| :--- | :--- | :--- |
| [`basecase.py`](../../pyearthmesh/classes/basecase.py) (`BaseCase`) | `setup()`, `run()`, `create_hpc_job()` | Abstract base class standardizing case lifecycle execution across engines. |
| [`meshcase.py`](../../pyearthmesh/classes/meshcase.py) (`MeshCase`) | `check_parameters()`, `preprocess()`, `setup()`, `update_river_network()`, `run()`, `should_preprocess_coastline`, `lake_boundary_vector` | Generic runtime adapter wrapping validation, coastline/boundary preprocessing, binary setup, JIGSAW river-network updates, and `generate_mesh()` across all mesh types. Primary entry point for `pyflowline`. |
| [`meshcase.py`](../../pyearthmesh/classes/meshcase.py) (`meshcase`) | `sCase`, `sWorkspace_output`, `sFilename_mesh` | Lightweight standalone mesh run case container. |
| [`meshconfig.py`](../../pyearthmesh/classes/meshconfig.py) | `MPASConfig`, `LatLonConfig`, `HealpixConfig`, `ISEAConfig`, `JigsawConfig` | Backend configuration registries holding native parameter defaults and validation. |
| [`meshcell.py`](../../pyearthmesh/classes/meshcell.py) (`pymeshcell`) | `lCellID`, `dLongitudeCenter`, `dLatitudeCenter`, `aVertex`, `aEdge`, `aNeighbor` | Core topological cell primitive supporting Voronoi, hexagonal, triangular, and square geometries. |
| [`vertex.py`](../../pyearthmesh/classes/vertex.py), [`edge.py`](../../pyearthmesh/classes/edge.py), [`link.py`](../../pyearthmesh/classes/link.py) | `pyvertex`, `pyedge`, `pycelllink` | Geometric and connectivity primitives for cell vertices, edges, and neighbor links. |
| Mesh cell subclasses | `pyhexagon`, `pysquare`, `pylatlon`, `pympas`, `pytin`, `pydggrid` | Lazy-loaded (via `__getattr__` in [`pyearthmesh/__init__.py`](../../pyearthmesh/__init__.py)) specialized cell classes. |

---

### 3.3 `pyearthmesh.meshes`
Central orchestration entry points and mesh generation engines grouped by geometric family.

#### Orchestration & Validation
| Module | Key Functions & Constants | Description |
| :--- | :--- | :--- |
| [`generate_mesh.py`](../../pyearthmesh/meshes/generate_mesh.py) | `MESH_TYPE_MAP`, `MESH_TYPE_TO_ID`, `resolve_mesh_type()`, `resolve_reference_projection()`, `set_boundary_based_on_dem()`, `check_mesh_parameters()`, `setup_mesh_binaries()`, `determine_mesh_boundary()`, `generate_mesh()` | Single entry point for mesh-type normalization (11 canonical types), DEM/CRS boundary resolution, parameter validation (with `aConfig_mesh` fallback), `jigsaw`/`dggrid` workspace & binary setup, boundary resolution, and mesh generation. |

#### Structured & DGGS Meshes (`pyearthmesh.meshes.structured`)
- **Hexagon** (`structured/hexagon`, ID `1`): Projected regular hexagonal grids.
- **Square** (`structured/square`, ID `2`): Projected Cartesian grids.
- **LatLon** (`structured/latlon`, ID `3`): Geographic longitude/latitude grids with optional `iFlag_fill_hole`.
- **DGGRID** (`structured/dggs/dggrid`, ID `5`): Icosahedral Snyder Equal Area grids via external `dggrid` binary (`dggrid_find_resolution_by_index`).
- **Triangular** (`structured/triangular`, ID `6`): Projected regular triangular tessellations.
- **Cubicsphere** (`structured/cubicsphere`, ID `8`): Cubed-sphere grids via `tempestremap`.
- **HEALPix & rHEALPix** (`structured/dggs/healpix`, IDs `9`, `11`): Hierarchical Equal Area isoLatitude Pixelization with optional tiled mode.
- **ISEA** (`structured/dggs/isea`, ID `10`): ISEA DGGS grids with optional tiled mode.

#### Unstructured Meshes (`pyearthmesh.meshes.unstructured`)
- **MPAS** (`unstructured/mpas`, ID `4`): Centroidal Voronoi tessellations and `MPASCase` adapter; supports JIGSAW generation and land-ocean masking (`saveesm` region masks).
- **TIN** (`unstructured/tin`, ID `7`): Triangular Irregular Networks for complex terrain/bathymetry (supports JIGSAW when `iFlag_run_jigsaw = 1`).
- **JIGSAW** (`unstructured/jigsaw`): Interface to the JIGSAW Delaunay engine, sizing functions, and ESM/TIN exporters.

---

### 3.4 `pyearthmesh.utility`
Organized into five focused subpackages:

| Subpackage | Key Modules & Functions | Description |
| :--- | :--- | :--- |
| `coastline/` | [`preprocess_coastline.py`](../../pyearthmesh/utility/coastline/preprocess_coastline.py) (`preprocess_coastline_and_land_ocean_mask`, `preprocess_coastline_vector`, `filter_antarctic_polygons`), [`create_coastline_vector_buffer.py`](../../pyearthmesh/utility/coastline/create_coastline_vector_buffer.py), [`create_coastline_raster_buffer.py`](../../pyearthmesh/utility/coastline/create_coastline_raster_buffer.py), [`extend_land_mask_to_rivers.py`](../../pyearthmesh/utility/coastline/extend_land_mask_to_rivers.py), `extract_land_meshcells*.py` | Cleans coastlines, removes small islands/internal rings, reconciles land masks with river flowlines, creates geodesic vector buffers or raster-space buffers with antimeridian fixes, and extracts land mesh cells. Falls back to Natural Earth when `sFilename_coastline_boundary` is missing or `None`. |
| `preprocess/` | [`river_network.py`](../../pyearthmesh/utility/preprocess/river_network.py) (`preprocess_river_network`), [`polygon_feature.py`](../../pyearthmesh/utility/preprocess/polygon_feature.py) (`preprocess_polygon_feature`), re-exports `preprocess_coastline_and_land_ocean_mask` | Pure, config-free feature preprocessors (minimum edge length conditioning + global spacing rasterization) for river networks, watershed boundaries, lake boundaries, and coastlines. |
| `conversion/` | [`zarr_io.py`](../../pyearthmesh/utility/conversion/zarr_io.py), [`zarr_config.py`](../../pyearthmesh/utility/conversion/zarr_config.py), [`convert_mesh_formats.py`](../../pyearthmesh/utility/conversion/convert_mesh_formats.py), [`convert_boundary_to_vector.py`](../../pyearthmesh/utility/conversion/convert_boundary_to_vector.py), [`convert_coordinates.py`](../../pyearthmesh/utility/conversion/convert_coordinates.py), `convert_attributes.py`, `convert_vector_to_domain_file.py` | Format conversion between GDAL vectors, NetCDF/domain files, and chunked Zarr (`lz4`/`zstd`), plus coordinate and attribute transformations. |
| `geometry/` | [`enforce_min_edge_length_polygon.py`](../../pyearthmesh/utility/geometry/enforce_min_edge_length_polygon.py), `mesh_utility.py`, `healpix_zone.py`, `find_minimal_enclosing_polygon.py` | Topology-safe geodesic minimum edge length enforcement for polygons, geometry validity/quality checks, HEALPix zone helpers, and enclosing polygon computation. |
| `mpas_tools/` | `compose.py`, `mpasmsh.py`, `spacing.py` | MPAS mesh composition and spacing utilities. |
| `potentiometric/` | `calculate_potentiometric.py` | Potentiometric surface calculations on meshes. |

---

## 4. Execution Lifecycle

### A. Workflow-Driven Lifecycle (Standalone `pyearthmesh`)
```text
1. Load YAML                 load_workflow_config("workflow_config.yaml")
           │
           ▼
2. Compile Spec              compile_workflow(spec)
           │                 └── Translates units (km -> degrees), maps keys, applies defaults
           ▼
3. Construct Case            create_workflow(config) -> Workflow & Case (in-memory)
           │
           ▼
4. Validate & Execute        case.check_parameters() -> case.setup() -> case.run()
```

### B. Upstream Orchestrator Lifecycle (e.g. `pyhexwatershed` -> `pyflowline` -> `MeshCase`)
```text
0. Compose Mesh YAML         pyflowline loads paths.mesh / paths.mesh_configuration
           │                 via pyearthmesh.config.config_manager.load_workflow_config()
           │                 and compiles via pyearthmesh.compile_workflow()
           ▼
1. Pass Mesh Dict            MeshCase(mesh_config)
           │                 ├── Overrides runtime-shared fields in memory (iFlag_standalone,
           │                 │   sJob, sRegion, sWorkspace_output, iMesh_type, sMesh_type)
           │                 └── Normalizes sMesh_type / iMesh_type & derives output GeoJSON paths
           ▼
2. Validate Parameters       mesh_case.check_parameters()
           │                 └── Infers iFlag_land_ocean_mask, checks boundary/MPAS/polar flags,
           │                     resolves DGGRID resolution & aConfig_jigsaw, checks naturalearth_land
           ▼
3. Setup & Preprocess        mesh_case.setup(river_network_vector=...)
           │                 └── Optional coastline preprocessing, boundary GeoJSONs,
           │                     jigsaw/dggrid workspace & binary setup
           ▼
4. Optional Hook             mesh_case.update_river_network(simplified_flowline_path)
           │                 └── Updates aConfig_jigsaw["sFilename_river_network_vector"]
           ▼
5. Generate Mesh             mesh_case.run() -> generate_mesh(self.config)
```

---

## 5. Related Documentation
- [config_manager_architecture.md](config_manager_architecture.md) — Two-tier YAML compiler and `BaseMeshConfig` registry details.
- [PyHexWatershed Unified YAML Configuration Architecture](../../../pyhexwatershed/docs/source/yaml_configuration_architecture.md) — End-to-end 3-layer YAML schema (`pyhexwatershed` → `pyflowline` → `pyearthmesh`).
- [PyHexWatershed Architecture Reference](../../../pyhexwatershed/docs/source/architecture.md) — Top-level watershed orchestration and C++ solver boundary.
- [PyFlowline Architecture Reference](../../../pyflowline/docs/source/architecture.md) — River network and basin orchestration.
- [mpas_mesh_generation.md](mpas_mesh_generation.md) — MPAS / JIGSAW generation guide.
- [coastline_interface_matrix.md](../../plans/coastline_interface_matrix.md) — Decision table and mesh-by-mesh coastline support matrix.
