"""Coastline and land-ocean mask preprocessing with river-network reconciliation."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Sequence

from pyearthmesh.utility.coastline.create_coastline_buffer import (
    preprocess_coastline_vector,
)
from pyearthmesh.utility.coastline.extend_land_mask_to_rivers import (
    extend_land_mask_to_rivers,
)

logger = logging.getLogger(__name__)

KM2_TO_M2 = 1.0e6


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
    simplify_coastline: bool = False,
    coastline_tolerance: float = 0.001,
    reconcile_rivers: bool = True,
    rasterize: bool = False,
    force: bool = False,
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
    simplify_coastline : bool, default=False
        Whether to apply topology-preserving simplification to coastline polygons.
    coastline_tolerance : float, default=0.001
        Simplification tolerance in degrees when ``simplify_coastline`` is True.
    reconcile_rivers : bool, default=True
        Whether to extend the land mask to cover protruding river flowlines.
    rasterize : bool, default=False
        Whether to rasterize the merged coastline mask to GeoTIFF.
    force : bool, default=False
        Recompute outputs even if cached coastline outputs already exist.

    Returns
    -------
    dict[str, Any]
        Dictionary containing ``coastline_vector``, ``coastline_raster``,
        ``nrow_space``, and ``ncolumn_space``.
    """
    from pyearth.toolbox.management.vector.fields import (
        add_field_to_vector_file,
        get_field_and_value,
    )
    from pyearth.toolbox.management.vector.merge_features import merge_features

    coast_km = float(coastline_km if coastline_km is not None else land_km)
    ocean_km = float(ocean_km)
    dThreshold_area_island = (
        ocean_km * ocean_km * float(island_area_multiplier) * KM2_TO_M2
    )
    dResolution_coastline_buffer = coast_km * 1.0e3
    dResolution_x_in = 30.0 / 3600.0 * coast_km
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
    sFilename_tif_wo_island = (
        os.path.join(sWorkspace_coastline_output, "land_ocean_mask_wo_island.tif")
        if rasterize
        else ""
    )

    nrow_space = int(180.0 / dResolution_y_in)
    ncolumn_space = int(360.0 / dResolution_x_in)

    cache_hit = os.path.exists(sFilename_vector_coastline_merged) and (
        not rasterize or os.path.exists(sFilename_tif_wo_island)
    )
    if not force and cache_hit:
        logger.info(
            "Reusing existing coastline outputs in: %s", sWorkspace_coastline_output
        )
        return {
            "coastline_vector": sFilename_vector_coastline_merged,
            "coastline_raster": sFilename_tif_wo_island,
            "nrow_space": nrow_space,
            "ncolumn_space": ncolumn_space,
        }

    coastline_input = sFilename_coastline_boundary or None
    if coastline_input and not os.path.exists(coastline_input):
        logger.warning(
            "sFilename_coastline_boundary does not exist (%s); "
            "downloading from Natural Earth (%s) by default.",
            coastline_input,
            naturalearth_resolution,
        )
        coastline_input = None

    sFilename_vector_coastline = preprocess_coastline_vector(
        sWorkspace_output=sWorkspace_coastline_output,
        sFilename_coastline_boundary_in=coastline_input,
        sResolution_nature_earth_coastline_in=naturalearth_resolution,
        iFlag_antarctic_in=1 if antarctic else 0,
        dThreshold_area_island=dThreshold_area_island,
        iFlag_remove_internal_rings_in=1 if remove_internal_rings else 0,
        iFlag_simplify_coastline_in=1 if simplify_coastline else 0,
        dTolerance_simplify_in=float(coastline_tolerance),
    )

    flowlines = _collect_river_files(river_network_vector) if reconcile_rivers else []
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
            sFilename_vector_coastline_merged,
            iFlag_force=True,
        )
    else:
        merge_features(
            sFilename_vector_coastline,
            sFilename_vector_coastline_merged,
            iFlag_force=True,
        )

    if (
        region_geometry
        and os.path.exists(region_geometry)
        and os.path.exists(sFilename_vector_coastline_merged)
    ):
        aField, aValue = get_field_and_value(region_geometry)
        if aField and aValue:
            add_field_to_vector_file(sFilename_vector_coastline_merged, aField, aValue)

    if rasterize:
        from pyearth.toolbox.conversion.convert_vector_to_global_raster import (
            convert_vector_to_global_raster,
        )

        logger.info("Rasterizing coastline mask to: %s", sFilename_tif_wo_island)
        convert_vector_to_global_raster(
            sFilename_vector_coastline_merged,
            sFilename_tif_wo_island,
            dResolution_x_in,
            dResolution_y_in,
        )

    return {
        "coastline_vector": sFilename_vector_coastline_merged,
        "coastline_raster": sFilename_tif_wo_island,
        "nrow_space": nrow_space,
        "ncolumn_space": ncolumn_space,
    }
