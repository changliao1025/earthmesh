import os
from typing import Optional

from osgeo import ogr


def simplify_vector_geometry(
    sFilename_vector_in: str,
    sFilename_vector_out: str,
    dTolerance: float = 0.001,
    iFlag_antarctic: int = 1,
    iFlag_simplify: int = 1,
    verbose: bool = False,
) -> str:
    """
    Filter Antarctic polygons and/or simplify polygon geometries in a vector file
    while preserving topology.
    """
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

                if not iFlag_antarctic:
                    _, _, _, max_y = pGeom.GetEnvelope()
                    if max_y < -60.0:
                        continue

                pGeom_out = pGeom.Clone()
                if iFlag_simplify:
                    simplified = pGeom_out.SimplifyPreserveTopology(dTolerance)
                    if simplified is not None:
                        pGeom_out = simplified

                pFeat_out = ogr.Feature(pOut_defn)
                for i in range(pOut_defn.GetFieldCount()):
                    pFeat_out.SetField(i, pFeat.GetField(i))
                pFeat_out.SetGeometry(pGeom_out)
                pLayer_out.CreateFeature(pFeat_out)
                pFeat_out = None
        finally:
            pDs_out = None
    finally:
        pDs_in = None

    return sFilename_vector_out


def preprocess_coastline_vector(
    sWorkspace_output: str,
    sFilename_coastline_boundary_in: Optional[str] = None,
    sResolution_nature_earth_coastline_in: str = "110m",
    iFlag_antarctic_in: int = 0,
    dThreshold_area_island: float = 1000.0,
    iFlag_remove_internal_rings_in: int = 0,
    iFlag_simplify_coastline_in: int = 0,
    dTolerance_simplify_in: float = 0.001,
    iFlag_verbose_in: int = 0,
) -> str:
    """
    Prepare a cleaned, unbuffered coastline vector file from Natural Earth or a custom land vector.

    Applies optional small-island removal, internal-ring removal, Antarctic filtering,
    and topology-preserving coastline simplification.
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

    if not iFlag_antarctic_in or iFlag_simplify_coastline_in:
        sFilename_prepared = os.path.join(
            sWorkspace_output, "land_ocean_mask_prepared.parquet"
        )
        sFilename_coastline = simplify_vector_geometry(
            sFilename_coastline,
            sFilename_prepared,
            dTolerance=dTolerance_simplify_in,
            iFlag_antarctic=iFlag_antarctic_in,
            iFlag_simplify=iFlag_simplify_coastline_in,
            verbose=bool(iFlag_verbose_in),
        )

    return sFilename_coastline


def create_coastline_buffer(
    dThreshold_area_island,
    dDistance_buffer_meter,
    sFilename_out,
    iFlag_antarctic_in=0,
    sResolution_nature_earth_coastline_in="110m",
    iFlag_simplify_in=1,
    iFlag_simplify_coastline_in=0,
    dTolerance_simplify_in=0.001,
    iFlag_verbose_in=0,
    sFilename_coastline_boundary_in=None,
    iFlag_remove_internal_rings_in=0,
):
    """
    Create buffer zones around coastlines from Natural Earth or a custom land vector using pyearth and pyearthbuffer.

    Parameters
    ----------
    dThreshold_area_island : float
        Minimum island area in square meters to include
    dDistance_buffer_meter : float
        Buffer distance in meters
    sFilename_out : str
        Output file path
    iFlag_antarctic_in : int, optional
        Include Antarctic coastline (default: 0 = no)
    sResolution_nature_earth_coastline_in : str, optional
        Natural Earth resolution: "110m", "50m", or "10m" (default: "110m")
    iFlag_simplify_in : int, optional
        Buffer simplification mode (default: 1 = dissolve and split)
        - 0: No simplification (individual overlapping buffers)
        - 1: Dissolve overlapping buffers and split into individual polygons
    iFlag_simplify_coastline_in : int, optional
        Coastline vertex simplification flag (default: 0 = no simplification)
    dTolerance_simplify_in : float, optional
        Tolerance in degrees for coastline simplification (default: 0.001)
    iFlag_verbose_in : int, optional
        Verbosity level (default: 0)
    sFilename_coastline_boundary_in : str, optional
        Path to an existing coastline/land polygon vector file to buffer instead
        of downloading Natural Earth coastlines (default: None)
    iFlag_remove_internal_rings_in : int, optional
        Remove interior rings (inland lakes) from land polygons (default: 0)

    Returns
    -------
    int
        Number of buffer features created
    """
    try:
        from pyearthbuffer import gcsbuffer_file
    except ModuleNotFoundError as exc:
        if exc.name != "pyearthbuffer":
            raise
        raise ModuleNotFoundError(
            "create_coastline_buffer requires pyearthbuffer; "
            "install it with `pip install pyearthbuffer` or `pip install pyearthmesh[buffer]`."
        ) from exc

    sWorkspace_output = os.path.dirname(sFilename_out)
    if not sWorkspace_output:
        sWorkspace_output = os.getcwd()
    os.makedirs(sWorkspace_output, exist_ok=True)

    sFilename_coastline = preprocess_coastline_vector(
        sWorkspace_output=sWorkspace_output,
        sFilename_coastline_boundary_in=sFilename_coastline_boundary_in,
        sResolution_nature_earth_coastline_in=sResolution_nature_earth_coastline_in,
        iFlag_antarctic_in=iFlag_antarctic_in,
        dThreshold_area_island=dThreshold_area_island,
        iFlag_remove_internal_rings_in=iFlag_remove_internal_rings_in,
        iFlag_simplify_coastline_in=iFlag_simplify_coastline_in,
        dTolerance_simplify_in=dTolerance_simplify_in,
        iFlag_verbose_in=iFlag_verbose_in,
    )

    n_buffered = gcsbuffer_file(
        sFilename_coastline,
        sFilename_out,
        dDistance_buffer_meter,
        dissolve=bool(iFlag_simplify_in),
        min_area=dThreshold_area_island,
        verbose=bool(iFlag_verbose_in),
    )

    return n_buffered
