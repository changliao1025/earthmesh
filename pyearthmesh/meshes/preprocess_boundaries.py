"""Prepare standardized mesh and coastline boundary vector files."""

from __future__ import annotations

import os
from typing import Any

import numpy as np
from pyearth.gis.gdal.gdal_check_file_type import gdal_check_file_type
from pyearth.gis.gdal.read.raster.gdal_get_raster_spatial_reference import (
    gdal_get_raster_spatial_reference_wkt,
)
from pyearth.gis.gdal.read.raster.gdal_read_raster_file import gdal_read_raster_file
from pyearth.gis.gdal.read.vector.gdal_get_vector_boundary import (
    gdal_get_vector_boundary,
)
from pyearth.gis.gdal.read.vector.gdal_get_vector_spatial_reference import (
    gdal_get_vector_spatial_reference_wkt,
)
from pyearth.gis.spatialref.convert_between_degree_and_meter import meter_to_degree
from pyearth.gis.spatialref.reproject_coordinates import reproject_coordinates

from pyearthmesh.utility.conversion.convert_boundary_to_vector import (
    convert_boundary_to_vector,
)

__all__ = [
    "get_lake_boundary_vector",
    "preprocess_mesh_boundaries",
    "preprocess_mesh_coastline",
    "resolve_reference_projection",
    "set_boundary_based_on_dem",
    "update_jigsaw_river_network",
]


def get_lake_boundary_vector(mesh_config: dict[str, Any], default: str = "") -> str:
    """Return lake boundary vector path from ``mesh_config`` or nested ``aConfig_jigsaw``."""
    val = mesh_config.get("sFilename_lake_boundary_vector")
    if val:
        return str(val)
    jigsaw_cfg = mesh_config.get("aConfig_jigsaw")
    if isinstance(jigsaw_cfg, dict):
        val = jigsaw_cfg.get("sFilename_lake_boundary_vector")
        if val:
            return str(val)
    return default


def update_jigsaw_river_network(
    mesh_config: dict[str, Any],
    sFilename_river_network: str,
) -> bool:
    """Update nested JIGSAW config river network vector when enabled and file exists."""
    jigsaw_cfg = mesh_config.get("aConfig_jigsaw")
    if (
        int(mesh_config.get("iFlag_run_jigsaw", 0)) == 1
        and isinstance(jigsaw_cfg, dict)
        and jigsaw_cfg.get("iFlag_geom_river_network")
        and sFilename_river_network
        and os.path.isfile(sFilename_river_network)
    ):
        print(
            "Updating JIGSAW river network to simplified flowline:",
            sFilename_river_network,
        )
        jigsaw_cfg["sFilename_river_network_vector"] = sFilename_river_network
        return True
    return False


