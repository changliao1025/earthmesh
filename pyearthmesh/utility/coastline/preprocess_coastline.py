"""Coastline and land-ocean mask preprocessing with river-network reconciliation."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Optional, Sequence

from osgeo import ogr

from pyearthmesh.utility.coastline.create_coastline_raster_buffer import (
    create_coastline_raster_buffer,
)
from pyearthmesh.utility.coastline.extend_land_mask_to_rivers import (
    extend_land_mask_to_rivers,
)

logger = logging.getLogger(__name__)

KM2_TO_M2 = 1.0e6
CACHE_MANIFEST_FILENAME = "preprocess_cache_manifest.json"
_INTERMEDIATE_FILENAMES = (
    "land_ocean_mask_naturalearth.parquet",
    "land_ocean_mask_wo_antarctic.parquet",
    "land_ocean_mask_wo_island.parquet",
    "land_ocean_mask_wo_internal_ring.parquet",
    "land_ocean_mask_preprocessed.parquet",
    "land_ocean_mask_wo_island_fixed.geojson",
    "land_ocean_mask_wo_island_merged_raw.geojson",
    "land_ocean_mask_wo_island.tif",
    "land_ocean_mask_wo_island_buffered.tif",
)


def _cleanup_intermediate_files(workspace: str) -> None:
    """Remove known intermediate coastline preprocessing artifacts from ``workspace``."""
    for filename in _INTERMEDIATE_FILENAMES:
        path = os.path.join(workspace, filename)
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError as exc:
                logger.warning("Could not remove intermediate file %s: %s", path, exc)


def _file_fingerprint(path: str | None) -> dict[str, Any] | None:
    """Return a lightweight fingerprint for an existing file path."""
    if not path or not os.path.exists(path):
        return None
    stat = os.stat(path)
    return {
        "path": os.path.abspath(path),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }


def _read_cache_manifest(manifest_path: str) -> dict[str, Any]:
    """Read cache manifest JSON if present and valid; otherwise return an empty dict."""
    if not os.path.exists(manifest_path):
        return {}
    try:
        with open(manifest_path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_cache_manifest(manifest_path: str, manifest: dict[str, Any]) -> None:
    """Write cache manifest JSON to disk."""
    with open(manifest_path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True)


def _collect_river_files(
    river_network_vector: Sequence[str] | str | None,
) -> list[str]:
    """Normalize river network vector inputs into a list of existing file paths."""
    if not river_network_vector:
        return []
    if isinstance(river_network_vector, (str, Path)):
        candidates = [str(river_network_vector)]
    else:
        candidates = [str(p) for p in river_network_vector if p]
    return [p for p in candidates if os.path.exists(p)]


def filter_antarctic_polygons(
    sFilename_vector_in: str,
    sFilename_vector_out: str,
) -> str:
    """Filter out Antarctic polygons (``max_y < -60.0``) from a vector file."""
    from pyearth.gis.gdal.gdal_vector_format_support import (
        get_vector_format_from_filename,
    )

    pDs_in = ogr.Open(sFilename_vector_in, 0)
    if pDs_in is None:
        raise RuntimeError(
            f"Could not open input vector dataset: {sFilename_vector_in}"
        )

    try:
        pLayer_in = pDs_in.GetLayer()
        if pLayer_in is None:
            raise RuntimeError(
                f"No layer found in coastline vector file: {sFilename_vector_in}"
            )

        try:
            driver_name = get_vector_format_from_filename(sFilename_vector_out)
        except Exception:
            driver_name = None

        pDriver = ogr.GetDriverByName(driver_name) if driver_name else None
        if pDriver is None:
            pDriver = pDs_in.GetDriver() or ogr.GetDriverByName("GeoJSON")

        if os.path.exists(sFilename_vector_out):
            try:
                pDriver.DeleteDataSource(sFilename_vector_out)
            except Exception:
                if os.path.exists(sFilename_vector_out):
                    os.remove(sFilename_vector_out)

        pDs_out = pDriver.CreateDataSource(sFilename_vector_out)
        if pDs_out is None:
            raise RuntimeError(
                f"Failed to create output datasource: {sFilename_vector_out}"
            )

        try:
            pSrs = pLayer_in.GetSpatialRef()
            pLayer_out = pDs_out.CreateLayer(
                pLayer_in.GetName(), srs=pSrs, geom_type=pLayer_in.GetGeomType()
            )
            pLayer_defn = pLayer_in.GetLayerDefn()
            for i in range(pLayer_defn.GetFieldCount()):
                pLayer_out.CreateField(pLayer_defn.GetFieldDefn(i))

            pOut_defn = pLayer_out.GetLayerDefn()
            for pFeat in pLayer_in:
                pGeom = pFeat.GetGeometryRef()
                if pGeom is None or pGeom.IsEmpty():
                    continue

                _, _, _, max_y = pGeom.GetEnvelope()
                if max_y < -60.0:
                    continue

                pFeat_out = ogr.Feature(pOut_defn)
                for i in range(pOut_defn.GetFieldCount()):
                    pFeat_out.SetField(i, pFeat.GetField(i))
                pFeat_out.SetGeometry(pGeom.Clone())
                pLayer_out.CreateFeature(pFeat_out)
                pFeat_out = None
        finally:
            pDs_out = None
    finally:
        pDs_in = None

    return sFilename_vector_out


def preprocess_coastline_vector(
    sWorkspace_output: str,
    sFilename_coastline_boundary_in: str | None = None,
    sResolution_nature_earth_coastline_in: str = "110m",
    iFlag_antarctic_in: int = 0,
    dThreshold_area_island: float = 1000.0,
    iFlag_remove_internal_rings_in: int = 0,
    dMin_edge_length_meter: float | None = None,
    iFlag_verbose_in: int = 0,
) -> str:
    """
    Preprocess a cleaned, unbuffered coastline vector file from Natural Earth or a custom land vector.

    Applies optional Antarctic filtering, small-island removal, internal-ring removal,
    and topology-preserving minimum geodesic edge length enforcement.
    """
    from pyearth.toolbox.management.vector.remove_small_polygon import (
        remove_small_polygon,
    )

    os.makedirs(sWorkspace_output, exist_ok=True)

    if sFilename_coastline_boundary_in:
        if not os.path.exists(sFilename_coastline_boundary_in):
            raise FileNotFoundError(
                f"Coastline boundary file not found: {sFilename_coastline_boundary_in}"
            )
        sFilename_coastline = sFilename_coastline_boundary_in
    else:
        from pyearth.toolbox.data.ocean.define_land_ocean_mask import (
            create_land_ocean_vector_mask_naturalearth,
        )

        sFilename_coastline = os.path.join(
            sWorkspace_output, "land_ocean_mask_naturalearth.parquet"
        )
        create_land_ocean_vector_mask_naturalearth(
            sFilename_coastline,
            sResolution_coastal=sResolution_nature_earth_coastline_in,
        )

    if not iFlag_antarctic_in:
        sFilename_wo_antarctic = os.path.join(
            sWorkspace_output, "land_ocean_mask_wo_antarctic.parquet"
        )
        sFilename_coastline = filter_antarctic_polygons(
            sFilename_coastline,
            sFilename_wo_antarctic,
        )

    if dThreshold_area_island is not None and dThreshold_area_island > 0:
        sFilename_wo_island = os.path.join(
            sWorkspace_output, "land_ocean_mask_wo_island.parquet"
        )
        remove_small_polygon(
            sFilename_coastline, sFilename_wo_island, dThreshold_area_island
        )
        sFilename_coastline = sFilename_wo_island

    if iFlag_remove_internal_rings_in:
        from pyearth.toolbox.management.vector.remove_internal_polygon import (
            remove_internal_polygon,
        )

        sFilename_wo_rings = os.path.join(
            sWorkspace_output, "land_ocean_mask_wo_internal_ring.parquet"
        )
        remove_internal_polygon(sFilename_coastline, sFilename_wo_rings)
        sFilename_coastline = sFilename_wo_rings

    if dMin_edge_length_meter is not None:
        from pyearthmesh.utility.geometry.enforce_min_edge_length_polygon import (
            enforce_min_edge_length_polygon,
        )

        sFilename_preprocessed = os.path.join(
            sWorkspace_output, "land_ocean_mask_preprocessed.parquet"
        )
        sFilename_coastline = enforce_min_edge_length_polygon(
            sFilename_coastline,
            sFilename_preprocessed,
            float(dMin_edge_length_meter),
            verbose=bool(iFlag_verbose_in),
        )

    return sFilename_coastline


def preprocess_coastline_and_land_ocean_mask(
    output_workspace: str,
    ocean_km: float = 100.0,
    land_km: float = 50.0,
    coastline_km: float | None = None,
    island_area_multiplier: float = 10.0,
    naturalearth_resolution: str = "110m",
    sFilename_coastline_boundary: str | None = None,
    river_network_vector: Sequence[str] | str | None = None,
    region_geometry: str | None = None,
    remove_internal_rings: bool = True,
    antarctic: bool = False,
    min_edge_length_meter: float | None = None,
    reconcile_rivers: bool = True,
    rasterize: bool = False,
    raster_buffer_pixel: int = 1,
    buffer_vector: bool = False,
    vector_buffer_meter: float | None = None,
    simplify_vector_buffer: bool = True,
    keep_intermediate: bool = True,
    force: bool = False,
    resolution_deg: float | None = None,
) -> dict[str, Any]:
    """Generate a cleaned land-ocean mask and reconcile it with river flowlines.

    Parameters
    ----------
    output_workspace : str
        Base output directory; coastline artifacts are written under
        ``<output_workspace>/coastline/<buffer>_<island_area>/``.
    ocean_km : float, default=100.0
        Ocean resolution in kilometers used to derive the minimum island area.
    land_km : float, default=50.0
        Land resolution in kilometers (fallback when ``coastline_km`` is None).
    coastline_km : float | None, default=None
        Coastline resolution in kilometers; determines raster grid spacing.
    island_area_multiplier : float, default=10.0
        Multiplier applied to ``ocean_km**2`` (in m^2) for small-island removal.
    naturalearth_resolution : str, default="110m"
        Natural Earth coastline resolution (``"110m"``, ``"50m"``, or ``"10m"``).
    sFilename_coastline_boundary : str | None, default=None
        Optional existing coastline/land polygon vector path (skips Natural Earth download).
    river_network_vector : Sequence[str] | str | None, default=None
        Optional river flowline vector file(s) used to extend the land mask
        across coastal river mouths via :func:`extend_land_mask_to_rivers`.
    region_geometry : str | None, default=None
        Optional region polygon whose attributes are copied to the merged mask.
    remove_internal_rings : bool, default=True
        Remove interior holes (lakes) from land polygons.
    antarctic : bool, default=False
        Whether to retain Antarctic polygons.
    min_edge_length_meter : float | None, default=None
        Optional minimum geodesic edge length in meters enforced on the merged
        coastline polygon via :func:`enforce_min_edge_length_polygon` before
        buffering and rasterization (must be ``> 0`` when provided).
    reconcile_rivers : bool, default=True
        Whether to extend the land mask to cover protruding river flowlines.
    rasterize : bool, default=False
        Whether to rasterize the merged coastline mask to GeoTIFF.
    raster_buffer_pixel : int, default=1
        Number of pixels to expand the raster coastline buffer zone when
        ``rasterize`` is True (minimum: ``1``).
    buffer_vector : bool, default=False
        Whether to generate a geodesic vector buffer around the merged coastline
        via :func:`create_coastline_vector_buffer`.
    vector_buffer_meter : float | None, default=None
        Geodesic vector buffer distance in meters when ``buffer_vector`` is True.
        Defaults to ``coastline_km * 1000`` (or ``land_km * 1000``).
    simplify_vector_buffer : bool, default=True
        Whether to dissolve overlapping vector buffers when ``buffer_vector`` is True.
    keep_intermediate : bool, default=True
        If False, remove intermediate ``.parquet``, ``_fixed.geojson``, and unfixed
        ``.tif`` scratch files after final outputs are generated.
    force : bool, default=False
        Recompute outputs even if cached coastline outputs already exist.
    resolution_deg : float | None, default=None
        Explicit target global raster pixel size in degrees (e.g., from the
        unified JIGSAW ``spac`` grid ``360.0 / ncolumn_space``). Overrides
        ``30 / 3600 * coastline_km`` for rasterization and grid dimensions when
        provided.

    Returns
    -------
    dict[str, Any]
        Dictionary containing ``coastline_vector``, ``coastline_vector_buffered``,
        ``coastline_raster``, ``nrow_space``, and ``ncolumn_space``.
    """
    from pyearth.toolbox.management.vector.fields import (
        add_field_to_vector_file,
        get_field_and_value,
    )
    from pyearth.toolbox.management.vector.merge_features import merge_features

    coast_km = float(coastline_km if coastline_km is not None else land_km)
    ocean_km = float(ocean_km)
    buffer_pixels = int(raster_buffer_pixel)
    if rasterize and buffer_pixels < 1:
        raise ValueError(
            f"raster_buffer_pixel must be >= 1 when rasterize=True, got {raster_buffer_pixel}"
        )
    min_edge_m: float | None = (
        float(min_edge_length_meter) if min_edge_length_meter is not None else None
    )
    if min_edge_m is not None and min_edge_m <= 0:
        raise ValueError(
            f"min_edge_length_meter must be > 0 when provided, got {min_edge_length_meter}"
        )
    dThreshold_area_island = (
        ocean_km * ocean_km * float(island_area_multiplier) * KM2_TO_M2
    )
    dResolution_coastline_buffer = coast_km * 1.0e3
    effective_vector_buffer_m = float(
        vector_buffer_meter
        if vector_buffer_meter is not None
        else dResolution_coastline_buffer
    )
    if buffer_vector and effective_vector_buffer_m <= 0:
        raise ValueError(
            f"vector_buffer_meter must be > 0 when buffer_vector=True, got {effective_vector_buffer_m}"
        )
    dResolution_x_in = (
        float(resolution_deg)
        if resolution_deg is not None
        else 30.0 / 3600.0 * coast_km
    )
    dResolution_y_in = dResolution_x_in

    sCoastline_buffer = f"{dResolution_coastline_buffer:.1E}"
    sThreshold_area_island = f"{dThreshold_area_island:.1E}"
    sWorkspace_coastline_output = os.path.join(
        str(output_workspace),
        "coastline",
        f"{sCoastline_buffer}_{sThreshold_area_island}",
    )
    os.makedirs(sWorkspace_coastline_output, exist_ok=True)

    sFilename_vector_coastline_merged = os.path.join(
        sWorkspace_coastline_output, "land_ocean_mask_wo_island_merged.geojson"
    )
    sFilename_vector_buffered = (
        os.path.join(
            sWorkspace_coastline_output, "land_ocean_mask_wo_island_buffered.geojson"
        )
        if buffer_vector
        else ""
    )
    sFilename_tif_wo_island = (
        os.path.join(sWorkspace_coastline_output, "land_ocean_mask_wo_island.tif")
        if rasterize
        else ""
    )
    sFilename_tif_final = (
        os.path.join(
            sWorkspace_coastline_output,
            "land_ocean_mask_wo_island_buffered_fixed.tif",
        )
        if rasterize
        else ""
    )

    sFilename_cache_manifest = os.path.join(
        sWorkspace_coastline_output, CACHE_MANIFEST_FILENAME
    )

    nrow_space = int(round(180.0 / dResolution_y_in))
    ncolumn_space = int(round(360.0 / dResolution_x_in))

    coastline_input = sFilename_coastline_boundary or None
    if coastline_input and not os.path.exists(coastline_input):
        logger.warning(
            "sFilename_coastline_boundary does not exist (%s); "
            "downloading from Natural Earth (%s) by default.",
            coastline_input,
            naturalearth_resolution,
        )
        coastline_input = None

    flowlines = _collect_river_files(river_network_vector) if reconcile_rivers else []
    vector_manifest: dict[str, Any] = {
        "ocean_km": ocean_km,
        "land_km": float(land_km),
        "coastline_km": coast_km,
        "island_area_multiplier": float(island_area_multiplier),
        "naturalearth_resolution": (
            None if coastline_input else str(naturalearth_resolution)
        ),
        "coastline_boundary": _file_fingerprint(coastline_input),
        "river_network_vector": sorted(
            (fp for fp in (_file_fingerprint(p) for p in flowlines) if fp is not None),
            key=lambda item: item["path"],
        ),
        "reconcile_rivers": bool(reconcile_rivers),
        "region_geometry": _file_fingerprint(region_geometry),
        "remove_internal_rings": bool(remove_internal_rings),
        "antarctic": bool(antarctic),
        "min_edge_length_meter": min_edge_m,
    }
    vector_buffer_manifest: dict[str, Any] | None = (
        {
            "vector_buffer_meter": effective_vector_buffer_m,
            "simplify_vector_buffer": bool(simplify_vector_buffer),
        }
        if buffer_vector
        else None
    )
    raster_raw_manifest: dict[str, Any] | None = (
        {"coastline_km": coast_km, "resolution_deg": dResolution_x_in}
        if rasterize
        else None
    )
    raster_manifest: dict[str, Any] | None = (
        {
            "coastline_km": coast_km,
            "resolution_deg": dResolution_x_in,
            "raster_buffer_pixel": buffer_pixels,
        }
        if rasterize
        else None
    )

    cached_manifest = {} if force else _read_cache_manifest(sFilename_cache_manifest)
    vector_cache_hit = (
        not force
        and os.path.exists(sFilename_vector_coastline_merged)
        and cached_manifest.get("vector") == vector_manifest
    )
    vector_buffer_cache_hit = (not buffer_vector) or (
        vector_cache_hit
        and os.path.exists(sFilename_vector_buffered)
        and cached_manifest.get("vector_buffer") == vector_buffer_manifest
    )
    raster_raw_cache_hit = (not rasterize) or (
        vector_cache_hit
        and os.path.exists(sFilename_tif_wo_island)
        and cached_manifest.get("raster_raw") == raster_raw_manifest
    )
    raster_cache_hit = (not rasterize) or (
        vector_cache_hit
        and os.path.exists(sFilename_tif_final)
        and cached_manifest.get("raster") == raster_manifest
    )

    if vector_cache_hit and vector_buffer_cache_hit and raster_cache_hit:
        logger.info(
            "Reusing existing coastline outputs in: %s", sWorkspace_coastline_output
        )
        return {
            "coastline_vector": sFilename_vector_coastline_merged,
            "coastline_vector_buffered": sFilename_vector_buffered,
            "coastline_raster": sFilename_tif_final,
            "nrow_space": nrow_space,
            "ncolumn_space": ncolumn_space,
        }

    if not vector_cache_hit:
        sFilename_vector_coastline = preprocess_coastline_vector(
            sWorkspace_output=sWorkspace_coastline_output,
            sFilename_coastline_boundary_in=coastline_input,
            sResolution_nature_earth_coastline_in=naturalearth_resolution,
            iFlag_antarctic_in=1 if antarctic else 0,
            dThreshold_area_island=dThreshold_area_island,
            iFlag_remove_internal_rings_in=1 if remove_internal_rings else 0,
        )

        sFilename_merge_target = (
            os.path.join(
                sWorkspace_coastline_output,
                "land_ocean_mask_wo_island_merged_raw.geojson",
            )
            if min_edge_m is not None
            else sFilename_vector_coastline_merged
        )

        if flowlines and os.path.exists(sFilename_vector_coastline):
            logger.info(
                "Reconciling coastline with %d river flowline dataset(s)...",
                len(flowlines),
            )
            sFilename_vector_coastline_updated = os.path.join(
                sWorkspace_coastline_output, "land_ocean_mask_wo_island_fixed.geojson"
            )
            extend_land_mask_to_rivers(
                aFilename_flowlines=flowlines,
                sFilename_vector_land=sFilename_vector_coastline,
                sFilename_vector_land_updated=sFilename_vector_coastline_updated,
                iFlag_remove_internal_rings=bool(remove_internal_rings),
            )
            merge_features(
                sFilename_vector_coastline_updated,
                sFilename_merge_target,
                iFlag_force=True,
            )
        else:
            merge_features(
                sFilename_vector_coastline,
                sFilename_merge_target,
                iFlag_force=True,
            )

        if min_edge_m is not None:
            from pyearthmesh.utility.geometry.enforce_min_edge_length_polygon import (
                enforce_min_edge_length_polygon,
            )

            logger.info(
                "Enforcing minimum coastline edge length (%.1f m): %s",
                min_edge_m,
                sFilename_vector_coastline_merged,
            )
            enforce_min_edge_length_polygon(
                sFilename_merge_target,
                sFilename_vector_coastline_merged,
                min_edge_m,
            )

        if (
            region_geometry
            and os.path.exists(region_geometry)
            and os.path.exists(sFilename_vector_coastline_merged)
        ):
            aField, aValue = get_field_and_value(region_geometry)
            if aField and aValue:
                add_field_to_vector_file(
                    sFilename_vector_coastline_merged, aField, aValue
                )
    else:
        logger.info(
            "Reusing cached coastline vector; updating raster outputs in: %s",
            sWorkspace_coastline_output,
        )

    if buffer_vector and not vector_buffer_cache_hit:
        from pyearthmesh.utility.coastline.create_coastline_vector_buffer import (
            create_coastline_vector_buffer,
        )

        logger.info(
            "Creating geodesic vector coastline buffer (%.1f m): %s",
            effective_vector_buffer_m,
            sFilename_vector_buffered,
        )
        create_coastline_vector_buffer(
            sFilename_vector_in=sFilename_vector_coastline_merged,
            sFilename_vector_out=sFilename_vector_buffered,
            dDistance_buffer_meter=effective_vector_buffer_m,
            iFlag_simplify_in=1 if simplify_vector_buffer else 0,
            dThreshold_area_island=dThreshold_area_island,
        )

    if rasterize and not raster_cache_hit:
        if not raster_raw_cache_hit:
            from pyearth.toolbox.conversion.convert_vector_to_global_raster import (
                convert_vector_to_global_raster,
            )

            logger.info("Rasterizing coastline mask to: %s", sFilename_tif_wo_island)
            convert_vector_to_global_raster(
                sFilename_vector_coastline_merged,
                sFilename_tif_wo_island,
                dResolution_x_in,
                dResolution_y_in,
                iFlag_boundary_only_in=0,
                dFill_value_in=2,
            )
        else:
            logger.info(
                "Reusing cached raw coastline raster; updating raster buffer in: %s",
                sWorkspace_coastline_output,
            )
        create_coastline_raster_buffer(
            sFilename_raster_in=sFilename_tif_wo_island,
            sFilename_raster_out=sFilename_tif_final,
            iRaster_buffer_pixel=buffer_pixels,
        )

    _write_cache_manifest(
        sFilename_cache_manifest,
        {
            "vector": vector_manifest,
            "vector_buffer": (
                vector_buffer_manifest
                if buffer_vector
                else (
                    cached_manifest.get("vector_buffer") if vector_cache_hit else None
                )
            ),
            "raster_raw": (
                None
                if not keep_intermediate
                else (
                    raster_raw_manifest
                    if rasterize
                    else (
                        cached_manifest.get("raster_raw") if vector_cache_hit else None
                    )
                )
            ),
            "raster": (
                raster_manifest
                if rasterize
                else (cached_manifest.get("raster") if vector_cache_hit else None)
            ),
        },
    )

    if not keep_intermediate:
        _cleanup_intermediate_files(sWorkspace_coastline_output)

    return {
        "coastline_vector": sFilename_vector_coastline_merged,
        "coastline_vector_buffered": sFilename_vector_buffered,
        "coastline_raster": sFilename_tif_final,
        "nrow_space": nrow_space,
        "ncolumn_space": ncolumn_space,
    }
