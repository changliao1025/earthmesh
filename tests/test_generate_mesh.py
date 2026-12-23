import tempfile
import unittest
from pathlib import Path

from pyearthmesh.meshes.generate_mesh import (
    check_mesh_parameters,
    determine_mesh_boundary,
    generate_mesh,
    resolve_mesh_type,
)


class TestGenerateMesh(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_determine_mesh_boundary_wkt(self):
        explicit = "POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))"
        wkt, extent = determine_mesh_boundary(pBoundary_wkt=explicit)
        self.assertEqual(wkt, explicit)
        self.assertIsNone(extent)

    def test_determine_mesh_boundary_bbox(self):
        wkt, extent = determine_mesh_boundary(
            dLongitude_left=10.0,
            dLongitude_right=20.0,
            dLatitude_bot=30.0,
            dLatitude_top=40.0,
            iFlag_global=0,
        )
        self.assertIsNotNone(wkt)
        self.assertTrue(wkt.startswith("POLYGON"))
        self.assertEqual(extent, (10.0, 20.0, 30.0, 40.0))

    def test_determine_mesh_boundary_global(self):
        wkt, extent = determine_mesh_boundary(iFlag_global=1)
        self.assertIsNone(wkt)
        self.assertIsNone(extent)

    def test_generate_latlon_mesh_from_bbox(self):
        mesh_file = str(self.workspace / "latlon.geojson")
        cells = generate_mesh(
            sMesh_type="latlon",
            sFilename_mesh=mesh_file,
            dLongitude_left=100.0,
            dLongitude_right=102.0,
            dLatitude_bot=30.0,
            dLatitude_top=32.0,
            dResolution_degree=1.0,
            iFlag_global=0,
        )
        self.assertIsInstance(cells, list)
        self.assertEqual(len(cells), 4)  # 2x2 grid
        self.assertTrue(Path(mesh_file).is_file())

    def test_generate_mesh_from_case_object(self):
        class DummyCase:
            iMesh_type = 3  # latlon
            sMesh_type = "latlon"
            sFilename_mesh = str(self.workspace / "case_latlon.geojson")
            dLongitude_left = 100.0
            dLongitude_right = 101.0
            dLatitude_bot = 30.0
            dLatitude_top = 31.0
            dLatitude_mean = 30.5
            dLongitude_mean = 100.5
            dResolution_degree = 0.5
            dResolution_meter = None
            iFlag_global = 0
            iFlag_save_mesh = 1
            iFlag_mesh_boundary = 0
            iFlag_rotation = 0

        case = DummyCase()
        cells = generate_mesh(case)
        self.assertIsInstance(cells, list)
        self.assertEqual(len(cells), 4)
        self.assertTrue(Path(case.sFilename_mesh).is_file())

    def test_check_mesh_parameters_global_valid(self):
        result = check_mesh_parameters(
            {
                "sMesh_type": "mpas",
                "iFlag_global": 1,
                "iFlag_mesh_boundary": 0,
                "iFlag_land_ocean_mask": 0,
            }
        )
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["warnings"], [])

    def test_check_mesh_parameters_missing_mesh_boundary(self):
        missing = str(self.workspace / "missing_boundary.geojson")
        cfg = {
            "sMesh_type": "mpas",
            "iFlag_global": 0,
            "iFlag_mesh_boundary": 1,
            "sFilename_mesh_boundary": missing,
        }
        result = check_mesh_parameters(cfg)
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("mesh boundary file does not exist", result["errors"][0])
        with self.assertRaises(ValueError):
            check_mesh_parameters(cfg, strict=True)

    def test_check_mesh_parameters_missing_coastline_no_fallback(self):
        mesh_bnd = self.workspace / "mesh_boundary.geojson"
        mesh_bnd.write_text("{}")
        missing_coast = str(self.workspace / "missing_coast.geojson")
        cfg = {
            "sMesh_type": "mpas",
            "iFlag_global": 0,
            "iFlag_mesh_boundary": 1,
            "sFilename_mesh_boundary": str(mesh_bnd),
            "iFlag_land_ocean_mask": 1,
            "iFlag_preprocess_coastline": 0,
            "sFilename_coastline_boundary": missing_coast,
        }
        result = check_mesh_parameters(cfg)
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("iFlag_preprocess_coastline=1", result["warnings"][0])
        self.assertEqual(cfg["iFlag_preprocess_coastline"], 1)
        self.assertEqual(cfg["sFilename_coastline_boundary"], missing_coast)

        # At generate_mesh() time (expect_coastline_file=True), missing file is still an error
        result_strict = check_mesh_parameters(cfg, expect_coastline_file=True)
        self.assertEqual(len(result_strict["errors"]), 1)
        self.assertIn(
            "land ocean mask coastal boundary file", result_strict["errors"][0]
        )

    def test_check_mesh_parameters_coastline_pending_preprocessing(self):
        cfg = {
            "sMesh_type": "mpas",
            "iFlag_global": 1,
            "iFlag_land_ocean_mask": 1,
            "iFlag_preprocess_coastline": 1,
            "sFilename_coastline_boundary": None,
        }
        result = check_mesh_parameters(cfg)
        self.assertEqual(result["errors"], [])

        # Explicit expect_coastline_file=True enforces existence anyway
        result_strict = check_mesh_parameters(cfg, expect_coastline_file=True)
        self.assertEqual(len(result_strict["errors"]), 1)

        # Missing sFilename_coastline_boundary warns and falls back to Natural Earth download
        missing_coast = str(self.workspace / "missing_coast.geojson")
        cfg["sFilename_coastline_boundary"] = missing_coast
        result_missing = check_mesh_parameters(cfg)
        self.assertEqual(result_missing["errors"], [])
        self.assertEqual(len(result_missing["warnings"]), 1)
        self.assertIn("Natural Earth", result_missing["warnings"][0])

        # Missing naturalearth_land in aConfig_preprocessing is caught
        cfg["sFilename_coastline_boundary"] = None
        cfg["aConfig_preprocessing"] = {"naturalearth_land": missing_coast}
        result_ne = check_mesh_parameters(cfg)
        self.assertEqual(len(result_ne["errors"]), 1)
        self.assertIn("naturalearth_land file does not exist", result_ne["errors"][0])

    def test_check_mesh_parameters_structured_ignores_coastline(self):
        cfg = {
            "sMesh_type": "latlon",
            "iFlag_global": 1,
            "iFlag_land_ocean_mask": 1,
            "iFlag_preprocess_coastline": 0,
            "sFilename_coastline_boundary": None,
        }
        result = check_mesh_parameters(cfg, expect_coastline_file=True)
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("ignored during latlon mesh generation", result["warnings"][0])
        self.assertEqual(cfg["iFlag_preprocess_coastline"], 0)

    def test_check_mesh_parameters_infers_land_ocean_mask(self):
        coast = self.workspace / "coast.geojson"
        coast.write_text("{}")

        cfg_with_file = {
            "sMesh_type": "mpas",
            "iFlag_global": 1,
            "iFlag_land_ocean_mask": None,
            "sFilename_coastline_boundary": str(coast),
        }
        result_on = check_mesh_parameters(cfg_with_file)
        self.assertEqual(result_on["errors"], [])
        self.assertEqual(cfg_with_file["iFlag_land_ocean_mask"], 1)

        cfg_without_file = {
            "sMesh_type": "mpas",
            "iFlag_global": 1,
            "iFlag_land_ocean_mask": None,
            "sFilename_coastline_boundary": str(self.workspace / "missing.geojson"),
        }
        result_off = check_mesh_parameters(cfg_without_file)
        self.assertEqual(result_off["errors"], [])
        self.assertEqual(cfg_without_file["iFlag_land_ocean_mask"], 0)

    def test_resolve_mesh_type(self):
        self.assertEqual(resolve_mesh_type("mpas"), (4, "mpas"))
        self.assertEqual(resolve_mesh_type("tin"), (7, "tin"))
        self.assertEqual(resolve_mesh_type(3), (3, "latlon"))
        with self.assertRaises(ValueError):
            resolve_mesh_type("unknown_mesh")

    def test_check_mesh_parameters_derives_paths_and_jigsaw(self):
        cfg = {
            "sMesh_type": "dggrid",
            "iFlag_global": 1,
            "sWorkspace_output": str(self.workspace),
            "sFilename_mesh_netcdf": "legacy.nc",
            "iFlag_run_jigsaw": 1,
            "sFilename_river_network_vector": "rivers.geojson",
            "aConfig_jigsaw": {},
        }
        result = check_mesh_parameters(cfg)
        self.assertEqual(result["errors"], [])
        self.assertEqual(cfg["iMesh_type"], 5)
        self.assertEqual(cfg["iFlag_run_dggrid"], 1)
        self.assertEqual(cfg["sFilename_mpas_mesh_netcdf"], "legacy.nc")
        self.assertTrue(
            cfg["sFilename_mesh_boundary_geojson"].endswith("mesh_boundary.geojson")
        )
        self.assertTrue(
            cfg["sFilename_coastline_boundary_geojson"].endswith(
                "coastline_boundary.geojson"
            )
        )
        self.assertEqual(
            cfg["aConfig_jigsaw"]["sFilename_river_network_vector"], "rivers.geojson"
        )

    def test_check_mesh_parameters_reads_aConfig_mesh_fallback(self):
        class SlimCase:
            def __init__(self):
                self.sMesh_type = "mpas"
                self.iFlag_global = 1
                self.aConfig_mesh = {
                    "iFlag_save_mesh": 1,
                    "sFilename_mesh_netcdf": "from_cfg.nc",
                    "iFlag_run_jigsaw": 1,
                    "sFilename_river_network_vector": "rivers.geojson",
                }

        case = SlimCase()
        result = check_mesh_parameters(case)
        self.assertEqual(result["errors"], [])
        self.assertEqual(case.aConfig_mesh["sFilename_mpas_mesh_netcdf"], "from_cfg.nc")
        self.assertEqual(
            case.aConfig_mesh["aConfig_jigsaw"]["sFilename_river_network_vector"],
            "rivers.geojson",
        )
        self.assertFalse(hasattr(case, "sFilename_mpas_mesh_netcdf"))

    def test_check_mesh_parameters_jigsaw_and_mesh_type(self):
        result = check_mesh_parameters(
            {
                "sMesh_type": "not_a_mesh",
                "iFlag_global": 1,
                "iFlag_run_jigsaw": 1,
            }
        )
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("Unsupported mesh type", result["errors"][0])
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("aConfig_jigsaw", result["warnings"][0])


if __name__ == "__main__":
    unittest.main()
