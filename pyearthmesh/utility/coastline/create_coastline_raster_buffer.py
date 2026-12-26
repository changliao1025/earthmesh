"""Create raster-space coastal buffer zones with antimeridian wrap fixing."""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)


def create_coastline_raster_buffer(
    sFilename_raster_in: str,
    sFilename_raster_out: str,
    iRaster_buffer_pixel: int = 1,
    dFill_value_land: int = 2,
    dFill_value_buffer: int = 1,
) -> str:
    """Apply a pixel-space coastal buffer to a raster land-ocean mask and fix antimeridian wrapping.

    Parameters
    ----------
    sFilename_raster_in : str
        Path to the input global raster land-ocean mask GeoTIFF (land pixels
        encoded with ``dFill_value_land``).
    sFilename_raster_out : str
        Path to the final antimeridian-fixed GeoTIFF raster mask.
    iRaster_buffer_pixel : int, default=1
        Number of pixels to expand the raster coastline buffer zone (minimum: ``1``).
    dFill_value_land : int, default=2
        Raster fill value assigned to land interior pixels.
    dFill_value_buffer : int, default=1
        Raster fill value assigned to coastal buffer zone pixels.

    Returns
    -------
    str
        Path to the final antimeridian-fixed raster GeoTIFF (``sFilename_raster_out``).
    """
    buffer_pixels = int(iRaster_buffer_pixel)
    if buffer_pixels < 1:
        raise ValueError(
            f"iRaster_buffer_pixel must be >= 1, got {iRaster_buffer_pixel}"
        )

    from pyearth.toolbox.analysis.image.raster_process import (
        create_raster_buffer_zone,
        fix_raster_antimeridian_issue,
    )

    sWorkspace_output = os.path.dirname(sFilename_raster_out) or os.getcwd()
    os.makedirs(sWorkspace_output, exist_ok=True)

    sFilename_tif_buffered = os.path.join(
        sWorkspace_output, "land_ocean_mask_wo_island_buffered.tif"
    )
    logger.info(
        "Creating %d-pixel raster coastal buffer: %s",
        buffer_pixels,
        sFilename_tif_buffered,
    )
    create_raster_buffer_zone(
        sFilename_raster_in,
        sFilename_tif_buffered,
        dFill_value_buffer,
        buffer_pixels,
    )
    logger.info("Fixing raster antimeridian artifacts: %s", sFilename_raster_out)
    fix_raster_antimeridian_issue(
        sFilename_tif_buffered,
        sFilename_raster_out,
        dFill_value_buffer,
        dFill_value_land,
        buffer_pixels,
    )

    return sFilename_raster_out
