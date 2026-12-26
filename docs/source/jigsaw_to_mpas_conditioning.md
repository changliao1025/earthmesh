# JIGSAW-to-MPAS Spherical Mesh Conditioning

This document describes the geometric and topological conditioning applied when converting a spherical JIGSAW triangulation (`mesh.msh`) into an MPAS Voronoi dual mesh (`mesh_triangles.nc` → `base_mesh.nc` → `invert_mesh.nc`).

---

## 1. Background & Root Causes

JIGSAW produces a valid 3D **Constrained Delaunay Triangulation (CDT)** on an ellipsoid/sphere (`ellipsoid-mesh`), whereas MPAS (`MpasMeshConverter.x`) constructs a **Spherical Centroidal Voronoi Tessellation (SCVT)** dual by connecting triangle circumcenters. Two subtle incompatibilities between JIGSAW's primal mesh and MPAS's dual converter can cause `MpasMeshConverter.x` to emit duplicate vertex IDs, self-intersecting polygons, negative `areaCell` (incomplete cells), or degenerate cells (`nEdgesOnCell < 3`) after culling:

### 1.1 3D Chord-Sagitta Radial Drift
When JIGSAW subdivides constrained edges (`mesh.edge2` from `geom.msh` or `tetris` bisection seams) in 3D Cartesian space, new vertices are linearly interpolated along straight 3D Euclidean chords rather than re-projected onto the sphere surface $R = 6371\text{ km}$.

By the chord sagitta approximation $s \approx \frac{L^2}{8R}$:
- A ~20 km segment midpoint sits ~8 m below the sphere.
- A ~100 km segment midpoint sits ~196 m below the sphere.
- A ~512 km coarse seam/coastline chord midpoint sits ~5,150 m below the sphere.

When a triangle combines a vertex on the sphere with vertices on subdivided chords, its 3D plane tilts. Passing unprojected `(xCell, yCell, zCell)` directly into `mpas_tools`'s `circumcenter(on_sphere=True, ...)` shifts circumcenters tangentially enough to invert the azimuthal order of adjacent dual vertices around a cell.

### 1.2 Unconstrained Non-Delaunay Interior Edges
Even after projecting all vertices onto the exact sphere, JIGSAW's multi-level `tetris` stitching and ODT smoothing (`optm_iter`) can leave a small number of **unconstrained** interior edges slightly past the strict spherical Delaunay threshold ($\angle_1 + \angle_2 > 180^\circ$, e.g., $112.0^\circ + 70.4^\circ = 182.3^\circ$ across a river bend chord). Across any non-Delaunay edge, the circumcenters of the two adjacent triangles cross past each other (an inverted Voronoi dual edge), producing tangled/self-intersecting polygons in `MpasMeshConverter.x`.

---

## 2. Conditioning Applied in `jigsaw_mesh_to_netcdf`

Both issues are resolved automatically in [`pyearthmesh/utility/mpas_tools/mpasmsh.py`](../../pyearthmesh/utility/mpas_tools/mpasmsh.py) when `on_sphere=True`, before circumcenters are computed and written to `mesh_triangles.nc`:

### 2.1 Exact Sphere Projection
Cell coordinates are copied (avoiding in-place mutation of `mesh.vert3["coord"]`) and radially projected onto `sphere_radius` (in meters):

```python
radii = np.sqrt(xCell_full**2 + yCell_full**2 + zCell_full**2)
valid_r = radii > 0.0
scale = np.where(valid_r, sphere_radius / np.where(valid_r, radii, 1.0), 1.0)
xCell_full *= scale
yCell_full *= scale
zCell_full *= scale
```

### 2.2 Vectorized Spherical Delaunay Edge-Flip (`enforce_spherical_delaunay`)
On the unit sphere, an interior edge $(a, b)$ shared by CCW outward triangles $(a, b, c)$ and $(b, a, d)$ violates the exact spherical Delaunay condition when $d$ lies strictly inside the spherical circumcircle of $(a, b, c)$:

