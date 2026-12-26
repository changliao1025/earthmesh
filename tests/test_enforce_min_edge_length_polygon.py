import unittest

try:
    from osgeo import ogr

    HAS_OGR = True
except ModuleNotFoundError:
    HAS_OGR = False

from pyearth.gis.geometry.calculate_distance_based_on_longitude_latitude import (
    calculate_distance_based_on_longitude_latitude,
)

from pyearthmesh.utility.geometry.enforce_min_edge_length_polygon import (
    enforce_min_edge_length_geometry,
)


def _make_polygon(exterior, holes=None):
    poly = ogr.Geometry(ogr.wkbPolygon)
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in exterior:
        ring.AddPoint_2D(x, y)
    if exterior[0] != exterior[-1]:
        ring.AddPoint_2D(exterior[0][0], exterior[0][1])
    poly.AddGeometry(ring)
    for hole in holes or []:
        hring = ogr.Geometry(ogr.wkbLinearRing)
        for x, y in hole:
            hring.AddPoint_2D(x, y)
        if hole[0] != hole[-1]:
            hring.AddPoint_2D(hole[0][0], hole[0][1])
        poly.AddGeometry(hring)
    return poly


def _ring_min_edge_m(ring):
    n = ring.GetPointCount()
    return min(
        float(
            calculate_distance_based_on_longitude_latitude(
                ring.GetX(i), ring.GetY(i), ring.GetX(i + 1), ring.GetY(i + 1)
            )
        )
        for i in range(n - 1)
    )


@unittest.skipUnless(HAS_OGR, "GDAL/OGR is required")
class TestEnforceMinEdgeLengthPolygon(unittest.TestCase):
    def test_invalid_distance_raises(self):
        poly = _make_polygon([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)])
        with self.assertRaises(ValueError):
            enforce_min_edge_length_geometry(poly, 0.0)
        with self.assertRaises(ValueError):
            enforce_min_edge_length_geometry(poly, -100.0)

    def test_removes_short_edges_on_dense_polygon(self):
        # 1 deg x 1 deg square with many closely spaced vertices along bottom edge (~1.1 km apart)
        bottom = [(i * 0.01, 0.0) for i in range(101)]
        coords = bottom + [(1.0, 1.0), (0.0, 1.0)]
        poly = _make_polygon(coords)

        out = enforce_min_edge_length_geometry(poly, dDistance_meter=10000.0)
        self.assertTrue(out.IsValid())
        ext = out.GetGeometryRef(0)
        self.assertLess(ext.GetPointCount(), poly.GetGeometryRef(0).GetPointCount())
        self.assertGreaterEqual(_ring_min_edge_m(ext), 10000.0)

    def test_small_triangle_never_collapses(self):
        # Tiny island (~110 m sides) with huge 50 km threshold
        poly = _make_polygon([(0.0, 0.0), (0.001, 0.0), (0.0005, 0.001)])
        out = enforce_min_edge_length_geometry(poly, dDistance_meter=50000.0)
        self.assertTrue(out.IsValid())
        self.assertEqual(out.GetGeometryRef(0).GetPointCount(), 4)

    def test_narrow_fjord_does_not_self_intersect(self):
        # C-shaped bay with a narrow peninsula jutting close to a short edge on the opposite side
        coords = [
            (0.0, 0.0),
            (1.0, 0.0),
            (1.0, 1.0),
            (0.0, 1.0),
            (0.0, 0.6),
            (0.8, 0.6),
            (0.8, 0.505),
            (0.805, 0.505),  # short edge (~550 m) right next to lower bank
            (0.805, 0.495),
            (0.8, 0.495),
            (0.8, 0.4),
            (0.0, 0.4),
        ]
        poly = _make_polygon(coords)
        self.assertTrue(poly.IsValid())

        out = enforce_min_edge_length_geometry(poly, dDistance_meter=20000.0)
        self.assertTrue(out.IsValid())

    def test_polygon_with_hole_preserves_validity(self):
        exterior = [
            (0.0, 0.0),
            (0.5, 0.0),
            (0.51, 0.2),  # inward dent close to hole
            (0.52, 0.0),
            (1.0, 0.0),
            (1.0, 1.0),
            (0.0, 1.0),
        ]
        hole = [
            (0.45, 0.25),
            (0.55, 0.25),
            (0.55, 0.75),
            (0.45, 0.75),
        ]
        poly = _make_polygon(exterior, holes=[hole])
        self.assertTrue(poly.IsValid())

        out = enforce_min_edge_length_geometry(poly, dDistance_meter=30000.0)
        self.assertTrue(out.IsValid())
        self.assertEqual(out.GetGeometryCount(), 2)

    def test_high_latitude_geodesic_meters(self):
        # At 75 deg N, 0.1 deg longitude is only ~2.88 km (whereas at equator it's ~11.1 km)
        top = [(i * 0.1, 75.0) for i in range(11)]
        coords = top + [(1.0, 76.0), (0.0, 76.0)]
        poly = _make_polygon(coords)

        out = enforce_min_edge_length_geometry(poly, dDistance_meter=5000.0)
        self.assertTrue(out.IsValid())
        ext = out.GetGeometryRef(0)
        self.assertLess(ext.GetPointCount(), poly.GetGeometryRef(0).GetPointCount())
        self.assertGreaterEqual(_ring_min_edge_m(ext), 5000.0)


if __name__ == "__main__":
    unittest.main()
