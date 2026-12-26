import logging
import math
import os
import tempfile
import unittest

import numpy as np
from osgeo import ogr

from pyearthmesh.meshes.unstructured.mpas.create_mpas_mesh import (
    _format_vertices_wkt,
    _validate_geometry,
    create_mpas_mesh,
)
from pyearthmesh.meshes.unstructured.mpas.create_mpas_mesh import logger as mpas_logger


def _write_synthetic_mpas_nc(sFilename_nc):
    import netCDF4 as nc

    # Cell 0: nVertex < 3 (only 2 vertices) at lon=-90.10, lat=72.10 (inside boundary)
    # Cell 1: self-intersecting bowtie polygon (4 vertices) at lon=-90.04, lat=72.31 (inside boundary)
    # Cell 2: valid square polygon (4 vertices) at lon=-90.50, lat=72.50 (inside boundary)
    # Cell 3: nVertex < 3 (only 1 vertex) at lon=10.00, lat=50.00 (outside boundary envelope)
    # Cell 4: self-intersecting bowtie (4 vertices) at lon=20.00, lat=40.00 (outside boundary envelope)
    lon_v_deg = np.array(
        [
            -90.12,
            -90.08,  # vertices 1..2 (cell 0)
            -90.05,
            -90.03,
            -90.05,
            -90.03,  # vertices 3..6 (cell 1 bowtie)
            -90.60,
            -90.40,
            -90.40,
            -90.60,  # vertices 7..10 (cell 2 valid)
            10.01,  # vertex 11 (cell 3 outside)
            19.95,
            20.05,
            19.95,
            20.05,  # vertices 12..15 (cell 4 outside bowtie)
        ],
        dtype=float,
    )
    lat_v_deg = np.array(
        [
            72.09,
            72.11,  # vertices 1..2
            72.30,
            72.32,
            72.32,
            72.30,  # vertices 3..6 (bowtie)
            72.45,
            72.45,
            72.55,
            72.55,  # vertices 7..10 (square)
            50.01,  # vertex 11 (cell 3 outside)
            39.95,
            40.05,
            40.05,
            39.95,  # vertices 12..15 (cell 4 outside bowtie)
        ],
        dtype=float,
    )

    lon_c_deg = np.array([-90.10, -90.04, -90.50, 10.00, 20.00], dtype=float)
    lat_c_deg = np.array([72.10, 72.31, 72.50, 50.00, 40.00], dtype=float)

    # Convert to [0, 360) radians as MPAS NetCDF stores longitudes in [0, 2*pi)
    lon_v_rad = np.deg2rad(lon_v_deg % 360.0)
    lat_v_rad = np.deg2rad(lat_v_deg)
    lon_c_rad = np.deg2rad(lon_c_deg % 360.0)
    lat_c_rad = np.deg2rad(lat_c_deg)

    ds = nc.Dataset(sFilename_nc, "w")
    try:
        ds.createDimension("nCells", 5)
        ds.createDimension("nVertices", len(lon_v_deg))
        ds.createDimension("nEdges", 15)
        ds.createDimension("maxEdges", 4)
        ds.createDimension("TWO", 2)

        v = ds.createVariable("lonVertex", "f8", ("nVertices",))
        v[:] = lon_v_rad
        v = ds.createVariable("latVertex", "f8", ("nVertices",))
        v[:] = lat_v_rad

        v = ds.createVariable("lonCell", "f8", ("nCells",))
        v[:] = lon_c_rad
        v = ds.createVariable("latCell", "f8", ("nCells",))
        v[:] = lat_c_rad

        v = ds.createVariable("indexToCellID", "i4", ("nCells",))
        v[:] = [101, 102, 103, 104, 105]
        v = ds.createVariable("indexToEdgeID", "i4", ("nEdges",))
        v[:] = np.arange(1, 16)
        v = ds.createVariable("indexToVertexID", "i4", ("nVertices",))
        v[:] = np.arange(1, len(lon_v_deg) + 1)

        v = ds.createVariable("verticesOnCell", "i4", ("nCells", "maxEdges"))
        v[:] = [
            [1, 2, 0, 0],
            [3, 4, 5, 6],
            [7, 8, 9, 10],
            [11, 0, 0, 0],
            [12, 13, 14, 15],
        ]

        v = ds.createVariable("edgesOnCell", "i4", ("nCells", "maxEdges"))
        v[:] = [
            [1, 2, 0, 0],
            [3, 4, 5, 6],
            [7, 8, 9, 10],
            [11, 0, 0, 0],
            [12, 13, 14, 15],
        ]

        v = ds.createVariable("cellsOnCell", "i4", ("nCells", "maxEdges"))
        v[:] = np.zeros((5, 4), dtype=int)

        v = ds.createVariable("cellsOnEdge", "i4", ("nEdges", "TWO"))
        v[:] = np.zeros((15, 2), dtype=int)

        v = ds.createVariable("verticesOnEdge", "i4", ("nEdges", "TWO"))
        v[:] = [
            [1, 2],
            [2, 1],
            [3, 4],
            [4, 5],
            [5, 6],
            [6, 3],
            [7, 8],
            [8, 9],
            [9, 10],
            [10, 7],
            [11, 11],
            [12, 13],
            [13, 14],
            [14, 15],
            [15, 12],
        ]

        v = ds.createVariable("areaCell", "f8", ("nCells",))
        v[:] = [1.0e6, 1.0e6, 1.0e6, 1.0e6, 1.0e6]

        v = ds.createVariable("dcEdge", "f8", ("nEdges",))
        v[:] = np.full(15, 1000.0)
    finally:
        ds.close()


