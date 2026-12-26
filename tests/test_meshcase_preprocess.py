import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from pyearthmesh.classes.meshcase import MeshCase


class TestMeshCasePreprocessDispatch(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_preprocess_dispatches_active_features_in_order(self):
        river_in = self.workspace / "rivers.geojson"
        river_in.write_text("{}", encoding="utf-8")
        watershed_in = self.workspace / "watershed.geojson"
        watershed_in.write_text("{}", encoding="utf-8")
        lake_in = self.workspace / "lake.geojson"
        lake_in.write_text("{}", encoding="utf-8")

        cfg = {
            "sWorkspace_output": str(self.workspace),
            "sMesh_type": "mpas",
            "iFlag_run_jigsaw": 1,
            "iFlag_land_ocean_mask": 1,
            "iFlag_preprocess_coastline": 1,
            "aConfig_jigsaw": {
                "iFlag_geom_river_network": True,
                "iFlag_spac_river_network": True,
                "sFilename_river_network_vector": str(river_in),
                "dResolution_river_network": 3.0,
                "iFlag_geom_watershed_boundary": True,
                "iFlag_spac_watershed_boundary": False,
                "sFilename_watershed_boundary_vector": str(watershed_in),
                "dResolution_watershed_boundary": 5.0,
                "iFlag_geom_lake_boundary": False,
                "iFlag_spac_lake_boundary": False,
                "sFilename_lake_boundary_vector": str(lake_in),
            },
            "aConfig_preprocessing": {
                "min_edge_length_river_network": 1500.0,
                "min_edge_length_coastline": 2000.0,
                "min_edge_length_watershed_boundary": 2500.0,
                "min_edge_length_lake_boundary": 1000.0,
            },
        }
        case = MeshCase(cfg)

        mock_graph = MagicMock()
        pyearthriver_mod = types.ModuleType("pyearthriver")
        classes_mod = types.ModuleType("pyearthriver.classes")
        rg_mod = types.ModuleType("pyearthriver.classes.rivergraph")
        rg_mod.pyrivergraph = MagicMock(return_value=mock_graph)
        formats_mod = types.ModuleType("pyearthriver.formats")
        rf_mod = types.ModuleType("pyearthriver.formats.load_flowline")
        rf_mod.read_flowline_from_vector = MagicMock(return_value=["fl1"])

        conv_pkg = types.ModuleType("pyearth.toolbox.conversion")
        conv_mod = types.ModuleType(
            "pyearth.toolbox.conversion.convert_vector_to_global_raster"
        )
        conv_mod.convert_vector_to_global_raster = MagicMock()

        modules = {
            "pyearthriver": pyearthriver_mod,
            "pyearthriver.classes": classes_mod,
            "pyearthriver.classes.rivergraph": rg_mod,
            "pyearthriver.formats": formats_mod,
            "pyearthriver.formats.load_flowline": rf_mod,
            "pyearth.toolbox.conversion": conv_pkg,
            "pyearth.toolbox.conversion.convert_vector_to_global_raster": conv_mod,
        }

        with (
            patch.dict(sys.modules, modules),
            patch.object(
                case,
                "preprocess_coastline",
                return_value={
                    "coastline_vector": "coast.geojson",
                    "coastline_raster": "",
                    "nrow_space": 10,
                    "ncolumn_space": 20,
                },
            ) as mock_coast,
            patch(
                "pyearthmesh.utility.geometry.enforce_min_edge_length_polygon.enforce_min_edge_length_polygon",
                side_effect=lambda src, dst, dist: dst,
            ) as mock_poly_min,
        ):
            result = case.preprocess(river_network_vector=[str(river_in)])

        # 1. River conditioned and rasterized (flag_spac=True)
        mock_graph.enforce_min_edge_length.assert_called_once_with(1500.0, mode="all")
        expected_river_out = os.path.join(
            str(self.workspace), "river_network", "rivers_conditioned.geojson"
        )
        self.assertEqual(
            case.config["aConfig_jigsaw"]["sFilename_river_network_vector"],
            expected_river_out,
        )
        conv_mod.convert_vector_to_global_raster.assert_called_once()

        # 2. Coastline received the conditioned river vector
        mock_coast.assert_called_once()
        self.assertEqual(
            mock_coast.call_args.kwargs["river_network_vector"],
            [expected_river_out],
        )

        # 3. Watershed conditioned (geom=True); Lake skipped (geom=False, spac=False)
        expected_ws_out = os.path.join(
            str(self.workspace), "watershed_boundary", "watershed_conditioned.geojson"
        )
        mock_poly_min.assert_called_once_with(
            str(watershed_in), expected_ws_out, 2500.0
        )
        self.assertIn("watershed_boundary", result)
        self.assertNotIn("lake_boundary", result)
        self.assertEqual(result["coastline_vector"], "coast.geojson")

    def test_preprocess_rasterizes_without_min_edge_length(self):
        river_in = self.workspace / "rivers.geojson"
        river_in.write_text("{}", encoding="utf-8")

        cfg = {
            "sWorkspace_output": str(self.workspace),
            "sMesh_type": "mpas",
            "iFlag_run_jigsaw": 1,
            "iFlag_land_ocean_mask": 0,
            "aConfig_jigsaw": {
                "iFlag_geom_river_network": True,
                "iFlag_spac_river_network": True,
                "sFilename_river_network_vector": str(river_in),
                "dResolution_river_network": 5.0,
            },
            # Explicit 0 disables min_edge_length conditioning
            "aConfig_preprocessing": {"min_edge_length_river_network": 0.0},
        }
        case = MeshCase(cfg)

        conv_pkg = types.ModuleType("pyearth.toolbox.conversion")
        conv_mod = types.ModuleType(
            "pyearth.toolbox.conversion.convert_vector_to_global_raster"
        )
        conv_mod.convert_vector_to_global_raster = MagicMock()
        modules = {
            "pyearth.toolbox.conversion": conv_pkg,
            "pyearth.toolbox.conversion.convert_vector_to_global_raster": conv_mod,
        }

        with patch.dict(sys.modules, modules):
            result = case.preprocess(river_network_vector=[str(river_in)])

        expected_tif = os.path.join(str(self.workspace), "river_network", "rivers.tif")
        expected_res = 30.0 / 3600.0 * 5.0
        conv_mod.convert_vector_to_global_raster.assert_called_once_with(
            str(river_in), expected_tif, expected_res, expected_res
        )
        self.assertEqual(
            case.config["aConfig_jigsaw"]["sFilename_river_network_raster"],
            expected_tif,
        )
        self.assertEqual(result["river_network"]["vectors"], [str(river_in)])

    def test_min_edge_length_defaults_from_resolution_km(self):
        from pyearthmesh.config.workflows.mpas_workflow import MPASWorkflow

        # 1. MeshCase resolves all 4 features from dResolution_* (km -> m) when None
        jigsaw_cfg = {
            "dResolution_river_network": 5.0,
            "dResolution_coastline": 10.0,
            "dResolution_watershed_boundary": 4.0,
            "dResolution_lake_boundary": 3.0,
        }
        self.assertEqual(
            MeshCase._resolve_min_edge_length_meter("river_network", {}, jigsaw_cfg),
            5000.0,
        )
        self.assertEqual(
            MeshCase._resolve_min_edge_length_meter("coastline", {}, jigsaw_cfg),
            10000.0,
        )
        self.assertEqual(
            MeshCase._resolve_min_edge_length_meter(
                "watershed_boundary", {}, jigsaw_cfg
            ),
            4000.0,
        )
        self.assertEqual(
            MeshCase._resolve_min_edge_length_meter("lake_boundary", {}, jigsaw_cfg),
            3000.0,
        )
        # Explicit positive override wins; explicit 0 disables
        self.assertEqual(
            MeshCase._resolve_min_edge_length_meter(
                "river_network", {"min_edge_length_river_network": 2500.0}, jigsaw_cfg
            ),
            2500.0,
        )
        self.assertIsNone(
            MeshCase._resolve_min_edge_length_meter(
                "river_network", {"min_edge_length_river_network": 0}, jigsaw_cfg
            )
        )

        # 2. MPASWorkflow.translate_frontend_to_backend populates aConfig_preprocessing
        compiled = MPASWorkflow.translate_frontend_to_backend(
            {
                "resolution": {
                    "river_network_km": 6.0,
                    "coastline_km": 12.0,
                    "watershed_boundary_km": 7.0,
                    "lake_boundary_km": 2.5,
                },
                "preprocessing": {"min_edge_length_coastline": 9000.0},
            },
            {},
        )
        prep = compiled["aConfig_preprocessing"]
        self.assertEqual(prep["min_edge_length_river_network"], 6000.0)
        self.assertEqual(prep["min_edge_length_coastline"], 9000.0)
        self.assertEqual(prep["min_edge_length_watershed_boundary"], 7000.0)
        self.assertEqual(prep["min_edge_length_lake_boundary"], 2500.0)

    def test_resolve_spac_grid_explicit_and_auto(self):
        # 1. Explicit ncolumn_space/nrow_space in aConfig_jigsaw is respected
        explicit_case = MeshCase(
            {
                "sWorkspace_output": str(self.workspace),
                "sMesh_type": "mpas",
                "iFlag_run_jigsaw": 1,
                "aConfig_jigsaw": {
                    "ncolumn_space": 3600,
                    "nrow_space": 1800,
                    "iFlag_spac_river_network": True,
                    "dResolution_river_network": 2.0,
                },
            }
        )
        ncol, nrow, res_deg = explicit_case.resolve_spac_grid()
        self.assertEqual((ncol, nrow), (3600, 1800))
        self.assertAlmostEqual(res_deg, 0.1)

        # 2. Auto-derived from finest active iFlag_spac_* feature when None
        auto_case = MeshCase(
            {
                "sWorkspace_output": str(self.workspace),
                "sMesh_type": "mpas",
                "iFlag_run_jigsaw": 1,
                "aConfig_jigsaw": {
                    "ncolumn_space": None,
                    "nrow_space": None,
                    "iFlag_spac_river_network": True,
                    "dResolution_river_network": 5.0,
                    "iFlag_spac_coastline": True,
                    "dResolution_coastline": 10.0,
                    "iFlag_spac_ocean": True,
                    "dResolution_ocean": 100.0,
                },
            }
        )
        ncol, nrow, res_deg = auto_case.resolve_spac_grid()
        self.assertEqual((ncol, nrow), (8640, 4320))
        self.assertAlmostEqual(res_deg, 360.0 / 8640.0)
        self.assertEqual(auto_case.config["aConfig_jigsaw"]["ncolumn_space"], 8640)
        self.assertEqual(auto_case.config["aConfig_jigsaw"]["nrow_space"], 4320)

    def test_compute_mask_exact_coarser_and_finer(self):
        import numpy as np

        from pyearthmesh.meshes.unstructured.jigsaw.run_jigsaw import compute_mask

        # Exact match
        src_exact = np.array([[1, 0], [0, 1]])
        m_exact = compute_mask(src_exact, 1, -180.0, 90.0, 180.0, -90.0, 2, 2)
        np.testing.assert_array_equal(m_exact, np.array([[True, False], [False, True]]))

        # Coarser source (2x4) -> finer target (4x8): must stay solid with no holes
        src_coarse = np.zeros((2, 4), dtype=int)
        src_coarse[0, 1] = 2
        m_up = compute_mask(src_coarse, 2, -180.0, 90.0, 90.0, -90.0, 8, 4)
        self.assertEqual(m_up.shape, (4, 8))
        self.assertEqual(int(m_up.sum()), 4)
        self.assertTrue(np.all(m_up[0:2, 2:4]))

        # Finer source (4x8) -> coarser target (2x4): thin pixel preserved via OR
        src_fine = np.zeros((4, 8), dtype=int)
        src_fine[1, 3] = 1
        m_down = compute_mask(src_fine, 1, -180.0, 90.0, 45.0, -45.0, 4, 2)
        self.assertEqual(m_down.shape, (2, 4))
        self.assertEqual(int(m_down.sum()), 1)
        self.assertTrue(m_down[0, 1])


if __name__ == "__main__":
    unittest.main()
