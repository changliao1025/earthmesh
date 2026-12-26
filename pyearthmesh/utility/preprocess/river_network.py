"""Pure river-network preprocessing (minimum edge length conditioning and rasterization)."""

from __future__ import annotations

import logging
import os
from typing import Any, Sequence

logger = logging.getLogger(__name__)


def preprocess_river_network(
    river_network_vector: Sequence[str] | str,
    output_workspace: str,
    min_edge_length_meter: float | None = None,
    mode: str = "all",
    rasterize: bool = False,
    resolution_km: float = 3.0,
    resolution_deg: float | None = None,
) -> dict[str, Any]:
    """Preprocess river network vector(s) for mesh geometry constraints and/or spacing.

    Parameters
    ----------
    river_network_vector : Sequence[str] | str
        Input river flowline vector file path(s) (read-only; never mutated in place).
    output_workspace : str
        Base output directory; river artifacts are written under
        ``<output_workspace>/river_network/``.
    min_edge_length_meter : float | None, default=None
        Optional minimum straight-line edge length in meters enforced via
        ``pyearthriver.pyrivergraph.enforce_min_edge_length``. Must be ``> 0``
        when provided.
    mode : str, default="auto"
        Edge enforcement mode passed to ``pyrivergraph.enforce_min_edge_length``
        (``"auto"``, ``"ends"``, ``"first"``, ``"last"``, or ``"all"``).
    rasterize : bool, default=False
        Whether to rasterize the active (conditioned or input) river network
        vector to a global GeoTIFF spacing mask.
    resolution_km : float, default=3.0
        Target river spacing resolution in kilometers used to derive raster grid
        spacing (``30 / 3600 * resolution_km`` degrees) when ``resolution_deg``
        is not explicitly provided.
    resolution_deg : float | None, default=None
        Explicit target global raster pixel size in degrees (e.g., from the
        unified JIGSAW ``spac`` grid ``360.0 / ncolumn_space``). Overrides
        ``resolution_km`` for rasterization when provided.

    Returns
    -------
    dict[str, Any]
        Dictionary containing ``vectors`` (list of active river vector paths)
        and ``raster`` (path to GeoTIFF spacing raster, or ``""``).
    """
    if isinstance(river_network_vector, str):
        raw_candidates = [river_network_vector]
    else:
        raw_candidates = list(river_network_vector)

    candidates: list[str] = []
    for path in raw_candidates:
        if path and os.path.isfile(path) and path not in candidates:
            candidates.append(path)

    if not candidates:
        raise FileNotFoundError(
            f"No existing river network vector files found in: {river_network_vector!r}"
        )

    min_edge_m: float | None = (
        float(min_edge_length_meter) if min_edge_length_meter is not None else None
    )
    if min_edge_m is not None and min_edge_m <= 0:
        raise ValueError(
            f"min_edge_length_meter must be > 0, got {min_edge_length_meter}"
        )

    ws_river = os.path.join(str(output_workspace), "river_network")
    os.makedirs(ws_river, exist_ok=True)

    if min_edge_m is not None:
        from pyearthriver.classes.rivergraph import pyrivergraph
        from pyearthriver.formats.load_flowline import read_flowline_from_vector

        active_vectors: list[str] = []
        for src in candidates:
            stem = os.path.splitext(os.path.basename(src))[0]
            dst = os.path.join(ws_river, f"{stem}_conditioned.geojson")
            logger.info(
                "Conditioning river network (min edge %.1f m, mode=%s): %s -> %s",
                min_edge_m,
                mode,
                src,
                dst,
            )
            flowlines = read_flowline_from_vector(src)
            graph = pyrivergraph(flowlines)
            graph.enforce_min_edge_length(min_edge_m, mode=mode)
            graph.export_graph(sFilename_flowline_in=dst)
            active_vectors.append(dst)
    else:
        active_vectors = candidates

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
        stem = os.path.splitext(os.path.basename(active_vectors[0]))[0]
        raster_out = os.path.join(ws_river, f"{stem}.tif")
        logger.info("Rasterizing river network mask to: %s", raster_out)
        convert_vector_to_global_raster(
            active_vectors[0],
            raster_out,
            res_deg,
            res_deg,
        )

    return {
        "vectors": active_vectors,
        "raster": raster_out,
    }
