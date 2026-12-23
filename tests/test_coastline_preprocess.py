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
    _ogr_mod.wkbPolygon = 3
    _osgeo_mod.ogr = _ogr_mod
    sys.modules.setdefault("osgeo", _osgeo_mod)
    sys.modules.setdefault("osgeo.ogr", _ogr_mod)

from pyearthmesh.utility.coastline.preprocess import (
    preprocess_coastline_and_land_ocean_mask,
)


def _make_pyearth_modules():
    pyearth_mod = types.ModuleType("pyearth")
    toolbox_mod = types.ModuleType("pyearth.toolbox")

    conv_pkg = types.ModuleType("pyearth.toolbox.conversion")
    conv_mod = types.ModuleType(
        "pyearth.toolbox.conversion.convert_vector_to_global_raster"
    )
    conv_mod.convert_vector_to_global_raster = MagicMock()

    mgmt_mod = types.ModuleType("pyearth.toolbox.management")
    vec_mod = types.ModuleType("pyearth.toolbox.management.vector")
    merge_mod = types.ModuleType("pyearth.toolbox.management.vector.merge_features")
    merge_mod.merge_features = MagicMock()

    fields_mod = types.ModuleType("pyearth.toolbox.management.vector.fields")
    fields_mod.get_field_and_value = MagicMock(return_value=(["region"], ["test"]))
    fields_mod.add_field_to_vector_file = MagicMock()

    return {
        "pyearth": pyearth_mod,
        "pyearth.toolbox": toolbox_mod,
        "pyearth.toolbox.conversion": conv_pkg,
        "pyearth.toolbox.conversion.convert_vector_to_global_raster": conv_mod,
        "pyearth.toolbox.management": mgmt_mod,
        "pyearth.toolbox.management.vector": vec_mod,
        "pyearth.toolbox.management.vector.merge_features": merge_mod,
        "pyearth.toolbox.management.vector.fields": fields_mod,
    }


class TestCoastlinePreprocess(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_preprocess_with_river_reconciliation_and_region_tagging(self):
        modules = _make_pyearth_modules()
        river_file = self.workspace / "rivers.geojson"
        river_file.write_text("{}", encoding="utf-8")
        region_file = self.workspace / "region.geojson"
        region_file.write_text("{}", encoding="utf-8")
        prepared_file = self.workspace / "prepared.parquet"
        prepared_file.write_text("{}", encoding="utf-8")

        def _fake_merge(src, dst, iFlag_force=True):
            Path(dst).write_text("{}", encoding="utf-8")

        modules[
            "pyearth.toolbox.management.vector.merge_features"
        ].merge_features.side_effect = _fake_merge

        with (
            patch.dict(sys.modules, modules),
            patch(
                "pyearthmesh.utility.coastline.preprocess.preprocess_coastline_vector",
                return_value=str(prepared_file),
            ) as mock_prepare,
            patch(
                "pyearthmesh.utility.coastline.preprocess.extend_land_mask_to_rivers",
                return_value="updated.geojson",
            ) as mock_extend,
        ):
            result = preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                river_network_vectors=str(river_file),
                region_geometry=str(region_file),
            )

        mock_prepare.assert_called_once()
        mock_extend.assert_called_once()
        _, extend_kwargs = mock_extend.call_args
        self.assertEqual(extend_kwargs["aFilename_flowlines"], [str(river_file)])
        self.assertEqual(extend_kwargs["sFilename_vector_land"], str(prepared_file))

        modules[
            "pyearth.toolbox.management.vector.fields"
        ].add_field_to_vector_file.assert_called_once_with(
            result["coastline_vector"], ["region"], ["test"]
        )
        modules[
            "pyearth.toolbox.conversion.convert_vector_to_global_raster"
        ].convert_vector_to_global_raster.assert_not_called()

        self.assertTrue(
            result["coastline_vector"].endswith(
                "land_ocean_mask_wo_island_merged.geojson"
            )
        )
        self.assertEqual(result["coastline_raster"], "")
        self.assertEqual(result["nrow_space"], int(180.0 / (30.0 / 3600.0 * 10.0)))
        self.assertEqual(result["ncolumn_space"], int(360.0 / (30.0 / 3600.0 * 10.0)))

    def test_preprocess_reuses_existing_outputs(self):
        modules = _make_pyearth_modules()
        coast_dir = self.workspace / "coastline" / "1.0E+04_1.0E+11"
        coast_dir.mkdir(parents=True, exist_ok=True)
        merged = coast_dir / "land_ocean_mask_wo_island_merged.geojson"
        merged.write_text("{}", encoding="utf-8")

        with (
            patch.dict(sys.modules, modules),
            patch(
                "pyearthmesh.utility.coastline.preprocess.preprocess_coastline_vector"
            ) as mock_prepare,
        ):
            result = preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                island_area_multiplier=10.0,
            )

        mock_prepare.assert_not_called()
        self.assertEqual(result["coastline_vector"], str(merged))
        self.assertEqual(result["coastline_raster"], "")

    def test_preprocess_without_rivers_skips_extend(self):
        modules = _make_pyearth_modules()
        prepared_file = self.workspace / "prepared.parquet"
        prepared_file.write_text("{}", encoding="utf-8")

        with (
            patch.dict(sys.modules, modules),
            patch(
                "pyearthmesh.utility.coastline.preprocess.preprocess_coastline_vector",
                return_value=str(prepared_file),
            ),
            patch(
                "pyearthmesh.utility.coastline.preprocess.extend_land_mask_to_rivers"
            ) as mock_extend,
        ):
            preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
            )

        mock_extend.assert_not_called()
        modules[
            "pyearth.toolbox.management.vector.merge_features"
        ].merge_features.assert_called_once()


if __name__ == "__main__":
    unittest.main()
