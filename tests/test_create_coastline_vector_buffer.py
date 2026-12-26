import importlib
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

try:
    from osgeo import ogr as _real_ogr  # noqa: F401
except ModuleNotFoundError:
    _osgeo_mod = types.ModuleType("osgeo")
    _ogr_mod = types.ModuleType("osgeo.ogr")
    _ogr_mod.Open = MagicMock()
    _ogr_mod.GetDriverByName = MagicMock()
    _ogr_mod.Feature = MagicMock()
    _osgeo_mod.ogr = _ogr_mod
    sys.modules.setdefault("osgeo", _osgeo_mod)
    sys.modules.setdefault("osgeo.ogr", _ogr_mod)

import pyearthmesh.utility.coastline.create_coastline_vector_buffer as vector_buffer_mod
import pyearthmesh.utility.coastline.preprocess_coastline as preprocess_mod


def _make_pyearth_modules(mock_naturalearth, mock_remove_small):
    pyearth_mod = types.ModuleType("pyearth")
    toolbox_mod = types.ModuleType("pyearth.toolbox")

    data_mod = types.ModuleType("pyearth.toolbox.data")
    ocean_mod = types.ModuleType("pyearth.toolbox.data.ocean")
    define_mod = types.ModuleType("pyearth.toolbox.data.ocean.define_land_ocean_mask")
    define_mod.create_land_ocean_vector_mask_naturalearth = mock_naturalearth

    mgmt_mod = types.ModuleType("pyearth.toolbox.management")
    vec_mod = types.ModuleType("pyearth.toolbox.management.vector")
    rem_mod = types.ModuleType("pyearth.toolbox.management.vector.remove_small_polygon")
    rem_mod.remove_small_polygon = mock_remove_small

    return {
        "pyearth": pyearth_mod,
        "pyearth.toolbox": toolbox_mod,
        "pyearth.toolbox.data": data_mod,
        "pyearth.toolbox.data.ocean": ocean_mod,
        "pyearth.toolbox.data.ocean.define_land_ocean_mask": define_mod,
        "pyearth.toolbox.management": mgmt_mod,
        "pyearth.toolbox.management.vector": vec_mod,
        "pyearth.toolbox.management.vector.remove_small_polygon": rem_mod,
    }


def _make_pyearthbuffer_modules(mock_gcsbuffer_file):
    mod = types.ModuleType("pyearthbuffer")
    mod.gcsbuffer_file = mock_gcsbuffer_file
    return {"pyearthbuffer": mod}


