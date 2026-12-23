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
    _ogr_mod.Feature = MagicMock()
    _osgeo_mod.ogr = _ogr_mod
    sys.modules.setdefault("osgeo", _osgeo_mod)
    sys.modules.setdefault("osgeo.ogr", _ogr_mod)

import pyearthmesh.utility.coastline.create_coastline_buffer as coastline_mod


def _make_pyearth_modules(mock_ne, mock_remove):
    pyearth_mod = types.ModuleType("pyearth")
    toolbox_mod = types.ModuleType("pyearth.toolbox")
    data_mod = types.ModuleType("pyearth.toolbox.data")
    ocean_mod = types.ModuleType("pyearth.toolbox.data.ocean")
    mask_mod = types.ModuleType("pyearth.toolbox.data.ocean.define_land_ocean_mask")
    mask_mod.create_land_ocean_vector_mask_naturalearth = mock_ne

    mgmt_mod = types.ModuleType("pyearth.toolbox.management")
    vec_mod = types.ModuleType("pyearth.toolbox.management.vector")
    rem_mod = types.ModuleType("pyearth.toolbox.management.vector.remove_small_polygon")
    rem_mod.remove_small_polygon = mock_remove

    return {
        "pyearth": pyearth_mod,
        "pyearth.toolbox": toolbox_mod,
        "pyearth.toolbox.data": data_mod,
        "pyearth.toolbox.data.ocean": ocean_mod,
        "pyearth.toolbox.data.ocean.define_land_ocean_mask": mask_mod,
        "pyearth.toolbox.management": mgmt_mod,
        "pyearth.toolbox.management.vector": vec_mod,
        "pyearth.toolbox.management.vector.remove_small_polygon": rem_mod,
    }


def _make_pyearthbuffer_modules(mock_buffer):
    pkg_mod = types.ModuleType("pyearthbuffer")
    pkg_mod.gcsbuffer_file = mock_buffer
    return {
        "pyearthbuffer": pkg_mod,
    }


