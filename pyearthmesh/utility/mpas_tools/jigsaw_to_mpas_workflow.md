# JIGSAW Triangle Mesh to MPAS Mesh Workflow in `pyearthmesh`

This document describes how `pyearthmesh` generates a variable-resolution
JIGSAW Delaunay triangulation and converts it into a valid MPAS Voronoi dual
mesh (NetCDF and GeoJSON / in-memory cell objects).

## End-to-End Pipeline

```mermaid
flowchart TD
    A["Config & Input Datasets<br/>(coastline, river, watershed, lake, dam, city)"] --> B["MPAS Workflow / create_mpas_mesh()"]
    B --> C["run_jigsaw()<br/>(build geom.msh, spac.msh, init.msh)"]
    C --> D["jigsawpy.cmd.marche()<br/>(Eikonal gradient smoothing on h(x))"]
    D --> E["jigsawpy.cmd.tetris() / jigsaw()<br/>(Delaunay triangulation -> mesh)"]
    E --> F["saveesm()"]
    F --> G["inject_edge_tags(mesh)<br/>(copy edge IDtags onto nodes)"]
    G --> H["jigsaw_mesh_to_netcdf()<br/>(tmp/mesh_triangles.nc)"]
    H --> I["mpas_tools.mesh.conversion.convert()<br/>(runs MpasMeshConverter.x -> out/base_mesh.nc)"]
    I --> J["_land_mask_from_geojson()<br/>(compute_mpas_region_masks -> tmp/land_mask.nc)"]
    J --> K1["Ocean partition:<br/>cull(dsBaseMesh, dsMask=dsLandMask)<br/>-> convert() -> out/culled_mesh.nc"]
    J --> K2["Land partition:<br/>cull(dsBaseMesh, dsInverse=dsLandMask)<br/>-> convert() -> out/invert_mesh.nc"]
    K2 --> L["create_mpas_mesh()<br/>(read invert_mesh.nc, filter by boundary,<br/>build cell objects & save mpas.geojson)"]
```

## Delaunay-to-Voronoi Duality Mapping

![JIGSAW Delaunay TIN to MPAS Voronoi Dual Mesh](figures/tin_to_mpas_dual.svg)

JIGSAW produces a triangular **primal** mesh (`mesh.point`, `mesh.tria3`).
`jigsaw_mesh_to_netcdf()` maps it to the MPAS **dual** mesh inputs:

| JIGSAW (`jigsaw_msh_t`) | MPAS NetCDF (`mesh_triangles.nc`) | Notes |
| --- | --- | --- |
| `mesh.point` (`n` nodes) | `nCells`, `xCell`, `yCell`, `zCell`, `featureTagCell` | Coordinates converted from `km` to `m` on sphere (`on_a_sphere="YES"`). |
| `mesh.tria3` (`m` triangles) | `nVertices`, `xVertex`, `yVertex`, `zVertex`, `featureTagVertex` | Vertex locations are the **circumcenters** of each triangle (`mpas_tools.mesh.creation.util.circumcenter`). |
| `mesh.tria3["index"] + 1` | `cellsOnVertex(nVertices, vertexDegree=3)` | Converted from 0-based (Python/JIGSAW) to 1-based (MPAS/Fortran) indexing. |
| `mesh.edge2["IDtag"]` | Propagated to `mesh.point["IDtag"]` | Done beforehand by `inject_edge_tags(mesh)`. |

## Stage-by-Stage Breakdown

### 1. Build JIGSAW Inputs and Triangulation
File: `pyearthmesh/meshes/unstructured/jigsaw/run_jigsaw.py`

- **Geometry (`geom`)**: Assembles optional point, polyline, and polygon
  constraints (`dam`, `city`, `river_network`, `coastline`,
  `watershed_boundary`, `lake_boundary`) in radians on a sphere of radius
  `FULL_SPHERE_RADIUS = 6371.0` km (or Euclidean if configured).
- **Spacing field (`spac`)**: Builds a global lat/lon spacing raster
  (`ncolumn_space` × `nrow_space`, `h(x)` in km) combining ocean, land,
  coastline, river, watershed, lake, dam, and city target resolutions. Flips
  `spac.value` and `spac.slope` vertically (`np.flipud`) to match JIGSAW's
  south-to-north `ygrid` ordering, then writes `tmp/spac.msh`.
- **Gradient limiting**: Calls `jigsawpy.cmd.marche(opts, spac)` to enforce
  `|dH/dx| <= dhdx_lim` across the spacing field.
- **Triangulation**: Runs `jigsawpy.cmd.tetris()` (multi-level, when
  `opts.bisection != 0`) or `jigsawpy.cmd.jigsaw()` (single-level) to produce
  the spherical Delaunay mesh `mesh`.
- **Diagnostics & preview**: Projects to 2D stereographic (`project`), assigns
  polygon ID tags (`tagcell`), prints JIGSAW quality metrics (`TRISCR`,
  `PWRSCR`, `OBTUSE`, `TOPOL.`), and writes VTK files under `out/`.

### 2. Tag Injection and Raw NetCDF Export
Files:
- `pyearthmesh/meshes/unstructured/jigsaw/saveesm.py`
- `pyearthmesh/utility/mpas_tools/mpasmsh.py`

1. `inject_edge_tags(mesh)` copies the maximum `IDtag` of each constrained edge
   (`mesh.edge2`) onto its two endpoint nodes (`mesh.point`).
