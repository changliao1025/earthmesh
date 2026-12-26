import importlib.util
import logging
import math
import os

import numpy as np
from osgeo import gdal, ogr, osr
from pyearth.gis.geometry.convert_longitude_range import convert_360_to_180
from pyearth.gis.idl_handler import (
    _split_international_date_line_polygon as split_international_date_line_polygon_coordinates,
)

from pyearthmesh.utility.conversion.convert_attributes import (
    convert_gcs_attributes_to_meshcell,
)
from pyearthmesh.utility.potentiometric.calculate_potentiometric import (
    calculate_potentiometric,
)

gdal.UseExceptions()
logger = logging.getLogger(__name__)


def _format_vertices_wkt(aLonVertex, aLatVertex):
    """Format vertex longitude/latitude arrays as a WKT geometry string."""
    aCoords = [(float(lon), float(lat)) for lon, lat in zip(aLonVertex, aLatVertex)]
    n = len(aCoords)
    if n == 0:
        return "GEOMETRYCOLLECTION EMPTY"
    if n == 1:
        return f"POINT ({aCoords[0][0]:.6f} {aCoords[0][1]:.6f})"
    if n == 2:
        sPoints = ", ".join(f"{lon:.6f} {lat:.6f}" for lon, lat in aCoords)
        return f"LINESTRING ({sPoints})"
    aRing = aCoords + [aCoords[0]]
    sPoints = ", ".join(f"{lon:.6f} {lat:.6f}" for lon, lat in aRing)
    return f"POLYGON (({sPoints}))"


def _cell_intersects_boundary(
    dLongitude_center, dLatitude_center, aLonVertex, aLatVertex, pBoundary
):
    """Return True if a cell's center/vertex convex hull intersects pBoundary."""
    if pBoundary is None:
        return True
    pPoints = ogr.Geometry(ogr.wkbMultiPoint)
    pCenter = ogr.Geometry(ogr.wkbPoint)
    pCenter.AddPoint(float(dLongitude_center), float(dLatitude_center))
    pPoints.AddGeometry(pCenter)
    for lon, lat in zip(aLonVertex, aLatVertex):
        pPt = ogr.Geometry(ogr.wkbPoint)
        pPt.AddPoint(float(lon), float(lat))
        pPoints.AddGeometry(pPt)
    pHull = pPoints.ConvexHull()
    return bool(pHull.Intersects(pBoundary))


def _validate_geometry(pGeometry):
    """Validate an OGR geometry and capture any GDAL/GEOS warning reason."""
    aReasons = []

    def _error_handler(err_class, err_num, err_msg):
        if err_msg:
            aReasons.append(str(err_msg).strip())

    gdal.PushErrorHandler(_error_handler)
    try:
        bValid = bool(pGeometry.IsValid())
    finally:
        gdal.PopErrorHandler()
    sReason = "; ".join(aReasons) if aReasons else "unknown reason"
    return bValid, sReason


def _setup_mpas_log_handlers(sFilename_log):
    """Attach a FileHandler (and StreamHandler if root has none) to module logger."""
    aAdded_handlers = []
    pFormatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")

    if sFilename_log:
        sLog_dir = os.path.dirname(os.path.abspath(sFilename_log))
        if sLog_dir:
            os.makedirs(sLog_dir, exist_ok=True)
        pFile_handler = logging.FileHandler(sFilename_log, mode="w", encoding="utf-8")
        pFile_handler.setLevel(logging.WARNING)
        pFile_handler.setFormatter(pFormatter)
        logger.addHandler(pFile_handler)
        aAdded_handlers.append(pFile_handler)

        bHas_stream = bool(logging.getLogger().handlers) or any(
            isinstance(h, logging.StreamHandler)
            and not isinstance(h, logging.FileHandler)
            for h in logger.handlers
        )
        if not bHas_stream:
            pStream_handler = logging.StreamHandler()
            pStream_handler.setLevel(logging.WARNING)
            pStream_handler.setFormatter(pFormatter)
            logger.addHandler(pStream_handler)
            aAdded_handlers.append(pStream_handler)

    return aAdded_handlers