class TestCreateCoastlineBuffer(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_import_does_not_require_pyearthbuffer(self):
        with patch.dict(sys.modules, {"pyearthbuffer": None}):
            reloaded = importlib.reload(coastline_mod)
            self.assertTrue(hasattr(reloaded, "create_coastline_buffer"))

    def test_missing_pyearthbuffer_has_helpful_error(self):
        mock_ne = MagicMock()
        mock_remove = MagicMock()
        modules = _make_pyearth_modules(mock_ne, mock_remove)
        modules["pyearthbuffer"] = None

        output_file = str(self.workspace / "coastline_buffer.parquet")
        with patch.dict(sys.modules, modules):
            with self.assertRaises(ModuleNotFoundError) as ctx:
                coastline_mod.create_coastline_buffer(
                    dThreshold_area_island=1000.0,
                    dDistance_buffer_meter=5000.0,
                    sFilename_out=output_file,
                )
        self.assertIn("pyearthbuffer", str(ctx.exception))

    def test_create_coastline_buffer_without_extra_prep(self):
        mock_ne = MagicMock()
        mock_remove = MagicMock()
        mock_buffer = MagicMock(return_value=8)
        modules = {
            **_make_pyearth_modules(mock_ne, mock_remove),
            **_make_pyearthbuffer_modules(mock_buffer),
        }
        output_file = str(self.workspace / "coastline_buffer.parquet")

        with patch.dict(sys.modules, modules):
            result = coastline_mod.create_coastline_buffer(
                dThreshold_area_island=1000.0,
                dDistance_buffer_meter=5000.0,
                sFilename_out=output_file,
                iFlag_antarctic_in=1,
                sResolution_nature_earth_coastline_in="50m",
                iFlag_simplify_in=1,
                iFlag_simplify_coastline_in=0,
                dTolerance_simplify_in=0.005,
                iFlag_verbose_in=0,
            )

        self.assertEqual(result, 8)
        expected_ne = os.path.join(
            str(self.workspace), "land_ocean_mask_naturalearth.parquet"
        )
        expected_wo = os.path.join(
            str(self.workspace), "land_ocean_mask_wo_island.parquet"
        )
        mock_ne.assert_called_once_with(expected_ne, sResolution_coastal="50m")
        mock_remove.assert_called_once_with(expected_ne, expected_wo, 1000.0)
        mock_buffer.assert_called_once_with(
            expected_wo,
            output_file,
            5000.0,
            dissolve=True,
            min_area=1000.0,
            verbose=False,
        )

    def test_create_coastline_buffer_with_antarctic_filter_and_simplify(self):
        mock_ne = MagicMock()
        mock_remove = MagicMock()
        mock_buffer = MagicMock(return_value=5)
        modules = {
            **_make_pyearth_modules(mock_ne, mock_remove),
            **_make_pyearthbuffer_modules(mock_buffer),
        }
        output_file = str(self.workspace / "coastline_buffer.parquet")
        expected_wo = os.path.join(
            str(self.workspace), "land_ocean_mask_wo_island.parquet"
        )
        expected_prepared = os.path.join(
            str(self.workspace), "land_ocean_mask_prepared.parquet"
        )

        with patch.dict(sys.modules, modules), patch.object(
            coastline_mod, "simplify_vector_geometry", return_value=expected_prepared
        ) as mock_prepare:
            result = coastline_mod.create_coastline_buffer(
                dThreshold_area_island=1000.0,
                dDistance_buffer_meter=5000.0,
                sFilename_out=output_file,
                iFlag_antarctic_in=0,
                sResolution_nature_earth_coastline_in="110m",
                iFlag_simplify_in=1,
                iFlag_simplify_coastline_in=1,
                dTolerance_simplify_in=0.002,
                iFlag_verbose_in=1,
            )

        self.assertEqual(result, 5)
        mock_prepare.assert_called_once_with(
            expected_wo,
            expected_prepared,
            dTolerance=0.002,
            iFlag_antarctic=0,
            iFlag_simplify=1,
            verbose=True,
        )
        mock_buffer.assert_called_once_with(
            expected_prepared,
            output_file,
            5000.0,
            dissolve=True,
            min_area=1000.0,
            verbose=True,
        )

    def test_create_coastline_buffer_with_custom_land_vector(self):
        mock_ne = MagicMock()
        mock_remove = MagicMock()
        mock_buffer = MagicMock(return_value=3)
        modules = {
            **_make_pyearth_modules(mock_ne, mock_remove),
            **_make_pyearthbuffer_modules(mock_buffer),
        }
        custom_land = self.workspace / "custom_land.parquet"
        custom_land.write_text("placeholder")
        output_file = str(self.workspace / "coastline_buffer.parquet")
        expected_wo = os.path.join(
            str(self.workspace), "land_ocean_mask_wo_island.parquet"
        )

        with patch.dict(sys.modules, modules):
            result = coastline_mod.create_coastline_buffer(
                dThreshold_area_island=500.0,
                dDistance_buffer_meter=2000.0,
                sFilename_out=output_file,
                iFlag_antarctic_in=1,
                iFlag_simplify_in=0,
                sFilename_coastline_boundary_in=str(custom_land),
            )

        self.assertEqual(result, 3)
        mock_ne.assert_not_called()
        mock_remove.assert_called_once_with(str(custom_land), expected_wo, 500.0)
        mock_buffer.assert_called_once_with(
            expected_wo,
            output_file,
            2000.0,
            dissolve=False,
            min_area=500.0,
            verbose=False,
        )

    def test_create_coastline_buffer_missing_custom_land_vector_raises(self):
        mock_ne = MagicMock()
        mock_remove = MagicMock()
        mock_buffer = MagicMock()
        modules = {
            **_make_pyearth_modules(mock_ne, mock_remove),
            **_make_pyearthbuffer_modules(mock_buffer),
        }
        missing_land = str(self.workspace / "does_not_exist.parquet")
        output_file = str(self.workspace / "coastline_buffer.parquet")

        with patch.dict(sys.modules, modules):
            with self.assertRaises(FileNotFoundError):
                coastline_mod.create_coastline_buffer(
                    dThreshold_area_island=500.0,
                    dDistance_buffer_meter=2000.0,
                    sFilename_out=output_file,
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
            result = coastline_mod.preprocess_coastline_vector(
                sWorkspace_output=str(self.workspace),
                iFlag_antarctic_in=1,
                dThreshold_area_island=1000.0,
                iFlag_remove_internal_rings_in=1,
                iFlag_simplify_coastline_in=0,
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
