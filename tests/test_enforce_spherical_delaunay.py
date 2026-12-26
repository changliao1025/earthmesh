import os
import tempfile
import unittest

import netCDF4 as nc
import numpy as np
from jigsawpy import jigsaw_msh_t

from pyearthmesh.utility.mpas_tools.mpasmsh import (
    enforce_spherical_delaunay,
    jigsaw_mesh_to_netcdf,
)


def _lonlat_to_xyz(lon_deg, lat_deg, radius=6371.0):
    lon = np.deg2rad(lon_deg)
    lat = np.deg2rad(lat_deg)
    return np.array(
        [
            radius * np.cos(lat) * np.cos(lon),
            radius * np.cos(lat) * np.sin(lon),
            radius * np.sin(lat),
        ],
        dtype=np.float64,
    )


def _make_non_delaunay_quad_mesh(constrained_diag=False, radial_offset_km=0.0):
    """Build a 4-node, 2-triangle spherical quad split along the LONG diagonal."""
    # Narrow diamond: A (west), B (east) are far apart; C (north), D (south) are close.
    # Splitting along long diagonal (A, B) gives two obtuse triangles (non-Delaunay).
    pts = np.vstack(
        [
            _lonlat_to_xyz(-0.5, 0.0, 6371.0),  # 0: A
            _lonlat_to_xyz(+0.5, 0.0, 6371.0),  # 1: B
            _lonlat_to_xyz(0.0, +0.15, 6371.0 - radial_offset_km),  # 2: C
            _lonlat_to_xyz(0.0, -0.15, 6371.0),  # 3: D
        ]
    )

    mesh = jigsaw_msh_t()
    mesh.vert3 = np.zeros(4, dtype=mesh.VERT3_t)
    mesh.vert3["coord"] = pts
    mesh.vert3["IDtag"] = [0, 0, 0, 0]

    # Two CCW outward triangles sharing long diagonal (0, 1): (0, 1, 2) and (1, 0, 3)
    mesh.tria3 = np.zeros(2, dtype=mesh.TRIA3_t)
    mesh.tria3["index"] = np.array([[0, 1, 2], [1, 0, 3]], dtype=np.int32)
    mesh.tria3["IDtag"] = [0, 0]

    if constrained_diag:
        mesh.edge2 = np.zeros(1, dtype=mesh.EDGE2_t)
        mesh.edge2["index"] = np.array([[0, 1]], dtype=np.int32)
        mesh.edge2["IDtag"] = [1]

    return mesh


class TestEnforceSphericalDelaunay(unittest.TestCase):
    def test_flips_unconstrained_non_delaunay_edge(self):
        mesh = _make_non_delaunay_quad_mesh(constrained_diag=False)
        n_flips = enforce_spherical_delaunay(mesh)
        self.assertEqual(n_flips, 1)

        # Diagonal should now be (2, 3) instead of (0, 1)
        tris = mesh.tria3["index"]
        edges = set()
        for a, b, c in tris:
            for u, v in ((a, b), (b, c), (c, a)):
                edges.add((int(min(u, v)), int(max(u, v))))
        self.assertIn((2, 3), edges)
        self.assertNotIn((0, 1), edges)

        # Second pass should find 0 flips
        self.assertEqual(enforce_spherical_delaunay(mesh), 0)

    def test_preserves_constrained_edge(self):
        mesh = _make_non_delaunay_quad_mesh(constrained_diag=True)
        n_flips = enforce_spherical_delaunay(mesh)
        self.assertEqual(n_flips, 0)

    def test_jigsaw_mesh_to_netcdf_projects_onto_exact_sphere_and_flips(self):
        mesh = _make_non_delaunay_quad_mesh(
            constrained_diag=False, radial_offset_km=5.0
        )
        orig_coords = mesh.vert3["coord"].copy()
        sphere_radius_m = 6371.0e3

        with tempfile.TemporaryDirectory() as tmpdir:
            out_nc = os.path.join(tmpdir, "mesh_triangles.nc")
            jigsaw_mesh_to_netcdf(
                mesh=mesh,
                output_name=out_nc,
                on_sphere=True,
                sphere_radius=sphere_radius_m,
            )

            # Original vert3 coords must not be mutated in-place by km->m scaling
            np.testing.assert_allclose(mesh.vert3["coord"], orig_coords)

            with nc.Dataset(out_nc, "r") as ds:
                x = ds.variables["xCell"][:]
                y = ds.variables["yCell"][:]
                z = ds.variables["zCell"][:]
                radii = np.sqrt(x**2 + y**2 + z**2)
                np.testing.assert_allclose(radii, sphere_radius_m, rtol=0.0, atol=1e-6)

                # Constrained-free non-Delaunay diagonal (1, 2) (1-based) was flipped to (3, 4)
                cov = ds.variables["cellsOnVertex"][:]
                edges = set()
                for a, b, c in cov:
                    for u, v in ((a, b), (b, c), (c, a)):
                        edges.add((int(min(u, v)), int(max(u, v))))
                self.assertIn((3, 4), edges)
                self.assertNotIn((1, 2), edges)


if __name__ == "__main__":
    unittest.main()
