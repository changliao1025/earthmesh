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

from pyearthmesh.utility.coastline.preprocess_coastline import (
    preprocess_coastline_and_land_ocean_mask,
)


def _make_pyearth_modules():
    pyearth_mod = types.ModuleType("pyearth")
    toolbox_mod = types.ModuleType("pyearth.toolbox")

    analysis_pkg = types.ModuleType("pyearth.toolbox.analysis")
    image_pkg = types.ModuleType("pyearth.toolbox.analysis.image")
    raster_proc_mod = types.ModuleType("pyearth.toolbox.analysis.image.raster_process")
    raster_proc_mod.create_raster_buffer_zone = MagicMock()
    raster_proc_mod.fix_raster_antimeridian_issue = MagicMock()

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
        "pyearth.toolbox.analysis": analysis_pkg,
        "pyearth.toolbox.analysis.image": image_pkg,
        "pyearth.toolbox.analysis.image.raster_process": raster_proc_mod,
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
        preprocessed_file = self.workspace / "preprocessed.parquet"
        preprocessed_file.write_text("{}", encoding="utf-8")

        def _fake_merge(src, dst, iFlag_force=True):
            Path(dst).write_text("{}", encoding="utf-8")

        modules[
            "pyearth.toolbox.management.vector.merge_features"
        ].merge_features.side_effect = _fake_merge

        with (
            patch.dict(sys.modules, modules),
            patch(
                "pyearthmesh.utility.coastline.preprocess_coastline.preprocess_coastline_vector",
                return_value=str(preprocessed_file),
            ) as mock_preprocess,
            patch(
                "pyearthmesh.utility.coastline.preprocess_coastline.extend_land_mask_to_rivers",
                return_value="updated.geojson",
            ) as mock_extend,
        ):
            result = preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                river_network_vector=str(river_file),
                region_geometry=str(region_file),
            )

        mock_preprocess.assert_called_once()
        mock_extend.assert_called_once()
        _, extend_kwargs = mock_extend.call_args
        self.assertEqual(extend_kwargs["aFilename_flowlines"], [str(river_file)])
        self.assertEqual(extend_kwargs["sFilename_vector_land"], str(preprocessed_file))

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
        preprocessed_file = self.workspace / "preprocessed.parquet"
        preprocessed_file.write_text("{}", encoding="utf-8")

        def _fake_merge(src, dst, iFlag_force=True):
            Path(dst).write_text("{}", encoding="utf-8")

        modules[
            "pyearth.toolbox.management.vector.merge_features"
        ].merge_features.side_effect = _fake_merge

        with (
            patch.dict(sys.modules, modules),
            patch(
                "pyearthmesh.utility.coastline.preprocess_coastline.preprocess_coastline_vector",
                return_value=str(preprocessed_file),
            ) as mock_preprocess,
        ):
            first = preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                island_area_multiplier=10.0,
            )
            second = preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                island_area_multiplier=10.0,
            )

        mock_preprocess.assert_called_once()
        self.assertEqual(first["coastline_vector"], second["coastline_vector"])
        self.assertEqual(second["coastline_raster"], "")

    def test_preprocess_invalidates_cache_when_flags_change(self):
        modules = _make_pyearth_modules()
        preprocessed_file = self.workspace / "preprocessed.parquet"
        preprocessed_file.write_text("{}", encoding="utf-8")

        def _fake_merge(src, dst, iFlag_force=True):
            Path(dst).write_text("{}", encoding="utf-8")

        modules[
            "pyearth.toolbox.management.vector.merge_features"
        ].merge_features.side_effect = _fake_merge

        with (
            patch.dict(sys.modules, modules),
            patch(
                "pyearthmesh.utility.coastline.preprocess_coastline.preprocess_coastline_vector",
                return_value=str(preprocessed_file),
            ) as mock_preprocess,
        ):
            preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                naturalearth_resolution="110m",
                antarctic=False,
            )
            # Changing naturalearth_resolution or antarctic must invalidate cache
            preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                naturalearth_resolution="10m",
                antarctic=False,
            )
            preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                naturalearth_resolution="10m",
                antarctic=True,
            )

        self.assertEqual(mock_preprocess.call_count, 3)

    def test_preprocess_invalidates_cache_without_manifest(self):
        modules = _make_pyearth_modules()
        coast_dir = self.workspace / "coastline" / "1.0E+04_1.0E+11"
        coast_dir.mkdir(parents=True, exist_ok=True)
        merged = coast_dir / "land_ocean_mask_wo_island_merged.geojson"
        merged.write_text("{}", encoding="utf-8")
        preprocessed_file = self.workspace / "preprocessed.parquet"
        preprocessed_file.write_text("{}", encoding="utf-8")

        with (
            patch.dict(sys.modules, modules),
            patch(
                "pyearthmesh.utility.coastline.preprocess_coastline.preprocess_coastline_vector",
                return_value=str(preprocessed_file),
            ) as mock_preprocess,
        ):
            preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
            )

        mock_preprocess.assert_called_once()

    def test_preprocess_without_rivers_skips_extend(self):
        modules = _make_pyearth_modules()
        preprocessed_file = self.workspace / "preprocessed.parquet"
        preprocessed_file.write_text("{}", encoding="utf-8")

        with (
            patch.dict(sys.modules, modules),
            patch(
                "pyearthmesh.utility.coastline.preprocess_coastline.preprocess_coastline_vector",
                return_value=str(preprocessed_file),
            ),
            patch(
                "pyearthmesh.utility.coastline.preprocess_coastline.extend_land_mask_to_rivers"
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

    def test_preprocess_rasterize_with_buffer_and_antimeridian_fix(self):
        modules = _make_pyearth_modules()
        preprocessed_file = self.workspace / "preprocessed.parquet"
        preprocessed_file.write_text("{}", encoding="utf-8")

        with (
            patch.dict(sys.modules, modules),
            patch(
                "pyearthmesh.utility.coastline.preprocess_coastline.preprocess_coastline_vector",
                return_value=str(preprocessed_file),
            ),
        ):
            result = preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                rasterize=True,
                raster_buffer_pixel=2,
            )

        coast_dir = self.workspace / "coastline" / "1.0E+04_1.0E+11"
        expected_raw = str(coast_dir / "land_ocean_mask_wo_island.tif")
        expected_buf = str(coast_dir / "land_ocean_mask_wo_island_buffered.tif")
        expected_fixed = str(coast_dir / "land_ocean_mask_wo_island_buffered_fixed.tif")
        expected_res = 30.0 / 3600.0 * 10.0

        modules[
            "pyearth.toolbox.conversion.convert_vector_to_global_raster"
        ].convert_vector_to_global_raster.assert_called_once_with(
            result["coastline_vector"],
            expected_raw,
            expected_res,
            expected_res,
            iFlag_boundary_only_in=0,
            dFill_value_in=2,
        )
        raster_proc = modules["pyearth.toolbox.analysis.image.raster_process"]
        raster_proc.create_raster_buffer_zone.assert_called_once_with(
            expected_raw,
            expected_buf,
            1,
            2,
        )
        raster_proc.fix_raster_antimeridian_issue.assert_called_once_with(
            expected_buf,
            expected_fixed,
            1,
            2,
            2,
        )
        self.assertEqual(result["coastline_raster"], expected_fixed)

    def test_preprocess_rasterize_invalid_buffer_pixel_raises(self):
        modules = _make_pyearth_modules()

        with patch.dict(sys.modules, modules):
            with self.assertRaises(ValueError):
                preprocess_coastline_and_land_ocean_mask(
                    output_workspace=str(self.workspace),
                    ocean_km=100.0,
                    land_km=50.0,
                    coastline_km=10.0,
                    rasterize=True,
                    raster_buffer_pixel=0,
                )

    def test_preprocess_rasterize_reuses_existing_fixed_raster(self):
        modules = _make_pyearth_modules()
        preprocessed_file = self.workspace / "preprocessed.parquet"
        preprocessed_file.write_text("{}", encoding="utf-8")

        def _fake_merge(src, dst, iFlag_force=True):
            Path(dst).write_text("{}", encoding="utf-8")

        def _fake_rasterize(src, dst, *args, **kwargs):
            Path(dst).write_bytes(b"raw_tif")

        def _fake_fix(src, dst, *args, **kwargs):
            Path(dst).write_bytes(b"fixed_tif")

        modules[
            "pyearth.toolbox.management.vector.merge_features"
        ].merge_features.side_effect = _fake_merge
        modules[
            "pyearth.toolbox.conversion.convert_vector_to_global_raster"
        ].convert_vector_to_global_raster.side_effect = _fake_rasterize
        modules[
            "pyearth.toolbox.analysis.image.raster_process"
        ].fix_raster_antimeridian_issue.side_effect = _fake_fix

        with (
            patch.dict(sys.modules, modules),
            patch(
                "pyearthmesh.utility.coastline.preprocess_coastline.preprocess_coastline_vector",
                return_value=str(preprocessed_file),
            ) as mock_preprocess,
        ):
            # Stage 1: vector only (rasterize=False)
            vec_only = preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                rasterize=False,
            )
            # Stage 2: toggling rasterize=True reuses cached vector and rasterizes once
            first_raster = preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                rasterize=True,
                raster_buffer_pixel=1,
            )
            # Stage 3: identical rasterize=True call is a full cache hit
            second_raster = preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                rasterize=True,
                raster_buffer_pixel=1,
            )
            # Stage 4: changing raster_buffer_pixel reuses cached vector AND raw raster
            third_raster = preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                rasterize=True,
                raster_buffer_pixel=3,
            )

        mock_preprocess.assert_called_once()
        modules[
            "pyearth.toolbox.conversion.convert_vector_to_global_raster"
        ].convert_vector_to_global_raster.assert_called_once()
        self.assertEqual(
            modules[
                "pyearth.toolbox.analysis.image.raster_process"
            ].create_raster_buffer_zone.call_count,
            2,
        )
        self.assertEqual(vec_only["coastline_raster"], "")
        self.assertEqual(
            first_raster["coastline_raster"], second_raster["coastline_raster"]
        )
        self.assertEqual(
            second_raster["coastline_raster"], third_raster["coastline_raster"]
        )

    def test_preprocess_optional_vector_buffer_and_cleanup(self):
        modules = _make_pyearth_modules()
        pyearthbuffer_mod = types.ModuleType("pyearthbuffer")

        def _fake_gcsbuffer(
            src, dst, dist, dissolve=True, min_area=None, verbose=False
        ):
            Path(dst).write_text("{}", encoding="utf-8")
            return 1

        pyearthbuffer_mod.gcsbuffer_file = MagicMock(side_effect=_fake_gcsbuffer)
        modules["pyearthbuffer"] = pyearthbuffer_mod

        coast_dir = self.workspace / "coastline" / "1.0E+04_1.0E+11"
        coast_dir.mkdir(parents=True, exist_ok=True)
        intermediate_ne = coast_dir / "land_ocean_mask_naturalearth.parquet"
        intermediate_ne.write_text("{}", encoding="utf-8")
        intermediate_wo = coast_dir / "land_ocean_mask_wo_island.parquet"
        intermediate_wo.write_text("{}", encoding="utf-8")

        def _fake_merge(src, dst, iFlag_force=True):
            Path(dst).write_text("{}", encoding="utf-8")

        def _fake_rasterize(src, dst, *args, **kwargs):
            Path(dst).write_bytes(b"raw_tif")

        def _fake_buf_raster(src, dst, *args, **kwargs):
            Path(dst).write_bytes(b"buf_tif")

        def _fake_fix_raster(src, dst, *args, **kwargs):
            Path(dst).write_bytes(b"fixed_tif")

        modules[
            "pyearth.toolbox.management.vector.merge_features"
        ].merge_features.side_effect = _fake_merge
        modules[
            "pyearth.toolbox.conversion.convert_vector_to_global_raster"
        ].convert_vector_to_global_raster.side_effect = _fake_rasterize
        modules[
            "pyearth.toolbox.analysis.image.raster_process"
        ].create_raster_buffer_zone.side_effect = _fake_buf_raster
        modules[
            "pyearth.toolbox.analysis.image.raster_process"
        ].fix_raster_antimeridian_issue.side_effect = _fake_fix_raster

        with (
            patch.dict(sys.modules, modules),
            patch(
                "pyearthmesh.utility.coastline.preprocess_coastline.preprocess_coastline_vector",
                return_value=str(intermediate_wo),
            ),
        ):
            result = preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                rasterize=True,
                raster_buffer_pixel=1,
                buffer_vector=True,
                vector_buffer_meter=5000.0,
                keep_intermediate=False,
            )

        self.assertTrue(os.path.exists(result["coastline_vector"]))
        self.assertTrue(os.path.exists(result["coastline_vector_buffered"]))
        self.assertTrue(os.path.exists(result["coastline_raster"]))
        # Intermediate files were cleaned up
        self.assertFalse(intermediate_ne.exists())
        self.assertFalse(intermediate_wo.exists())
        self.assertFalse((coast_dir / "land_ocean_mask_wo_island.tif").exists())
        self.assertFalse(
            (coast_dir / "land_ocean_mask_wo_island_buffered.tif").exists()
        )
        pyearthbuffer_mod.gcsbuffer_file.assert_called_once()

    def test_preprocess_min_edge_length_meter(self):
        modules = _make_pyearth_modules()
        preprocessed_file = self.workspace / "preprocessed.parquet"
        preprocessed_file.write_text("{}", encoding="utf-8")

        def _fake_merge(src, dst, iFlag_force=True):
            Path(dst).write_text("{}", encoding="utf-8")

        def _fake_enforce(src, dst, dist_m):
            Path(dst).write_text("{}", encoding="utf-8")
            return dst

        modules[
            "pyearth.toolbox.management.vector.merge_features"
        ].merge_features.side_effect = _fake_merge

        with (
            patch.dict(sys.modules, modules),
            patch(
                "pyearthmesh.utility.coastline.preprocess_coastline.preprocess_coastline_vector",
                return_value=str(preprocessed_file),
            ),
            patch(
                "pyearthmesh.utility.geometry.enforce_min_edge_length_polygon.enforce_min_edge_length_polygon",
                side_effect=_fake_enforce,
            ) as mock_enforce,
        ):
            with self.assertRaises(ValueError):
                preprocess_coastline_and_land_ocean_mask(
                    output_workspace=str(self.workspace),
                    min_edge_length_meter=0.0,
                )

            result = preprocess_coastline_and_land_ocean_mask(
                output_workspace=str(self.workspace),
                ocean_km=100.0,
                land_km=50.0,
                coastline_km=10.0,
                min_edge_length_meter=2000.0,
            )

        coast_dir = self.workspace / "coastline" / "1.0E+04_1.0E+11"
        expected_raw = str(coast_dir / "land_ocean_mask_wo_island_merged_raw.geojson")
        expected_merged = str(coast_dir / "land_ocean_mask_wo_island_merged.geojson")
        mock_enforce.assert_called_once_with(expected_raw, expected_merged, 2000.0)
        self.assertEqual(result["coastline_vector"], expected_merged)


if __name__ == "__main__":
    unittest.main()