$$(\mathbf{b} - \mathbf{a}) \times (\mathbf{c} - \mathbf{a}) \cdot (\mathbf{d} - \mathbf{a}) > \text{tol} \cdot \|(\mathbf{b} - \mathbf{a}) \times (\mathbf{c} - \mathbf{a})\|$$

`enforce_spherical_delaunay(mesh, max_passes=20, tol=1e-12)`:
- Evaluates all interior edges in vectorized NumPy (~0.6 s for 2.7M edges).
- Locks all constrained edges in `mesh.edge2` so river/coastline geometry constraints are never altered.
- Verifies that the candidate flipped diagonal $(c, d)$ does not already exist and that both new triangles $(a, d, c)$ and $(b, c, d)$ retain positive outward orientation.
- Preserves node positions, node/triangle counts, and original triangle winding convention.
- Is a no-op (`0` flips) when the triangulation is already strictly spherical Delaunay.

---

## 3. Related Mesh Workflow Improvements

### 3.1 Resolution-Driven `min_edge_length_*` Defaults
In [`MPASWorkflow.translate_frontend_to_backend`](../../pyearthmesh/config/workflows/mpas_workflow.py) and [`MeshCase._resolve_min_edge_length_meter`](../../pyearthmesh/classes/meshcase.py), all `min_edge_length_*` preprocessing thresholds default automatically from the YAML feature resolution in kilometers (`km * 1000.0` → meters) when omitted or `null`:
- `min_edge_length_river_network` ← `dResolution_river_network * 1000.0`
- `min_edge_length_coastline` ← `coastline_km` / `dResolution_coastline * 1000.0`
- `min_edge_length_watershed_boundary` ← `dResolution_watershed_boundary * 1000.0`
- `min_edge_length_lake_boundary` ← `dResolution_lake_boundary * 1000.0`

An explicit positive value in `preprocessing` overrides the default, and `0` (or `<= 0`) disables min-edge conditioning for that feature.

### 3.2 Domain-Scoped WKT Warning Logging
In [`create_mpas_mesh.py`](../../pyearthmesh/meshes/unstructured/mpas/create_mpas_mesh.py):
- Invalid-cell warnings and skip counts are filtered to cells inside the target domain (using a fast `pBoundary.GetEnvelope()` pre-check and a GEOS-safe convex-hull intersection test in regional mode, and latitude bounds in Arctic/Antarctic/Global modes).
- Skipped-cell warnings emit copy-pasteable WKT (`POLYGON ((...))`, `LINESTRING (...)`, or `POINT (...)`) for direct inspection in QGIS or other GIS viewers.

---

## 4. Benchmark Verification

Tested on a global JIGSAW mesh (`905,072` cells, `1,810,139` triangles, `91,813` constrained river edges) culled to land and clipped to the Mississippi River basin (`123,128` cells):

| Metric | Before | Edge-flip only | Sphere projection + Edge-flip |
|---|---:|---:|---:|
| Max radial drift from `6371.0 km` | 5,153.4 m | 5,153.4 m | **0.0 m** |
| Unconstrained non-Delaunay edges flipped | 0 | 172 (1.9 s) | **172 (1.9 s)** |
| `base_mesh.nc` incomplete cells (`areaCell < 0`) | 14 | 1 | **0 (PASS)** |
| `invert_mesh.nc` incomplete cells (global) | 12 | 5 | **1** |
| `invert_mesh.nc` cells with `nEdgesOnCell < 3` (global) | 11 | 5 | **1** |
| Mississippi basin skipped-cell warnings | 5 | 2 | **0** |

Unit tests covering these components:
- `tests/test_enforce_spherical_delaunay.py`
- `tests/test_create_mpas_mesh_logging.py`
- `tests/test_meshcase_preprocess.py`