class TestCreateMpasMeshLogging(unittest.TestCase):
    def test_validate_geometry_captures_self_intersection(self):
        bowtie = ogr.CreateGeometryFromWkt(
            "POLYGON ((-90.05 72.30, -90.03 72.32, -90.05 72.32, -90.03 72.30, -90.05 72.30))"
        )
        bValid, sReason = _validate_geometry(bowtie)
        self.assertFalse(bValid)
        self.assertIn("Self-intersection", sReason)

        square = ogr.CreateGeometryFromWkt(
            "POLYGON ((-90.60 72.45, -90.40 72.45, -90.40 72.55, -90.60 72.55, -90.60 72.45))"
        )
        bValid_sq, _ = _validate_geometry(square)
        self.assertTrue(bValid_sq)

    def test_warnings_include_lon_lat_reason_and_save_to_log_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            sNc = os.path.join(tmpdir, "synthetic_mpas.nc")
            sOut = os.path.join(tmpdir, "mpas_out.geojson")
            sExpected_log = os.path.join(tmpdir, "mpas_out.log")
            _write_synthetic_mpas_nc(sNc)

            nHandlers_before = len(mpas_logger.handlers)
            boundary_wkt = (
                "POLYGON ((-91.0 72.0, -89.0 72.0, -89.0 73.0, -91.0 73.0, -91.0 72.0))"
            )
            aCells = create_mpas_mesh(
                sOut,
                iFlag_global_in=0,
                iFlag_save_mesh_in=1,
                pBoundary_in=boundary_wkt,
                sFilename_mpas_mesh_netcdf_in=sNc,
            )

            self.assertEqual(len(mpas_logger.handlers), nHandlers_before)
            self.assertEqual(len(aCells), 1)
            self.assertEqual(aCells[0].lCellID, 103)

            self.assertTrue(os.path.exists(sExpected_log))
            with open(sExpected_log, encoding="utf-8") as fh:
                sLog = fh.read()

            self.assertIn("lCellID=101", sLog)
            self.assertIn("lon=-90.100000", sLog)
            self.assertIn("lat=72.100000", sLog)
            self.assertIn("nVertex < 3", sLog)
            self.assertIn(
                "wkt=LINESTRING (-90.120000 72.090000, -90.080000 72.110000)", sLog
            )

            self.assertIn("lCellID=102", sLog)
            self.assertIn("lon=-90.040000", sLog)
            self.assertIn("lat=72.310000", sLog)
            self.assertIn("invalid polygon", sLog)
            self.assertIn("Self-intersection", sLog)
            self.assertIn(
                "wkt=POLYGON ((-90.050000 72.300000, -90.030000 72.320000, "
                "-90.050000 72.320000, -90.030000 72.300000, -90.050000 72.300000))",
                sLog,
            )

            self.assertIn("Skipped 2 invalid MPAS cell(s)", sLog)
            # Invalid cells outside pBoundary must not trigger warnings
            self.assertNotIn("lCellID=104", sLog)
            self.assertNotIn("lCellID=105", sLog)

    def test_format_vertices_wkt(self):
        self.assertEqual(
            _format_vertices_wkt([], []),
            "GEOMETRYCOLLECTION EMPTY",
        )
        self.assertEqual(
            _format_vertices_wkt([-90.1], [72.2]),
            "POINT (-90.100000 72.200000)",
        )
        self.assertEqual(
            _format_vertices_wkt([-90.1, -90.2], [72.2, 72.3]),
            "LINESTRING (-90.100000 72.200000, -90.200000 72.300000)",
        )
        wkt_poly = _format_vertices_wkt([-90.1, -90.2, -90.3], [72.2, 72.3, 72.1])
        self.assertEqual(
            wkt_poly,
            "POLYGON ((-90.100000 72.200000, -90.200000 72.300000, "
            "-90.300000 72.100000, -90.100000 72.200000))",
        )
        self.assertIsNotNone(ogr.CreateGeometryFromWkt(wkt_poly))


if __name__ == "__main__":
    unittest.main()