def create_mpas_mesh(
    sFilename_output_in,
    iFlag_global_in=None,
    iFlag_save_mesh_in=None,
    iFlag_run_jigsaw_in=None,
    iFlag_antarctic_in=None,
    iFlag_arctic_in=None,
    iFlag_fill_hole_in=None,
    pBoundary_in=None,
    sFilename_mesh_boundary_in=None,
    sWorkspace_jigsaw_in=None,
    sFilename_mpas_mesh_netcdf_in=None,
    sFilename_jigsaw_mesh_netcdf_in=None,
    sFilename_land_ocean_mask_in=None,
    aConfig_jigsaw_in=None,
    aFilename_river_network_in=None,
    aFilename_watershed_boundary_in=None,
    aFilename_lake_boundary_in=None,
    aFilename_coastline_in=None,
    iFlag_read_mesh_in=None,
    iFlag_generate_mesh_in=None,
    sFilename_log_in=None,
):
    """
    Create a MPAS mesh from a JIGSAW-generated NetCDF file.

    Args:
        sFilename_output_in (str): Output GeoJSON filename for the mesh cells.
        iFlag_global_in (int): 1 for global mesh, 0 for regional. Default 0.
        iFlag_save_mesh_in (int): 1 to save GeoJSON output. Default 1.
        iFlag_run_jigsaw_in (int): 1 to run JIGSAW before reading mesh. Default 0.
        iFlag_antarctic_in (int): 1 to process Antarctic region only. Default 0.
        iFlag_arctic_in (int): 1 to process Arctic region only. Default 0.
        iFlag_fill_hole_in (int): Reserved for future use.
        pBoundary_in (str): WKT string of the domain boundary polygon.
        sFilename_mesh_boundary_in (str): Path to mesh boundary vector file (used if pBoundary_in is None).
        sWorkspace_jigsaw_in (str): Path to JIGSAW workspace directory.
        sFilename_mpas_mesh_netcdf_in (str): Path to existing MPAS NetCDF mesh file.
        sFilename_jigsaw_mesh_netcdf_in (str): Path to JIGSAW output NetCDF file.
        sFilename_land_ocean_mask_in (str): Path to land/ocean mask file.
        aConfig_jigsaw_in (dict): JIGSAW configuration dictionary.
        aFilename_river_network_in (list): List of river network filenames.
        aFilename_watershed_boundary_in (list): List of watershed boundary filenames.
        aFilename_lake_boundary_in (list): List of lake boundary filenames.
        aFilename_coastline_in (list): List of coastline filenames.
        iFlag_read_mesh_in (int): Reserved for future use.
        iFlag_generate_mesh_in (int): Reserved for future use.
        sFilename_log_in (str): Optional path to log file for mesh warnings.
            Defaults to ``<output_stem>.log`` alongside ``sFilename_output_in``.

    Returns:
        list: List of pympas cell objects in the domain.
    """
    if sFilename_log_in is not None:
        sFilename_log = sFilename_log_in
    elif sFilename_output_in:
        sFilename_log = os.path.splitext(sFilename_output_in)[0] + ".log"
    else:
        sFilename_log = None

    aAdded_handlers = _setup_mpas_log_handlers(sFilename_log)
    try:
        return _create_mpas_mesh_impl(
            sFilename_output_in=sFilename_output_in,
            iFlag_global_in=iFlag_global_in,
            iFlag_save_mesh_in=iFlag_save_mesh_in,
            iFlag_run_jigsaw_in=iFlag_run_jigsaw_in,
            iFlag_antarctic_in=iFlag_antarctic_in,
            iFlag_arctic_in=iFlag_arctic_in,
            iFlag_fill_hole_in=iFlag_fill_hole_in,
            pBoundary_in=pBoundary_in,
            sFilename_mesh_boundary_in=sFilename_mesh_boundary_in,
            sWorkspace_jigsaw_in=sWorkspace_jigsaw_in,
            sFilename_mpas_mesh_netcdf_in=sFilename_mpas_mesh_netcdf_in,
            sFilename_jigsaw_mesh_netcdf_in=sFilename_jigsaw_mesh_netcdf_in,
            sFilename_land_ocean_mask_in=sFilename_land_ocean_mask_in,
            aConfig_jigsaw_in=aConfig_jigsaw_in,
            aFilename_river_network_in=aFilename_river_network_in,
            aFilename_watershed_boundary_in=aFilename_watershed_boundary_in,
            aFilename_lake_boundary_in=aFilename_lake_boundary_in,
            aFilename_coastline_in=aFilename_coastline_in,
            iFlag_read_mesh_in=iFlag_read_mesh_in,
            iFlag_generate_mesh_in=iFlag_generate_mesh_in,
            sFilename_log=sFilename_log,
        )
    finally:
        for pHandler in aAdded_handlers:
            logger.removeHandler(pHandler)
            pHandler.close()


