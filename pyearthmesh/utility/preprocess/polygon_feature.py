"""Pure polygon-feature preprocessing (minimum edge length conditioning and rasterization)."""

from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)


def preprocess_polygon_feature(
    vector_in: str,
    output_workspace: str,
    feature_name: str,
    min_edge_length_meter: float | None = None,
    rasterize: bool = False,
    resolution_km: float = 3.0,
    resolution_deg: float | None = None,
) -> dict[str, Any]:
    """Preprocess a polygon feature vector (e.g. watershed or lake boundary) for mesh generation.

    Parameters
    ----------
    vector_in : str
        Path to the input polygon vector file (read-only; never mutated in place).
    output_workspace : str
        Base output directory; artifacts are written under
        ``<output_workspace>/<feature_name>/``.
    feature_name : str
        Feature subfolder name (e.g. ``"watershed_boundary"`` or ``"lake_boundary"``).
    min_edge_length_meter : float | None, default=None
        Optional minimum geodesic edge length in meters enforced via
        :func:`pyearthmesh.utility.geometry.enforce_min_edge_length_polygon.enforce_min_edge_length_polygon`.
        Must be ``> 0`` when provided.
    rasterize : bool, default=False
        Whether to rasterize the active (conditioned or input) polygon vector
        to a global GeoTIFF spacing mask.
    resolution_km : float, default=3.0
        Target feature spacing resolution in kilometers used to derive raster
        grid spacing (``30 / 3600 * resolution_km`` degrees) when
        ``resolution_deg`` is not explicitly provided.
    resolution_deg : float | None, default=None
        Explicit target global raster pixel size in degrees (e.g., from the
        unified JIGSAW ``spac`` grid ``360.0 / ncolumn_space``). Overrides
        ``resolution_km`` for rasterization when provided.

    Returns
    -------
    dict[str, Any]
        Dictionary containing ``vector`` (active vector path) and ``raster``
        (path to GeoTIFF spacing raster, or ``""``).
    """
    if not vector_in or not os.path.isfile(str(vector_in)):
        raise FileNotFoundError(
            f"Input polygon vector file not found for {feature_name!r}: {vector_in}"
        )

    min_edge_m: float | None = (
        float(min_edge_length_meter) if min_edge_length_meter is not None else None
    )
    if min_edge_m is not None and min_edge_m <= 0:
        raise ValueError(
            f"min_edge_length_meter must be > 0, got {min_edge_length_meter}"
        )

    ws_feature = os.path.join(str(output_workspace), feature_name)
    os.makedirs(ws_feature, exist_ok=True)
    stem = os.path.splitext(os.path.basename(str(vector_in)))[0]

    if min_edge_m is not None:
        from pyearthmesh.utility.geometry.enforce_min_edge_length_polygon import (
            enforce_min_edge_length_polygon,
        )

        dst = os.path.join(ws_feature, f"{stem}_conditioned.geojson")
        logger.info(
            "Conditioning %s polygon (min edge %.1f m): %s -> %s",
            feature_name,
            min_edge_m,
            vector_in,
            dst,
        )
        enforce_min_edge_length_polygon(str(vector_in), dst, min_edge_m)
        active_vec = dst
    else:
        active_vec = str(vector_in)

    raster_out = ""
    if rasterize:
        from pyearth.toolbox.conversion.convert_vector_to_global_raster import (
            convert_vector_to_global_raster,
        )

        res_deg = (
            float(resolution_deg)
            if resolution_deg is not None
            else 30.0 / 3600.0 * float(resolution_km)
        )
        out_stem = os.path.splitext(os.path.basename(active_vec))[0]
        raster_out = os.path.join(ws_feature, f"{out_stem}.tif")
        logger.info("Rasterizing %s mask to: %s", feature_name, raster_out)
        convert_vector_to_global_raster(active_vec, raster_out, res_deg, res_deg)

    return {
        "vector": active_vec,
        "raster": raster_out,
    }