2. `jigsaw_mesh_to_netcdf()` creates `tmp/mesh_triangles.nc`
   (`NETCDF3_CLASSIC`) with `nCells`, `nVertices`, `vertexDegree=3`, cell
   coordinates, triangle circumcenter coordinates, `featureTagCell`,
   `featureTagVertex`, and 1-based `cellsOnVertex`.

### 3. Convert Raw Triangulation to Base MPAS Mesh
File: `pyearthmesh/meshes/unstructured/jigsaw/saveesm.py`

- Calls `mpas_tools.mesh.conversion.convert(xr.open_dataset(sFilename_triangles), dir=sWorkspace_jigsaw_out)`.
- Internally executes **`MpasMeshConverter.x`**, which builds edges, orders
  vertices around each cell, constructs full dual connectivity (`edgesOnCell`,
  `verticesOnCell`, `cellsOnCell`, `cellsOnEdge`, `verticesOnEdge`), and
  computes geometric metrics (`areaCell`, `dcEdge`, etc.).
- Writes `out/base_mesh.nc` in `NETCDF4_CLASSIC` format.

### 4. Compute Land/Ocean Mask and Cull Partitions
File: `pyearthmesh/meshes/unstructured/jigsaw/saveesm.py`

![Culling Ocean and Land MPAS Meshes from the Global Base Mesh](figures/global_mesh_culling.svg)

- `_land_mask_from_geojson()` copies the user-supplied land-ocean GeoJSON mask
  (or builds a default Natural Earth + BedMachine Antarctica mask) to
  `tmp/land_coverage.geojson` and runs the external CLI:
  ```bash
  compute_mpas_region_masks \
    -m out/base_mesh.nc \
    -g tmp/land_coverage.geojson \
    -o tmp/land_mask.nc \
    -t cell --process_count 1 --format <netcdf_format>
  ```
- Culls and re-converts both partitions:
  - **Ocean mesh** (`out/culled_mesh.nc`, `out/culled_graph.info`):
    `cull(dsBaseMesh, dsMask=dsLandMask)` → `convert(..., graphInfoFileName=...)`
  - **Land mesh** (`out/invert_mesh.nc`, `out/invert_graph.info`):
    `cull(dsBaseMesh, dsInverse=dsLandMask)` → `convert(..., graphInfoFileName=...)`
- Note: `cull()` invokes **`MpasCellCuller.x`**, and the follow-up `convert()`
  invokes **`MpasMeshConverter.x`** on the culled mesh.

### 5. Load `invert_mesh.nc` into `pyearthmesh`
File: `pyearthmesh/meshes/unstructured/mpas/create_mpas_mesh.py`

- `create_mpas_mesh()` takes `sFilename_invert_mesh` (`out/invert_mesh.nc`),
  reads MPAS connectivity and metric variables, converts longitudes to
  `[-180, 180]`, builds cell polygons and `MeshCell` objects (via
  `convert_gcs_attributes_to_meshcell()`), filters to the requested domain
  (`global`, `antarctic`, `arctic`, or `pBoundary`), optionally computes
  potentiometric elevation for ice-covered cells, and writes `mpas.geojson`.
- Cells with `< 3` vertices, duplicate vertex/edge indices, invalid polygons,
  or inconsistent `verticesOnCell`/`edgesOnCell` lengths are skipped with a
  warning.

## Key Output Artifacts

| File | Produced by | Purpose |
| --- | --- | --- |
| `tmp/geom.msh`, `tmp/spac.msh`, `tmp/init.msh` | `run_jigsaw()` | JIGSAW inputs |
| `tmp/mesh.msh` | `jigsawpy.cmd.tetris()` / `jigsaw()` | Raw JIGSAW triangulation |
| `out/*.vtk` | `run_jigsaw()` | ParaView visualization files |
| `tmp/mesh_triangles.nc` | `jigsaw_mesh_to_netcdf()` | Raw dual-mesh NetCDF input for MPAS-Tools |
| `out/base_mesh.nc` | `convert()` (`MpasMeshConverter.x`) | Valid global MPAS base mesh |
| `tmp/land_mask.nc` | `compute_mpas_region_masks` | Cell-based land/ocean mask |
| `out/culled_mesh.nc`, `out/culled_graph.info` | `cull()` + `convert()` | Culled ocean MPAS mesh |
| `out/invert_mesh.nc`, `out/invert_graph.info` | `cull()` + `convert()` | Culled land MPAS mesh used by `create_mpas_mesh()` |
| `mpas.geojson` | `create_mpas_mesh()` | Final vector mesh cells |

## Debugging Cull / Convert Failures

If `MpasMeshConverter.x` fails right after `MpasCellCuller.x` (for example,
`std::out_of_range: vector::_M_range_check: __n (which is 0) >= this->size() (which is 0)`
during `Order vertices on cell.`), run the diagnostic helper in this directory
against the intermediate NetCDF mesh (e.g., `mesh_in.nc`, `out/base_mesh.nc`,
or `out/invert_mesh.nc`):

```bash
python -m pyearthmesh.utility.mpas_tools.check_mpas_mesh_quality /path/to/mesh.nc
```

It reports `nVertices / nCells`, Euler characteristic (`V - E + C`), cells with
`0` or `< 3` valid vertices/edges, orphan vertices, isolated cells,
out-of-range connectivity indices, and negative/non-finite `areaCell` values.