def _create_mpas_mesh_impl(
    sFilename_output_in,
    iFlag_global_in=None,
    iFlag_save_mesh_in=None,
    iFlag_run_jigsaw_in=None,
    iFlag_antarctic_in=None,
    iFlag_arctic_in=None,
    iFlag_fill_hole_in=None,
    pBoundary_in=None,
    sFilename_mesh_boundary_in=None,
    sWorkspace_jigsaw_in=None,
    sFilename_mpas_mesh_netcdf_in=None,
    sFilename_jigsaw_mesh_netcdf_in=None,
    sFilename_land_ocean_mask_in=None,
    aConfig_jigsaw_in=None,
    aFilename_river_network_in=None,
    aFilename_watershed_boundary_in=None,
    aFilename_lake_boundary_in=None,
    aFilename_coastline_in=None,
    iFlag_read_mesh_in=None,
    iFlag_generate_mesh_in=None,
    sFilename_log=None,
):
    import netCDF4 as nc

    if iFlag_global_in is None:
        iFlag_global = 0
    else:
        iFlag_global = iFlag_global_in

    if iFlag_save_mesh_in is None:
        iFlag_save_mesh = 1
    else:
        iFlag_save_mesh = iFlag_save_mesh_in

    if iFlag_antarctic_in is None:
        iFlag_antarctic = 0
    else:
        iFlag_antarctic = iFlag_antarctic_in

    if iFlag_arctic_in is None:
        iFlag_arctic = 0
    else:
        iFlag_arctic = iFlag_arctic_in

    if sFilename_mpas_mesh_netcdf_in is None:
        print("This mesh file will be generated!")
    else:
        pass

    if pBoundary_in is not None:
        # for the reason that a geometry object will be crash if the associated dataset is closed, we must pass wkt string
        # https://gdal.org/api/python_gotchas.html
        pBoundary = ogr.CreateGeometryFromWkt(pBoundary_in)
    elif sFilename_mesh_boundary_in is not None and os.path.exists(
        sFilename_mesh_boundary_in
    ):
        from pyearthmesh.config.workflows.mpas_workflow import MPASWorkflow

        wkt = MPASWorkflow._boundary_wkt_from_geojson(sFilename_mesh_boundary_in)
        if wkt:
            pBoundary = ogr.CreateGeometryFromWkt(wkt)
        else:
            pBoundary = None
    else:
        pBoundary = None

    if os.path.exists(sFilename_output_in):
        os.remove(sFilename_output_in)

    iFlag_elevation_profile = 0
    iFlag_bed_elevation = 0
    iFlag_ice_thickness = 0

    pDriver_geojson = ogr.GetDriverByName("GeoJSON")
    pSpatial_reference_gcs = osr.SpatialReference()
    pSpatial_reference_gcs.ImportFromEPSG(4326)  # WGS84 lat/lon
    # geojson
    if iFlag_save_mesh == 1:
        pDataset = pDriver_geojson.CreateDataSource(sFilename_output_in)
        pLayer = pDataset.CreateLayer("cell", pSpatial_reference_gcs, ogr.wkbPolygon)
        # Add one attribute
        pLayer.CreateField(
            ogr.FieldDefn("cellid", ogr.OFTInteger64)
        )  # long type for high resolution
        pLayer.CreateField(
            ogr.FieldDefn("longitude", ogr.OFTReal)
        )  # long type for high resolution
        pLayer.CreateField(
            ogr.FieldDefn("latitude", ogr.OFTReal)
        )  # long type for high resolution
        pArea_field = ogr.FieldDefn("area", ogr.OFTReal)
        pArea_field.SetWidth(20)
        pArea_field.SetPrecision(2)
        pLayer.CreateField(pArea_field)

        pLayerDefn = pLayer.GetLayerDefn()
        pFeature = ogr.Feature(pLayerDefn)

    if iFlag_run_jigsaw_in == 1:
        from pyearthmesh.classes.meshconfig import JigsawConfig
        from pyearthmesh.meshes.unstructured.jigsaw.run_jigsaw import run_jigsaw

        if aConfig_jigsaw_in is None:
            aConfig_jigsaw_in = JigsawConfig().get_default_config()
        elif isinstance(aConfig_jigsaw_in, dict):
            default_config = JigsawConfig().get_default_config()
            default_config.update(aConfig_jigsaw_in)
            aConfig_jigsaw_in = default_config

        # Ensure jigsaw binary and environment paths are in PATH
        import sys

        sys_bin = os.path.join(sys.prefix, "bin")
        current_path = os.environ.get("PATH", "")
        if sys_bin not in current_path:
            os.environ["PATH"] = sys_bin + os.pathsep + current_path
            current_path = os.environ["PATH"]
        if sWorkspace_jigsaw_in and os.path.isdir(sWorkspace_jigsaw_in):
            if sWorkspace_jigsaw_in not in current_path:
                os.environ["PATH"] = sWorkspace_jigsaw_in + os.pathsep + current_path

        projector = [0.0, 0.0]
        geom, gprj, mesh, mprj = run_jigsaw(
            sWorkspace_jigsaw_in,
            projector,
            aConfig_in=aConfig_jigsaw_in,
            aFilename_river_network_in=aFilename_river_network_in,
            aFilename_watershed_boundary_in=aFilename_watershed_boundary_in,
            aFilename_lake_boundary_in=aFilename_lake_boundary_in,
            aFilename_coastline_in=aFilename_coastline_in,
        )

        # -------------------------------------- write output for ESM

        iFlag_mpas_tool = 1
        if iFlag_mpas_tool == 1:
            from pyearthmesh.meshes.unstructured.jigsaw.saveesm import saveesm

            sFilename_culled_mesh, sFilename_invert_mesh = saveesm(
                sWorkspace_jigsaw_in,
                geom,
                mesh,
                sFilename_jigsaw_mesh_netcdf_in=sFilename_jigsaw_mesh_netcdf_in,
                sFilename_land_ocean_mask_in=sFilename_land_ocean_mask_in,
            )
            print("The generated MPAS mesh is: ", sFilename_invert_mesh)
        else:
            # we will a new function to convert jigsaw mesh to mpas mesh11
            print("The algorithm is not completed yet")
            pass

        sFilename_mpas_mesh_netcdf_in = sFilename_invert_mesh

        pass
    else:
        # check whether the jigsaw mesh file exists
        if sFilename_jigsaw_mesh_netcdf_in:
            if os.path.exists(sFilename_jigsaw_mesh_netcdf_in):
                # can we use the jigsaw mesh to create the mpas mesh?
                pass
            else:
                print("JIGSAW mesh file does not exist!")
        if sFilename_mpas_mesh_netcdf_in and os.path.exists(
            sFilename_mpas_mesh_netcdf_in
        ):
            print("Reuse MPAS mesh file for mesh generation directly!")

    if not sFilename_mpas_mesh_netcdf_in or not os.path.exists(
        sFilename_mpas_mesh_netcdf_in
    ):
        print("Mesh file does not exist!")
        return

    pDatasets_in = nc.Dataset(sFilename_mpas_mesh_netcdf_in)
    netcdf_format = pDatasets_in.file_format
    # read new netcdf
    for sKey, aValue in pDatasets_in.variables.items():
        # we need to filter out unused grids based on mpas specs
        if sKey == "latCell":
            latCell0 = aValue
        else:
            pass
        if sKey == "lonCell":
            lonCell0 = aValue
        else:
            pass

        if sKey == "edgesOnCell":
            edgesOnCell0 = aValue
        else:
            pass

        if sKey == "cellsOnCell":
            cellsOnCell0 = aValue
        else:
            pass

        if sKey == "cellsOnEdge":
            cellsOnEdge0 = aValue
        else:
            pass

        if sKey == "verticesOnCell":
            verticesOnCell0 = aValue
        else:
            pass

        if sKey == "verticesOnEdge":
            verticesOnEdge0 = aValue
        else:
            pass

        if sKey == "indexToCellID":
            indexToCellID0 = aValue
        else:
            pass

        if sKey == "indexToEdgeID":
            indexToEdgeID0 = aValue
        else:
            pass

        if sKey == "indexToVertexID":
            indexToVertexID0 = aValue
        else:
            pass

        if sKey == "lonVertex":
            lonVertex0 = aValue
        else:
            pass

        if sKey == "latVertex":
            latVertex0 = aValue
        else:
            pass

        if sKey == "areaCell":
            areaCell0 = aValue
        else:
            pass

        if sKey == "bed_elevation":
            bed_elevation0 = aValue
            iFlag_bed_elevation = 1
        else:
            pass

        if sKey == "ice_thickness":
            ice_thickness0 = aValue
            iFlag_ice_thickness = 1
        else:
            pass

        if sKey == "areaCell":
            areaCell0 = aValue
        else:
            pass

        if sKey == "dcEdge":
            dcEdge0 = aValue
        else:
            pass

        if sKey == "bed_elevation_profile":
            iFlag_elevation_profile = 1
            bed_elevation_profile0 = aValue
        else:
            pass

    aLatitudeVertex = latVertex0[:] / math.pi * 180
    aLongitudeVertex = lonVertex0[:] / math.pi * 180
    # convert unit
    aLatitudeCell = latCell0[:] / math.pi * 180
    aLongitudeCell = lonCell0[:] / math.pi * 180
    aCellsOnCell = cellsOnCell0[:]
    # aCellOnEdge = cellsOnEdge0[:]
    aEdgesOnCell = edgesOnCell0[:]
    aVertexOnCell = verticesOnCell0[:]
    aVertexOnEdge0 = verticesOnEdge0[:]
    aIndexToCellID = indexToCellID0[:]
    # aIndexToEdgeID = indexToEdgeID0[:]
    # aIndexToVertexID = indexToVertexID0[:]
    if iFlag_bed_elevation == 1:
        aBed_elevation = bed_elevation0[:]
    if iFlag_ice_thickness == 1:
        aIce_thickness = ice_thickness0[:]
    aCellArea = areaCell0[:]
    aDcEdge = dcEdge0[:]
    if iFlag_elevation_profile == 1:
        aBed_elevation_profile = bed_elevation_profile0[:]  # elevation
    ncell = len(aIndexToCellID)
    aMpas = list()
    aMpas_dict = dict()
    lCellIndex = 0
    n_skipped = 0

    aLongitudeCell_180 = convert_360_to_180(aLongitudeCell)
    aLongitudeVertex_180 = convert_360_to_180(aLongitudeVertex)

    # add a mpas cell into a list
    def add_cell_into_list(
        aList, i, lCellID, dArea, dElevation_mean, dElevation_profile0, aCoords_gcs
    ):
        iFlag_success = 1
        dLongitude_center = float(aLongitudeCell_180[i])
        dLatitude_center = float(aLatitudeCell[i])
        if dLongitude_center > 180:
            logger.warning(
                "MPAS cell lCellID=%s (index=%d, lon=%.6f, lat=%.6f): longitude > 180",
                lCellID,
                i,
                dLongitude_center,
                dLatitude_center,
            )
        # vertex
        aCellOnCellIndex = np.array(aCellsOnCell[i, :])
        aEdgesOnCellIndex = np.array(aEdgesOnCell[i, :])
        aVertexOnCellIndex = np.array(aVertexOnCell[i, :])
        dummy0 = np.where(aVertexOnCellIndex > 0)
        aVertexIndex = aVertexOnCellIndex[dummy0]
        if len(aVertexIndex) != len(set(aVertexIndex)):
            logger.warning(
                "Skipping MPAS cell lCellID=%s (index=%d, center=POINT (%.6f %.6f)): "
                "duplicates found in aVertexIndex; wkt=%s",
                lCellID,
                i,
                dLongitude_center,
                dLatitude_center,
                _format_vertices_wkt(aCoords_gcs[:, 0], aCoords_gcs[:, 1]),
            )
            iFlag_success = 0
            return iFlag_success, aList

        dummy1 = np.where(aEdgesOnCellIndex > 0)
        aEdgeIndex = aEdgesOnCellIndex[dummy1]
        if len(aEdgeIndex) != len(set(aEdgeIndex)):
            logger.warning(
                "Skipping MPAS cell lCellID=%s (index=%d, center=POINT (%.6f %.6f)): "
                "duplicates found in aEdgeIndex; wkt=%s",
                lCellID,
                i,
                dLongitude_center,
                dLatitude_center,
                _format_vertices_wkt(aCoords_gcs[:, 0], aCoords_gcs[:, 1]),
            )
            iFlag_success = 0
            return iFlag_success, aList

        dummy2 = np.where(aCellOnCellIndex > 0)
        aNeighborIndex = (aCellOnCellIndex[dummy2]).astype(int)
        aVertexIndexOnEdge = np.array(aVertexOnEdge0[aEdgeIndex - 1, :]).astype(int)

        # check dimensions are consistent
        if len(aVertexIndex) == len(aEdgeIndex) and len(aEdgeIndex) == len(
            aVertexIndexOnEdge
        ):
            try:
                pmpas = convert_gcs_attributes_to_meshcell(
                    4,
                    dLongitude_center,
                    dLatitude_center,
                    aCoords_gcs,
                    aVertexIndex,
                    aEdgeIndex,
                    aVertexIndexOnEdge,
                )
            except ValueError as exc:
                logger.warning(
                    "Skipping MPAS cell lCellID=%s (index=%d, center=POINT (%.6f %.6f)): %s; wkt=%s",
                    lCellID,
                    i,
                    dLongitude_center,
                    dLatitude_center,
                    exc,
                    _format_vertices_wkt(aCoords_gcs[:, 0], aCoords_gcs[:, 1]),
                )
                iFlag_success = 0
                return iFlag_success, aList
            if pmpas is None:
                logger.warning(
                    "Skipping MPAS cell lCellID=%s (index=%d, center=POINT (%.6f %.6f)): "
                    "failed to construct mesh cell; wkt=%s",
                    lCellID,
                    i,
                    dLongitude_center,
                    dLatitude_center,
                    _format_vertices_wkt(aCoords_gcs[:, 0], aCoords_gcs[:, 1]),
                )
                iFlag_success = 0
                return iFlag_success, aList
            pmpas.dArea = dArea
            pmpas.calculate_edge_length()
            pmpas.dLength_flowline = pmpas.dLength  # Default
            pmpas.lCellID = lCellID
            pmpas.dElevation_mean = dElevation_mean
            pmpas.dElevation_profile0 = dElevation_profile0
            # now setup the neighbor information
            pmpas.aNeighbor = aNeighborIndex
            pmpas.nNeighbor = len(aNeighborIndex)
            if (
                pmpas.nNeighbor != pmpas.nVertex
            ):  # this cell is next to the ocean boundary
                pmpas.nNeighbor_land = pmpas.nNeighbor
                pmpas.nNeighbor_ocean = pmpas.nVertex - pmpas.nNeighbor
                pmpas.aNeighbor_land = aNeighborIndex
                pmpas.nNeighbor_land = len(aNeighborIndex)
            else:  # this cell is not at the the land-ocean mask coastal line
                pmpas.nNeighbor_land = pmpas.nNeighbor
                pmpas.nNeighbor_ocean = 0
                pmpas.aNeighbor_land = aNeighborIndex
                pmpas.nNeighbor_land = len(aNeighborIndex)

            aDistance = list()
            for j in range(pmpas.nNeighbor):
                # find shared edge
                lEdgeID = aEdgeIndex[j]
                lIndex = lEdgeID - 1
                dDistance = aDcEdge[lIndex]
                aDistance.append(dDistance)
                pass

            # this contains all the original mpas neighbor distance
            pmpas.aNeighbor_distance = aDistance
            aList.append(pmpas)
            return iFlag_success, aList
        else:
            logger.warning(
                "Skipping MPAS cell lCellID=%s (index=%d, center=POINT (%.6f %.6f)): "
                "len(aVertexIndex) != len(aVertexIndexOnEdge); wkt=%s",
                lCellID,
                i,
                dLongitude_center,
                dLatitude_center,
                _format_vertices_wkt(aCoords_gcs[:, 0], aCoords_gcs[:, 1]),
            )
            # we will not add this cell if something is wrong
            iFlag_success = 0
            return iFlag_success, aList

    if iFlag_antarctic == 1:  # use potentiometric
        # if it is antarctic, we dont need the boundary
        for i in range(ncell):
            # center
            dLongitude_center = float(aLongitudeCell_180[i])
            dLatitude_center = float(aLatitudeCell[i])
            if dLatitude_center >= -60:
                continue
            aVertexOnCellIndex = np.array(aVertexOnCell[i, :])
            dummy0 = np.where(aVertexOnCellIndex > 0)
            aVertexIndex = aVertexOnCellIndex[dummy0]
            aLonVertex = aLongitudeVertex_180[aVertexIndex - 1]
            aLatVertex = aLatitudeVertex[aVertexIndex - 1]
            nVertex = len(aLonVertex)
            if nVertex < 3:
                lCellID = int(aIndexToCellID[i])
                logger.warning(
                    "Skipping MPAS cell lCellID=%s (index=%d, lon=%.6f, lat=%.6f, nVertex=%d): "
                    "nVertex < 3; wkt=%s",
                    lCellID,
                    i,
                    dLongitude_center,
                    dLatitude_center,
                    nVertex,
                    _format_vertices_wkt(aLonVertex, aLatVertex),
                )
                n_skipped += 1
                continue
            # first check if it is within the boundary
            iFlag = False
            ring = ogr.Geometry(ogr.wkbLinearRing)
            aCoords_gcs = np.full((nVertex, 2), -9999.0, dtype=float)
            for j in range(nVertex):
                x1 = aLonVertex[j]
                y1 = aLatVertex[j]
                ring.AddPoint(x1, y1)
                aCoords_gcs[j, 0] = x1
                aCoords_gcs[j, 1] = y1
                pass

            # close the ring
            ring.CloseRings()
            pPolygon = ogr.Geometry(ogr.wkbPolygon)
            pPolygon.AddGeometry(ring)

            if dLatitude_center < -60:
                iFlag = True
            else:
                iFlag = False
                pass

            if iFlag == True:
                # check polygon
                bValid, sReason = _validate_geometry(pPolygon)
                if not bValid:
                    lCellID = int(aIndexToCellID[i])
                    logger.warning(
                        "Skipping MPAS cell lCellID=%s (index=%d, lon=%.6f, lat=%.6f, nVertex=%d): "
                        "invalid polygon (%s); wkt=%s",
                        lCellID,
                        i,
                        dLongitude_center,
                        dLatitude_center,
                        nVertex,
                        sReason,
                        _format_vertices_wkt(aLonVertex, aLatVertex),
                    )
                    n_skipped += 1
                    continue

                lCellID = int(aIndexToCellID[i])
                if iFlag_bed_elevation == 1:
                    dElevation_mean = float(aBed_elevation[i])
                else:
                    dElevation_mean = 0.0  # -9999
                if iFlag_elevation_profile == 1:
                    dElevation_profile0 = float(aBed_elevation_profile[i, 0])
                else:
                    dElevation_profile0 = 0.0  # -9999
                if iFlag_ice_thickness == 1:
                    dThickness_ice = float(aIce_thickness[i])
                else:
                    dThickness_ice = 0.0  # -9999
                dArea = float(aCellArea[i])

                # then check if it is ice free

                if dThickness_ice > 0:
                    # use potentiometric
                    dElevation_mean = calculate_potentiometric(
                        dElevation_mean, dThickness_ice
                    )
                    dElevation_profile0 = calculate_potentiometric(
                        dElevation_profile0, dThickness_ice
                    )

                # call function to add the cell
                iFlag_success, aMpas = add_cell_into_list(
                    aMpas,
                    i,
                    lCellID,
                    dArea,
                    dElevation_mean,
                    dElevation_profile0,
                    aCoords_gcs,
                )
                if iFlag_success == 1:
                    aMpas_dict[lCellID] = lCellIndex
                    lCellIndex = lCellIndex + 1
                    # save mesh cell
                    if iFlag_save_mesh == 1:
                        pPolygon.FlattenTo2D()
                        pFeature.SetGeometry(pPolygon)
                        pFeature.SetField("cellid", int(lCellID))
                        pFeature.SetField("longitude", dLongitude_center)
                        pFeature.SetField("latitude", dLatitude_center)
                        pFeature.SetField("area", dArea)

                        pLayer.CreateFeature(pFeature)
                else:
                    n_skipped += 1
    else:
        if iFlag_arctic == 1:  # for arctic only
            for i in range(ncell):
                # center
                dLongitude_center = float(aLongitudeCell_180[i])
                dLatitude_center = float(aLatitudeCell[i])
                if dLatitude_center <= 55.0:
                    continue
                aVertexOnCellIndex = np.array(aVertexOnCell[i, :])
                dummy0 = np.where(aVertexOnCellIndex > 0)
                aVertexIndex = aVertexOnCellIndex[dummy0]
                aLonVertex = aLongitudeVertex_180[aVertexIndex - 1]
                aLatVertex = aLatitudeVertex[aVertexIndex - 1]
                nVertex = len(aLonVertex)
                if nVertex < 3:
                    lCellID = int(aIndexToCellID[i])
                    logger.warning(
                        "Skipping MPAS cell lCellID=%s (index=%d, lon=%.6f, lat=%.6f, nVertex=%d): "
                        "nVertex < 3; wkt=%s",
                        lCellID,
                        i,
                        dLongitude_center,
                        dLatitude_center,
                        nVertex,
                        _format_vertices_wkt(aLonVertex, aLatVertex),
                    )
                    n_skipped += 1
                    continue
                # first check if it is within the boundary
                iFlag = False
                ring = ogr.Geometry(ogr.wkbLinearRing)
                aCoords_gcs = np.full((nVertex, 2), -9999.0, dtype=float)
                for j in range(nVertex):
                    x1 = aLonVertex[j]
                    y1 = aLatVertex[j]
                    ring.AddPoint(x1, y1)
                    aCoords_gcs[j, 0] = x1
                    aCoords_gcs[j, 1] = y1
                    pass

                ring.CloseRings()
                pPolygon = ogr.Geometry(ogr.wkbPolygon)
                pPolygon.AddGeometry(ring)

                if dLatitude_center > 55.0:
                    iFlag = True
                else:
                    iFlag = False
                    pass

                if iFlag == True:
                    bValid, sReason = _validate_geometry(pPolygon)
                    if not bValid:
                        lCellID = int(aIndexToCellID[i])
                        logger.warning(
                            "Skipping MPAS cell lCellID=%s (index=%d, lon=%.6f, lat=%.6f, nVertex=%d): "
                            "invalid polygon (%s); wkt=%s",
                            lCellID,
                            i,
                            dLongitude_center,
                            dLatitude_center,
                            nVertex,
                            sReason,
                            _format_vertices_wkt(aLonVertex, aLatVertex),
                        )
                        n_skipped += 1
                        continue

                    lCellID = int(aIndexToCellID[i])
                    if iFlag_bed_elevation == 1:
                        dElevation_mean = float(aBed_elevation[i])
                    else:
                        dElevation_mean = 0.0  # -9999
                    if iFlag_elevation_profile == 1:
                        dElevation_profile0 = float(aBed_elevation_profile[i, 0])
                    else:
                        dElevation_profile0 = 0.0  # -9999
                    if iFlag_ice_thickness == 1:
                        dThickness_ice = float(aIce_thickness[i])
                    else:
                        dThickness_ice = 0.0  # -9999
                    dArea = float(aCellArea[i])
                    # then check if it is ice free
                    if dThickness_ice > 0:
                        # use potentiometric
                        dElevation_mean = calculate_potentiometric(
                            dElevation_mean, dThickness_ice
                        )
                        dElevation_profile0 = calculate_potentiometric(
                            dElevation_profile0, dThickness_ice
                        )

                    # call function to add the cell
                    iFlag_success, aMpas = add_cell_into_list(
                        aMpas,
                        i,
                        lCellID,
                        dArea,
                        dElevation_mean,
                        dElevation_profile0,
                        aCoords_gcs,
                    )
                    if iFlag_success == 1:
                        aMpas_dict[lCellID] = lCellIndex
                        lCellIndex = lCellIndex + 1
                        # save mesh cell
                        if iFlag_save_mesh == 1:
                            pPolygon.FlattenTo2D()
                            pFeature.SetGeometry(pPolygon)
                            pFeature.SetField("cellid", int(lCellID))
                            pFeature.SetField("longitude", dLongitude_center)
                            pFeature.SetField("latitude", dLatitude_center)
                            pFeature.SetField("area", dArea)

                            pLayer.CreateFeature(pFeature)
                    else:
                        n_skipped += 1
            pass
        else:
            pBoundary_env = (
                pBoundary.GetEnvelope()
                if (iFlag_global == 0 and pBoundary is not None)
                else None
            )
            for i in range(ncell):
                dLongitude_center = float(aLongitudeCell_180[i])
                dLatitude_center = float(aLatitudeCell[i])
                if iFlag_global == 1 and (
                    dLatitude_center < -60 or dLatitude_center > 85
                ):
                    continue
                # vertex
                aVertexOnCellIndex = np.array(aVertexOnCell[i, :])
                dummy0 = np.where(aVertexOnCellIndex > 0)
                aVertexIndex = aVertexOnCellIndex[dummy0]
                aLonVertex = aLongitudeVertex_180[aVertexIndex - 1]
                aLatVertex = aLatitudeVertex[aVertexIndex - 1]
                nVertex = len(aLonVertex)
                if pBoundary_env is not None:
                    b_lon_min, b_lon_max, b_lat_min, b_lat_max = pBoundary_env
                    if nVertex > 0:
                        c_lon_min = min(dLongitude_center, float(np.min(aLonVertex)))
                        c_lon_max = max(dLongitude_center, float(np.max(aLonVertex)))
                        c_lat_min = min(dLatitude_center, float(np.min(aLatVertex)))
                        c_lat_max = max(dLatitude_center, float(np.max(aLatVertex)))
                    else:
                        c_lon_min = c_lon_max = dLongitude_center
                        c_lat_min = c_lat_max = dLatitude_center
                    if (c_lon_max - c_lon_min) <= 100 and (
                        c_lon_max < b_lon_min
                        or c_lon_min > b_lon_max
                        or c_lat_max < b_lat_min
                        or c_lat_min > b_lat_max
                    ):
                        continue
                if nVertex < 3:
                    if iFlag_global == 0 and not _cell_intersects_boundary(
                        dLongitude_center,
                        dLatitude_center,
                        aLonVertex,
                        aLatVertex,
                        pBoundary,
                    ):
                        continue
                    lCellID = int(aIndexToCellID[i])
                    logger.warning(
                        "Skipping MPAS cell lCellID=%s (index=%d, lon=%.6f, lat=%.6f, nVertex=%d): "
                        "nVertex < 3; wkt=%s",
                        lCellID,
                        i,
                        dLongitude_center,
                        dLatitude_center,
                        nVertex,
                        _format_vertices_wkt(aLonVertex, aLatVertex),
                    )
                    n_skipped += 1
                    continue
                # first check if it is within the boundary
                ring = ogr.Geometry(ogr.wkbLinearRing)
                aCoords_gcs = np.full((nVertex, 2), -9999.0, dtype=float)
                for j in range(nVertex):
                    x1 = aLonVertex[j]
                    y1 = aLatVertex[j]
                    ring.AddPoint(x1, y1)
                    aCoords_gcs[j, 0] = x1
                    aCoords_gcs[j, 1] = y1
                    pass

                x1 = aLonVertex[0]
                y1 = aLatVertex[0]
                ring.AddPoint(x1, y1)  # double check
                pPolygon = ogr.Geometry(ogr.wkbPolygon)
                pPolygon.AddGeometry(ring)

                # check within first
                dLon_min = np.min(aCoords_gcs[:, 0])
                dLon_max = np.max(aCoords_gcs[:, 0])
                iFlag_debug = 0
                if iFlag_global == 1:
                    if dLatitude_center >= -60:
                        if dLatitude_center > 85:  # exclude the north pole as well
                            iFlag = False
                            continue
                        else:
                            if np.abs(dLon_min - dLon_max) > 100:
                                # this polygon cross international date line
                                # now split this polygon into two parts and check separately
                                aCoords_gcs_split = (
                                    split_international_date_line_polygon_coordinates(
                                        aCoords_gcs
                                    )
                                )
                                # create a multiple polygon to replace the original one
                                pMultiPolygon = ogr.Geometry(ogr.wkbMultiPolygon)
                                for aCoords_gcs_part in aCoords_gcs_split:
                                    nVertex_part = aCoords_gcs_part.shape[0]
                                    ring_part = ogr.Geometry(ogr.wkbLinearRing)
                                    for j in range(nVertex_part):
                                        x1 = aCoords_gcs_part[j, 0]
                                        y1 = aCoords_gcs_part[j, 1]
                                        ring_part.AddPoint(x1, y1)
                                    ring_part.CloseRings()
                                    pPolygon_part = ogr.Geometry(ogr.wkbPolygon)
                                    pPolygon_part.AddGeometry(ring_part)
                                    pMultiPolygon.AddGeometry(pPolygon_part)
                                # then check within
                                bValid, sReason = _validate_geometry(pMultiPolygon)
                                if not bValid:
                                    lCellID = int(aIndexToCellID[i])
                                    logger.warning(
                                        "Skipping MPAS cell lCellID=%s (index=%d, lon=%.6f, lat=%.6f, nVertex=%d): "
                                        "invalid multipolygon (%s); wkt=%s",
                                        lCellID,
                                        i,
                                        dLongitude_center,
                                        dLatitude_center,
                                        nVertex,
                                        sReason,
                                        _format_vertices_wkt(aLonVertex, aLatVertex),
                                    )
                                    n_skipped += 1
                                    continue
                                else:
                                    # replace original polygon
                                    pPolygon = pMultiPolygon
                                    pass
                            else:
                                iFlag = True
                    else:
                        iFlag = False  # remove antiarctic from global mesh for now
                        continue
                else:
                    iFlag = False
                    if (
                        np.abs(dLon_min - dLon_max) > 100
                    ):  # this polygon cross international date line
                        # need some attention here
                        pass
                    else:
                        bValid, sReason = _validate_geometry(pPolygon)
                        if not bValid:
                            if not _cell_intersects_boundary(
                                dLongitude_center,
                                dLatitude_center,
                                aLonVertex,
                                aLatVertex,
                                pBoundary,
                            ):
                                continue
                            lCellID = int(aIndexToCellID[i])
                            logger.warning(
                                "Skipping MPAS cell lCellID=%s (index=%d, lon=%.6f, lat=%.6f, nVertex=%d): "
                                "invalid polygon (%s); wkt=%s",
                                lCellID,
                                i,
                                dLongitude_center,
                                dLatitude_center,
                                nVertex,
                                sReason,
                                _format_vertices_wkt(aLonVertex, aLatVertex),
                            )
                            n_skipped += 1
                            continue
                        else:
                            if pPolygon.Within(pBoundary):
                                iFlag = True
                            else:
                                # then check intersection
                                if pPolygon.Intersects(pBoundary):
                                    iFlag = True

                if iFlag == True:
                    lCellID = int(aIndexToCellID[i])
                    if iFlag_bed_elevation == 1:
                        dElevation_mean = float(aBed_elevation[i])
                    else:
                        dElevation_mean = 0.0  # -9999
                    if iFlag_elevation_profile == 1:
                        dElevation_profile0 = float(aBed_elevation_profile[i, 0])
                    else:
                        dElevation_profile0 = 0.0
                    if iFlag_ice_thickness == 1:
                        dThickness_ice = float(aIce_thickness[i])
                    else:
                        dThickness_ice = 0.0  # -9999

                    # then check if it is ice free
                    if dThickness_ice > 0:
                        # use potentiometric
                        dElevation_mean = calculate_potentiometric(
                            dElevation_mean, dThickness_ice
                        )
                        if iFlag_elevation_profile == 1:
                            dElevation_profile0 = calculate_potentiometric(
                                dElevation_profile0, dThickness_ice
                            )

                    dArea = float(aCellArea[i])
                    # then check if it is ice free
                    # if iFlag_remove_ice == 1:
                    #    if dThickness_ice > 0 :
                    #        continue
                    #    else:
                    #        pass
                    # else:
                    #    pass
                    # call function to add the cell
                    iFlag_success, aMpas = add_cell_into_list(
                        aMpas,
                        i,
                        lCellID,
                        dArea,
                        dElevation_mean,
                        dElevation_profile0,
                        aCoords_gcs,
                    )
                    if iFlag_success == 1:
                        aMpas_dict[lCellID] = lCellIndex
                        lCellIndex = lCellIndex + 1
                        # save mesh cell
                        if iFlag_save_mesh == 1:
                            pPolygon.FlattenTo2D()
                            dLongitude_center = float(aLongitudeCell_180[i])
                            dLatitude_center = float(aLatitudeCell[i])
                            pFeature.SetGeometry(pPolygon)
                            pFeature.SetField("cellid", int(lCellID))
                            pFeature.SetField("longitude", dLongitude_center)
                            pFeature.SetField("latitude", dLatitude_center)
                            pFeature.SetField("area", dArea)

                            pLayer.CreateFeature(pFeature)
                    else:
                        n_skipped += 1

    # close the dataset
    if iFlag_save_mesh == 1:
        pFeature = None
        pLayer = None
        pDataset = None

        try:
            sFilename_parquet = os.path.splitext(sFilename_output_in)[0] + ".parquet"
            from pyearth.toolbox.conversion.convert_vector_format import (
                convert_vector_format,
            )

            convert_vector_format(sFilename_output_in, sFilename_parquet)
        except Exception:
            pass

    # for maps we need to clean some cell because they were not actually in the domain
    # besides, we need to add some small holes back
    # to do this, we need two steps.
    if iFlag_global == 1:
        aMpas_out = aMpas
    else:
        aMpas_out = list()
        ncell = len(aMpas)
        # still need to get rid cell that are not in the domain
        for pCell in aMpas:
            aNeighbor = pCell.aNeighbor
            aNeighbor_land_update = list()
            for lNeighbor in aNeighbor:
                if lNeighbor in aMpas_dict:
                    aNeighbor_land_update.append(lNeighbor)
            # for latlon, there is no ocean concept
            pCell.aNeighbor = aNeighbor_land_update
            pCell.nNeighbor = len(aNeighbor_land_update)
            pCell.aNeighbor_land = aNeighbor_land_update
            pCell.nNeighbor_land = len(aNeighbor_land_update)
            pCell.nNeighbor_ocean = pCell.nVertex - pCell.nNeighbor_land
            aMpas_out.append(pCell)

    if n_skipped > 0:
        if sFilename_log:
            logger.warning(
                "Skipped %d invalid MPAS cell(s) during mesh creation (log saved to: %s)",
                n_skipped,
                sFilename_log,
            )
        else:
            logger.warning(
                "Skipped %d invalid MPAS cell(s) during mesh creation",
                n_skipped,
            )

    return aMpas_out