class TestCreateCoastlineVectorBuffer(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_import_does_not_require_pyearthbuffer(self):
        with patch.dict(sys.modules, {"pyearthbuffer": None}):
            reloaded = importlib.reload(vector_buffer_mod)
            self.assertTrue(hasattr(reloaded, "create_coastline_vector_buffer"))

    def test_missing_pyearthbuffer_has_helpful_error(self):
        input_file = self.workspace / "coastline.parquet"
        input_file.write_text("placeholder", encoding="utf-8")
        output_file = str(self.workspace / "coastline_buffer.parquet")

        with patch.dict(sys.modules, {"pyearthbuffer": None}):
            with self.assertRaises(ModuleNotFoundError) as ctx:
                vector_buffer_mod.create_coastline_vector_buffer(
                    sFilename_vector_in=str(input_file),
                    sFilename_vector_out=output_file,
                    dDistance_buffer_meter=5000.0,
                )
        self.assertIn("pyearthbuffer", str(ctx.exception))

    def test_create_coastline_vector_buffer_calls_gcsbuffer_file(self):
        mock_buffer = MagicMock(return_value=7)
        input_file = self.workspace / "coastline_preprocessed.parquet"
        input_file.write_text("placeholder", encoding="utf-8")
        output_file = str(self.workspace / "nested" / "coastline_buffer.parquet")

        with patch.dict(sys.modules, _make_pyearthbuffer_modules(mock_buffer)):
            result = vector_buffer_mod.create_coastline_vector_buffer(
                sFilename_vector_in=str(input_file),
                sFilename_vector_out=output_file,
                dDistance_buffer_meter=5000.0,
                iFlag_simplify_in=1,
                dThreshold_area_island=1000.0,
                iFlag_verbose_in=1,
            )

        self.assertEqual(result, 7)
        mock_buffer.assert_called_once_with(
            str(input_file),
            output_file,
            5000.0,
            dissolve=True,
            min_area=1000.0,
            verbose=True,
        )

    def test_create_coastline_vector_buffer_missing_input_raises(self):
        mock_buffer = MagicMock()
        missing_input = str(self.workspace / "does_not_exist.parquet")
        output_file = str(self.workspace / "coastline_buffer.parquet")

        with patch.dict(sys.modules, _make_pyearthbuffer_modules(mock_buffer)):
            with self.assertRaises(FileNotFoundError):
                vector_buffer_mod.create_coastline_vector_buffer(
                    sFilename_vector_in=missing_input,
                    sFilename_vector_out=output_file,
                    dDistance_buffer_meter=2000.0,
                )
        mock_buffer.assert_not_called()

    def test_preprocess_coastline_vector_naturalearth_and_min_edge(self):
        mock_ne = MagicMock()
        mock_remove = MagicMock()
        modules = _make_pyearth_modules(mock_ne, mock_remove)
        expected_ne = os.path.join(
            str(self.workspace), "land_ocean_mask_naturalearth.parquet"
        )
        expected_wo_antarctic = os.path.join(
            str(self.workspace), "land_ocean_mask_wo_antarctic.parquet"
        )
        expected_wo = os.path.join(
            str(self.workspace), "land_ocean_mask_wo_island.parquet"
        )
        expected_preprocessed = os.path.join(
            str(self.workspace), "land_ocean_mask_preprocessed.parquet"
        )

        with (
            patch.dict(sys.modules, modules),
            patch.object(
                preprocess_mod,
                "filter_antarctic_polygons",
                return_value=expected_wo_antarctic,
            ) as mock_filter_ant,
            patch(
                "pyearthmesh.utility.geometry.enforce_min_edge_length_polygon.enforce_min_edge_length_polygon",
                return_value=expected_preprocessed,
            ) as mock_enforce,
        ):
            result = preprocess_mod.preprocess_coastline_vector(
                sWorkspace_output=str(self.workspace),
                sResolution_nature_earth_coastline_in="110m",
                iFlag_antarctic_in=0,
                dThreshold_area_island=1000.0,
                dMin_edge_length_meter=2000.0,
                iFlag_verbose_in=1,
            )

        self.assertEqual(result, expected_preprocessed)
        mock_ne.assert_called_once_with(expected_ne, sResolution_coastal="110m")
        mock_filter_ant.assert_called_once_with(expected_ne, expected_wo_antarctic)
        # Antarctica is filtered BEFORE remove_small_polygon
        mock_remove.assert_called_once_with(expected_wo_antarctic, expected_wo, 1000.0)
        mock_enforce.assert_called_once_with(
            expected_wo,
            expected_preprocessed,
            2000.0,
            verbose=True,
        )

    def test_preprocess_coastline_vector_with_custom_land_vector(self):
        mock_ne = MagicMock()
        mock_remove = MagicMock()
        modules = _make_pyearth_modules(mock_ne, mock_remove)
        custom_land = self.workspace / "custom_land.parquet"
        custom_land.write_text("placeholder", encoding="utf-8")
        expected_wo = os.path.join(
            str(self.workspace), "land_ocean_mask_wo_island.parquet"
        )

        with patch.dict(sys.modules, modules):
            result = preprocess_mod.preprocess_coastline_vector(
                sWorkspace_output=str(self.workspace),
                sFilename_coastline_boundary_in=str(custom_land),
                iFlag_antarctic_in=1,
                dThreshold_area_island=500.0,
            )

        self.assertEqual(result, expected_wo)
        mock_ne.assert_not_called()
        mock_remove.assert_called_once_with(str(custom_land), expected_wo, 500.0)

    def test_preprocess_coastline_vector_missing_custom_land_vector_raises(self):
        mock_ne = MagicMock()
        mock_remove = MagicMock()
        modules = _make_pyearth_modules(mock_ne, mock_remove)
        missing_land = str(self.workspace / "does_not_exist.parquet")

        with patch.dict(sys.modules, modules):
            with self.assertRaises(FileNotFoundError):
                preprocess_mod.preprocess_coastline_vector(
                    sWorkspace_output=str(self.workspace),
                    sFilename_coastline_boundary_in=missing_land,
                )

    def test_preprocess_coastline_vector_with_internal_ring_removal(self):
        mock_ne = MagicMock()
        mock_remove = MagicMock()
        mock_remove_rings = MagicMock()
        modules = _make_pyearth_modules(mock_ne, mock_remove)
        rem_rings_mod = types.ModuleType(
            "pyearth.toolbox.management.vector.remove_internal_polygon"
        )
        rem_rings_mod.remove_internal_polygon = mock_remove_rings
        modules["pyearth.toolbox.management.vector.remove_internal_polygon"] = (
            rem_rings_mod
        )

        with patch.dict(sys.modules, modules):
            result = preprocess_mod.preprocess_coastline_vector(
                sWorkspace_output=str(self.workspace),
                iFlag_antarctic_in=1,
                dThreshold_area_island=1000.0,
                iFlag_remove_internal_rings_in=1,
            )

        expected_ne = os.path.join(
            str(self.workspace), "land_ocean_mask_naturalearth.parquet"
        )
        expected_wo = os.path.join(
            str(self.workspace), "land_ocean_mask_wo_island.parquet"
        )
        expected_rings = os.path.join(
            str(self.workspace), "land_ocean_mask_wo_internal_ring.parquet"
        )
        self.assertEqual(result, expected_rings)
        mock_ne.assert_called_once_with(expected_ne, sResolution_coastal="110m")
        mock_remove.assert_called_once_with(expected_ne, expected_wo, 1000.0)
        mock_remove_rings.assert_called_once_with(expected_wo, expected_rings)


if __name__ == "__main__":
    unittest.main()