def preprocess_mesh_coastline(
    mesh_config: dict[str, Any],
    output_workspace: str,
    river_network_vector: list[str] | None = None,
    preprocessing_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Preprocess coastline/land-ocean mask and update ``mesh_config`` (and nested JIGSAW cfg).

    Args:
        mesh_config: Mesh configuration dictionary (``aConfig_mesh``).
        output_workspace: Output directory for preprocessed coastline artifacts.
        river_network_vector: Optional list of basin river vector paths to reconcile.
        preprocessing_config: Optional override dict for ``aConfig_preprocessing``.

    Returns:
        dict[str, Any]: Result dictionary returned by ``preprocess_coastline_and_land_ocean_mask``.
    """
    from pyearthmesh.utility.coastline.preprocess import (
        preprocess_coastline_and_land_ocean_mask,
    )

    prep = dict(
        preprocessing_config
        if preprocessing_config is not None
        else (mesh_config.get("aConfig_preprocessing") or {})
    )
    river_vectors: list[str] = []
    for candidate in (prep.get("river_network_vector"),):
        if isinstance(candidate, (list, tuple)):
            river_vectors.extend(str(p) for p in candidate if p)
        elif candidate:
            river_vectors.append(str(candidate))
    for path in river_network_vector or []:
        if path and path not in river_vectors:
            river_vectors.append(path)

    jigsaw_cfg = mesh_config.get("aConfig_jigsaw")
    ocean_km = prep.get("ocean_km")
    if ocean_km is None and isinstance(jigsaw_cfg, dict):
        ocean_km = jigsaw_cfg.get("dResolution_ocean", 100.0)
    land_km = prep.get("land_km")
    if land_km is None and isinstance(jigsaw_cfg, dict):
        land_km = jigsaw_cfg.get("dResolution_land", 50.0)
    coastline_km = prep.get("coastline_km")
    if coastline_km is None and isinstance(jigsaw_cfg, dict):
        coastline_km = jigsaw_cfg.get("dResolution_coastline")

    result = preprocess_coastline_and_land_ocean_mask(
        output_workspace=output_workspace,
        ocean_km=float(ocean_km if ocean_km is not None else 100.0),
        land_km=float(land_km if land_km is not None else 50.0),
        coastline_km=float(coastline_km) if coastline_km is not None else None,
        island_area_multiplier=float(prep.get("island_area_multiplier", 10.0)),
        naturalearth_resolution=str(prep.get("naturalearth_resolution", "110m")),
        sFilename_coastline_boundary=(
            prep.get("naturalearth_land")
            or mesh_config.get("sFilename_coastline_boundary")
            or None
        ),
        river_network_vector=river_vectors or None,
        region_geometry=prep.get("region_geometry") or None,
        remove_internal_rings=bool(prep.get("remove_internal_rings", True)),
        antarctic=bool(prep.get("antarctic", False)),
        simplify_coastline=bool(prep.get("simplify_coastline", False)),
        coastline_tolerance=float(prep.get("coastline_tolerance", 0.001)),
        reconcile_rivers=bool(prep.get("reconcile_rivers", True)),
        rasterize=bool(prep.get("rasterize", False)),
        force=bool(prep.get("force", True)),
    )

    mesh_config["sFilename_coastline_boundary"] = result["coastline_vector"]
    mesh_config["sFilename_coastline_boundary_geojson"] = result["coastline_vector"]
    if isinstance(jigsaw_cfg, dict):
        jigsaw_cfg["sFilename_coastline_vector"] = result["coastline_vector"]
        jigsaw_cfg["iFlag_geom_coastline"] = True
        jigsaw_cfg["nrow_space"] = result["nrow_space"]
        jigsaw_cfg["ncolumn_space"] = result["ncolumn_space"]
        if result.get("coastline_raster"):
            jigsaw_cfg["sFilename_coastline_raster"] = result["coastline_raster"]
            jigsaw_cfg["iFlag_spac_coastline"] = True

    return result


def resolve_reference_projection(
    sFilename_spatial_reference: str,
    sFilename_raster: str = "",
    fallback_to_dem: bool = False,
) -> str | None:
    """Extract reference projection WKT from a spatial reference raster/vector (or fallback raster).

    Args:
        sFilename_spatial_reference: Path to a raster or vector file carrying the CRS.
        sFilename_raster: Optional raster path used when ``fallback_to_dem`` is True.
        fallback_to_dem: If True and no spatial reference file exists, read CRS from raster.

    Returns:
        str | None: Projection WKT string, or ``None`` if unavailable.
    """
    if sFilename_spatial_reference and os.path.isfile(sFilename_spatial_reference):
        file_type = gdal_check_file_type(sFilename_spatial_reference)
        if file_type == "raster":
            return gdal_get_raster_spatial_reference_wkt(sFilename_spatial_reference)
        if file_type == "vector":
            return gdal_get_vector_spatial_reference_wkt(sFilename_spatial_reference)
    if fallback_to_dem and sFilename_raster and os.path.isfile(sFilename_raster):
        return gdal_get_raster_spatial_reference_wkt(sFilename_raster)
    return None


def set_boundary_based_on_dem(
    sFilename_raster: str,
    pProjection_model: str,
    dResolution_meter: float | None = None,
) -> dict[str, float] | None:
    """Derive domain bounding box, center, and projected corners from a raster.

    Args:
        sFilename_raster: Path to the raster file.
        pProjection_model: Target model projection WKT (e.g., EPSG:4326).
        dResolution_meter: Optional target resolution in meters to convert to degrees.

    Returns:
        dict[str, float] | None: Dictionary of boundary/corner coordinates (and optional
        ``dResolution_degree``), or ``None`` if the raster file does not exist.
    """
    if not os.path.isfile(sFilename_raster):
        print("The raster file does not exist!")
        return None

    dummy = gdal_read_raster_file(sFilename_raster, metadata_only=True)
    dPixelWidth = dummy["pixelWidth"]
    pPixelHeight = dummy["pixelHeight"]
    dOriginX = dummy["originX"]
    dOriginY = dummy["originY"]
    nrow = dummy["nrow"]
    ncolumn = dummy["ncolumn"]
    pProjection_dem = dummy["projection"]

    dX_lowerleft = dOriginX
    dY_lowerleft = dOriginY + nrow * pPixelHeight
    dLongitude_left0, dLatitude_bot0 = reproject_coordinates(
        dX_lowerleft, dY_lowerleft, pProjection_dem, pProjection_model
    )
    dX_upperright = dOriginX + ncolumn * dPixelWidth
    dY_upperright = dOriginY
    dLongitude_right0, dLatitude_top0 = reproject_coordinates(
        dX_upperright, dY_upperright, pProjection_dem, pProjection_model
    )
    dX_lowerright = dOriginX + ncolumn * dPixelWidth
    dY_lowerright = dOriginY + nrow * pPixelHeight
    dLongitude_right1, dLatitude_bot1 = reproject_coordinates(
        dX_lowerright, dY_lowerright, pProjection_dem, pProjection_model
    )
    dX_upperleft = dOriginX
    dY_upperleft = dOriginY
    dLongitude_left1, dLatitude_top1 = reproject_coordinates(
        dX_upperleft, dY_upperleft, pProjection_dem, pProjection_model
    )

    dLatitude_top = float(np.max([dLatitude_top0, dLatitude_top1]))
    dLatitude_bot = float(np.min([dLatitude_bot0, dLatitude_bot1]))
    dLongitude_left = float(np.min([dLongitude_left0, dLongitude_left1]))
    dLongitude_right = float(np.max([dLongitude_right0, dLongitude_right1]))
    dLongitude_mean = 0.5 * (dLongitude_left + dLongitude_right)
    dLatitude_mean = 0.5 * (dLatitude_bot + dLatitude_top)

    result: dict[str, float] = {
        "dLatitude_top": dLatitude_top,
        "dLatitude_bot": dLatitude_bot,
        "dLongitude_left": dLongitude_left,
        "dLongitude_right": dLongitude_right,
        "dLongitude_mean": dLongitude_mean,
        "dLatitude_mean": dLatitude_mean,
        "dX_lowerleft": dX_lowerleft,
        "dY_lowerleft": dY_lowerleft,
        "dX_upperleft": dX_upperleft,
        "dY_upperleft": dY_upperleft,
        "dX_lowerright": dX_lowerright,
        "dY_lowerright": dY_lowerright,
    }
    if dResolution_meter is not None:
        result["dResolution_degree"] = meter_to_degree(
            dResolution_meter, dLatitude_mean
        )

    return result


def preprocess_mesh_boundaries(
    mesh_config: dict[str, Any],
    mesh_boundary_geojson: str,
    coastline_boundary_geojson: str,
    use_mesh_boundary: bool = False,
) -> dict[str, Any]:
    """Convert mesh and coastline boundary files to standardized GeoJSON vectors.

    Args:
        mesh_config: Raw mesh configuration dictionary (``aConfig_mesh``).
        mesh_boundary_geojson: Target GeoJSON path for the outer mesh boundary.
        coastline_boundary_geojson: Target GeoJSON path for the coastline boundary.
        use_mesh_boundary: Whether to convert ``sFilename_mesh_boundary`` and compute
            the domain center (``dLongitude_mean``, ``dLatitude_mean``).

    Returns:
        dict[str, Any]: Paths and optional domain center derived from the mesh boundary.
    """
    result: dict[str, Any] = {
        "mesh_boundary_geojson": mesh_boundary_geojson,
        "coastline_boundary_geojson": coastline_boundary_geojson,
        "dLongitude_mean": None,
        "dLatitude_mean": None,
    }

    if use_mesh_boundary:
        sFilename_mesh_raw = mesh_config.get("sFilename_mesh_boundary", "")
        if sFilename_mesh_raw and os.path.isfile(sFilename_mesh_raw):
            convert_boundary_to_vector(
                sFilename_mesh_raw, mesh_boundary_geojson, iFlag_largest_polygon_in=1
            )
            _, aExtent = gdal_get_vector_boundary(mesh_boundary_geojson)
            result["dLongitude_mean"] = 0.5 * (aExtent[0] + aExtent[2])
            result["dLatitude_mean"] = 0.5 * (aExtent[1] + aExtent[3])
        else:
            print("The mesh boundary file does not exist!")
            return result

    if int(bool(mesh_config.get("iFlag_land_ocean_mask", 0))) == 1:
        sFilename_coast_raw = mesh_config.get("sFilename_coastline_boundary", "")
        if sFilename_coast_raw and os.path.abspath(
            sFilename_coast_raw
        ) == os.path.abspath(coastline_boundary_geojson):
            return result
        if sFilename_coast_raw and os.path.isfile(sFilename_coast_raw):
            convert_boundary_to_vector(sFilename_coast_raw, coastline_boundary_geojson)
        else:
            print("The coastal boundary file does not exist!")

    return result
