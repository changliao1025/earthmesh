"""Centralized mesh boundary determination and mesh generation module.

Unifies boundary resolution and mesh instantiation across all structured and
unstructured mesh types supported by PyEarthMesh (Hexagon, Square, LatLon, MPAS,
DGGRID, Triangular, TIN).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import numpy as np
from osgeo import ogr
from pyearth.gis.gdal.gdal_check_file_type import gdal_check_file_type
from pyearth.gis.gdal.read.raster.gdal_get_raster_spatial_reference import (
    gdal_get_raster_spatial_reference_wkt,
)
from pyearth.gis.gdal.read.raster.gdal_read_raster_file import gdal_read_raster_file
from pyearth.gis.gdal.read.vector.gdal_get_vector_spatial_reference import (
    gdal_get_vector_spatial_reference_wkt,
)
from pyearth.gis.spatialref.convert_between_degree_and_meter import (
    degree_to_meter,
    meter_to_degree,
)
from pyearth.gis.spatialref.reproject_coordinates import reproject_coordinates

from pyearthmesh.meshes.structured.cubicsphere.create_cubicsphere_mesh import (
    create_cubicsphere_mesh,
)
from pyearthmesh.meshes.structured.dggs.dggrid.create_dggrid_mesh import (
    create_dggrid_mesh,
)
from pyearthmesh.meshes.structured.hexagon.create_hexagon_mesh import (
    create_hexagon_mesh,
)
from pyearthmesh.meshes.structured.latlon.create_latlon_mesh import (
    create_latlon_mesh,
)
from pyearthmesh.meshes.structured.square.create_square_mesh import (
    create_square_mesh,
)
from pyearthmesh.meshes.structured.triangular.create_triangular_mesh import (
    create_triangular_mesh,
)
from pyearthmesh.meshes.unstructured.mpas.create_mpas_mesh import (
    create_mpas_mesh,
)
from pyearthmesh.meshes.unstructured.tin.create_tin_mesh import (
    create_tin_mesh,
)

logger = logging.getLogger(__name__)

MESH_TYPE_MAP: dict[str | int, str] = {
    1: "hexagon",
    2: "square",
    3: "latlon",
    4: "mpas",
    5: "dggrid",
    6: "triangular",
    7: "tin",
    8: "cubicsphere",
    9: "healpix",
    10: "isea",
    11: "rhealpix",
    "hexagon": "hexagon",
    "square": "square",
    "latlon": "latlon",
    "mpas": "mpas",
    "dggrid": "dggrid",
    "triangular": "triangular",
    "tin": "tin",
    "cubicsphere": "cubicsphere",
    "healpix": "healpix",
    "isea": "isea",
    "rhealpix": "rhealpix",
}


MESH_TYPE_TO_ID: dict[str, int] = {
    "hexagon": 1,
    "square": 2,
    "latlon": 3,
    "mpas": 4,
    "dggrid": 5,
    "triangular": 6,
    "structured_tin": 6,
    "tin": 7,
    "unstructured_tin": 7,
    "cubicsphere": 8,
    "healpix": 9,
    "isea": 10,
    "rhealpix": 11,
}

_JIGSAW_PATH_KEYS: tuple[str, ...] = (
    "sFilename_river_network_vector",
    "sFilename_river_network_raster",
    "sFilename_watershed_boundary_vector",
    "sFilename_watershed_boundary_raster",
    "sFilename_coastline_vector",
    "sFilename_coastline_raster",
    "sFilename_lake_boundary_vector",
    "sFilename_lake_boundary_raster",
    "sFilename_dam_vector",
    "sFilename_dam_raster",
    "sFilename_city_vector",
    "sFilename_city_raster",
)


def _extract_param(source: Any, key: str, default: Any = None, **overrides: Any) -> Any:
    """Read a parameter from overrides, a dict, or an object (with ``aConfig_mesh`` fallback)."""
    if key in overrides and overrides[key] is not None:
        return overrides[key]
    if isinstance(source, dict):
        return source.get(key, default)
    if hasattr(source, "__dict__") and not isinstance(source, (str, int, dict)):
        if hasattr(source, key):
            val = getattr(source, key)
            if val is not None:
                return val
        mesh_cfg = getattr(source, "aConfig_mesh", None)
        if isinstance(mesh_cfg, dict) and key in mesh_cfg:
            return mesh_cfg[key]
        return getattr(source, key, default)
    return default


def _set_param(target: Any, key: str, value: Any) -> None:
    """Write a resolved parameter back to a dict or object (syncing ``aConfig_mesh``)."""
    if isinstance(target, dict):
        target[key] = value
    elif hasattr(target, "__dict__") and not isinstance(target, (str, int, dict)):
        mesh_cfg = getattr(target, "aConfig_mesh", None)
        if isinstance(mesh_cfg, dict):
            mesh_cfg[key] = value
            if hasattr(target, key):
                setattr(target, key, value)
        else:
            setattr(target, key, value)


def resolve_mesh_type(raw_mesh_type: str | int) -> tuple[int, str]:
    """Normalize a mesh type name or numeric ID to ``(iMesh_type, sMesh_type)``."""
    if isinstance(raw_mesh_type, str):
        key: str | int = raw_mesh_type.lower()
    else:
        key = raw_mesh_type
    if key in MESH_TYPE_MAP:
        name = MESH_TYPE_MAP[key]
        return MESH_TYPE_TO_ID[name], name
    if isinstance(key, str) and key in MESH_TYPE_TO_ID:
        mesh_id = MESH_TYPE_TO_ID[key]
        return mesh_id, MESH_TYPE_MAP[mesh_id]
    raise ValueError(f"Unsupported mesh type: {raw_mesh_type}")


def _resolve_jigsaw_config(case_or_config: Any) -> dict[str, Any]:
    """Resolve ``aConfig_jigsaw`` from file path, dict, or defaults and backfill paths."""
    cfg: dict[str, Any] | None = None
    jigsaw_file = _extract_param(case_or_config, "sFilename_jigsaw_configuration")
    if jigsaw_file and isinstance(jigsaw_file, (str, Path)):
        candidate = Path(jigsaw_file)
        if not candidate.is_file():
            model_cfg = _extract_param(case_or_config, "sFilename_model_configuration")
            if model_cfg:
                rel = Path(model_cfg).parent / candidate
                for alt in (rel, rel.with_suffix(".yaml"), rel.with_suffix(".yml")):
                    if alt.is_file():
                        candidate = alt
                        break
        if candidate.is_file():
            try:
                from pyearthmesh.config.config_manager import load_configuration

                loaded = load_configuration(str(candidate))
                if isinstance(loaded, dict):
                    cfg = loaded
            except Exception as exc:
                logger.warning(
                    "Failed to load JIGSAW configuration %s: %s", candidate, exc
                )

    if cfg is None:
        raw_jigsaw = _extract_param(case_or_config, "aConfig_jigsaw") or _extract_param(
            case_or_config, "jigsaw"
        )
        if isinstance(raw_jigsaw, dict):
            cfg = raw_jigsaw
        else:
            from pyearthmesh.classes.meshconfig import JigsawConfig

            cfg = JigsawConfig().get_default_config()

    for key in _JIGSAW_PATH_KEYS:
        if not cfg.get(key):
            val = _extract_param(case_or_config, key)
            if val:
                cfg[key] = val

    return cfg


def setup_mesh_binaries(case_or_config: Any) -> dict[str, str]:
    """Create external mesh tool workspaces and locate/copy ``jigsaw`` or ``dggrid`` binaries.

    Returns a dictionary mapping tool names (``"jigsaw"``, ``"dggrid"``) to their
    prepared workspace paths. Also writes ``sWorkspace_jigsaw`` and
    ``sWorkspace_dggrid`` back to ``case_or_config``.
    """
    import platform
    import shutil
    import stat
    import sys

    workspaces: dict[str, str] = {}
    base_output = _extract_param(case_or_config, "sWorkspace_output", "./output")
    standalone = int(bool(_extract_param(case_or_config, "iFlag_standalone", 1)))
    user_provided = int(
        bool(_extract_param(case_or_config, "iFlag_user_provided_binary", 0))
    )
    system = platform.system()

    def _prepare_tool(tool: str, user_bin: str | None, clean: bool) -> str | None:
        if standalone == 1:
            ws = os.path.join(str(base_output), tool)
        else:
            ws = os.path.abspath(os.path.join(str(base_output), "..", tool))
        if clean and os.path.exists(ws):
            shutil.rmtree(ws)
        Path(ws).mkdir(parents=True, exist_ok=True)
        _set_param(case_or_config, f"sWorkspace_{tool}", ws)
        workspaces[tool] = ws

        exe_name = f"{tool}.exe" if system == "Windows" else tool
        src_bin: str | None = None
        if user_provided == 1 and user_bin and os.path.isfile(user_bin):
            src_bin = user_bin
        else:
            if tool == "jigsaw" and system == "Windows":
                logger.error(
                    "Windows system is not supported for jigsaw mesh generation!"
                )
                return None
            search_paths = list(os.environ.get("PATH", "").split(os.pathsep))
            sys_bin = os.path.join(sys.prefix, "bin")
            if sys_bin not in search_paths:
                search_paths.append(sys_bin)
            for folder in search_paths:
                candidate = os.path.join(folder, exe_name)
                if os.path.isfile(candidate):
                    logger.info("Found %s binary at: %s", tool, candidate)
                    src_bin = candidate
                    break

        if not src_bin:
            logger.warning("%s binary not found in system path.", tool)
            return None

        dst_bin = os.path.join(ws, tool)
        shutil.copy2(src_bin, dst_bin)
        os.chmod(dst_bin, stat.S_IREAD | stat.S_IWRITE | stat.S_IXUSR)
        if tool == "jigsaw":
            current_path = os.environ.get("PATH", "")
            if ws not in current_path.split(os.pathsep):
                os.environ["PATH"] = ws + os.pathsep + current_path
        return dst_bin

    if int(bool(_extract_param(case_or_config, "iFlag_run_jigsaw", 0))) == 1:
        _prepare_tool(
            "jigsaw",
            _extract_param(case_or_config, "sFilename_jigsaw_bin"),
            clean=False,
        )

    if int(bool(_extract_param(case_or_config, "iFlag_run_dggrid", 0))) == 1:
        _prepare_tool(
            "dggrid",
            _extract_param(case_or_config, "sFilename_dggrid"),
            clean=True,
        )

    return workspaces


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


def check_mesh_parameters(
    case_or_config: Any,
    *,
    strict: bool = False,
    expect_coastline_file: bool | None = None,
) -> dict[str, list[str]]:
    """Validate mesh boundary, coastline mask, and mesh-generation parameters.

    Designed so upstream callers (e.g. ``pyflowline``) can pass their config
    dict or case object directly without duplicating boundary or coastline
    checks. Does not fall back from a missing coastline mask to
    ``sFilename_mesh_boundary``; instead, when ``iFlag_land_ocean_mask == 1``
    and ``sFilename_coastline_boundary`` is missing or unset (outside
    ``expect_coastline_file=True``), emits a warning and enables
    ``iFlag_preprocess_coastline = 1`` so preprocessing downloads from Natural
    Earth by default.

    Parameters
    ----------
    case_or_config : Any
        Case object or configuration dictionary.
    strict : bool, default=False
        If True, raise ``ValueError`` when any validation error is found.
    expect_coastline_file : bool | None, default=None
        Whether to require the coastline/land-ocean mask file to exist on disk.
        When ``True`` (e.g. inside :func:`generate_mesh`), a missing coastline
        file on an unstructured mesh that uses masking is recorded as an error.
        Otherwise, a missing/unset file warns and enables
        ``iFlag_preprocess_coastline = 1``.

    Returns
    -------
    dict[str, list[str]]
        Dictionary with ``"warnings"`` and ``"errors"`` message lists.
    """
    warnings: list[str] = []
    errors: list[str] = []

    mesh_type_name: str | None = None
    raw_mesh_type = _extract_param(case_or_config, "sMesh_type") or _extract_param(
        case_or_config, "iMesh_type"
    )
    if raw_mesh_type is not None:
        try:
            mesh_type_id, mesh_type_name = resolve_mesh_type(raw_mesh_type)
            _set_param(case_or_config, "iMesh_type", mesh_type_id)
            _set_param(case_or_config, "sMesh_type", mesh_type_name)
        except ValueError as exc:
            errors.append(str(exc))

    # Resolve DGGRID resolution from index when not already populated
    if mesh_type_name == "dggrid":
        _set_param(case_or_config, "iFlag_run_dggrid", 1)
        res_meter = _extract_param(case_or_config, "dResolution_meter")
        if not res_meter:
            try:
                from pyearthmesh.meshes.structured.dggs.dggrid.create_dggrid_mesh import (
                    dggrid_find_resolution_by_index,
                )

                s_dggrid = _extract_param(case_or_config, "sDggrid_type", "ISEA3H")
                i_res = int(_extract_param(case_or_config, "iResolution_index", 10))
                _set_param(
                    case_or_config,
                    "dResolution_meter",
                    dggrid_find_resolution_by_index(s_dggrid, i_res),
                )
            except Exception as exc:
                warnings.append(f"Could not resolve DGGRID resolution: {exc}")

    iFlag_global = int(bool(_extract_param(case_or_config, "iFlag_global", 0)))
    iFlag_antarctic = int(bool(_extract_param(case_or_config, "iFlag_antarctic", 0)))
    iFlag_arctic = int(bool(_extract_param(case_or_config, "iFlag_arctic", 0)))
    if iFlag_global == 0 and iFlag_antarctic == 1 and iFlag_arctic == 1:
        warnings.append(
            "Both antarctic and arctic flags are on, please check the parameters!"
        )

    iFlag_mesh_boundary = int(
        bool(_extract_param(case_or_config, "iFlag_mesh_boundary", 0))
    )
    pBoundary_wkt = _extract_param(case_or_config, "pBoundary_wkt")
    sFilename_mesh_boundary = _extract_param(
        case_or_config, "sFilename_mesh_boundary"
    ) or _extract_param(case_or_config, "sFilename_mesh_boundary_geojson")

    raw_land_ocean_mask = _extract_param(case_or_config, "iFlag_land_ocean_mask", None)
    default_preprocess_coastline = (
        1
        if (
            mesh_type_name is None
            or mesh_type_name in ("mpas", "tin", "unstructured_tin")
        )
        else 0
    )
    iFlag_preprocess_coastline = int(
        bool(
            _extract_param(
                case_or_config,
                "iFlag_preprocess_coastline",
                default_preprocess_coastline,
            )
        )
    )
    iFlag_run_jigsaw = int(bool(_extract_param(case_or_config, "iFlag_run_jigsaw", 0)))
    sFilename_coastline = (
        _extract_param(case_or_config, "sFilename_coastline_boundary")
        or _extract_param(case_or_config, "sFilename_land_ocean_mask")
        or _extract_param(case_or_config, "sFilename_coastline_boundary_geojson")
    )

    # Derive intermediate boundary GeoJSON paths AFTER reading input paths
    # so auto-derived output paths never shadow user inputs or trigger false warnings.
    workspace_output = _extract_param(case_or_config, "sWorkspace_output")
    if workspace_output:
        if not _extract_param(case_or_config, "sFilename_mesh_boundary_geojson"):
            _set_param(
                case_or_config,
                "sFilename_mesh_boundary_geojson",
                os.path.join(str(workspace_output), "mesh_boundary.geojson"),
            )
        if not _extract_param(case_or_config, "sFilename_coastline_boundary_geojson"):
            _set_param(
                case_or_config,
                "sFilename_coastline_boundary_geojson",
                os.path.join(str(workspace_output), "coastline_boundary.geojson"),
            )

    if raw_land_ocean_mask is None:
        iFlag_land_ocean_mask = (
            1 if (sFilename_coastline and os.path.isfile(sFilename_coastline)) else 0
        )
        _set_param(case_or_config, "iFlag_land_ocean_mask", iFlag_land_ocean_mask)
    else:
        iFlag_land_ocean_mask = int(bool(raw_land_ocean_mask))

    if iFlag_global == 0 and iFlag_mesh_boundary == 1 and not pBoundary_wkt:
        if not sFilename_mesh_boundary or not os.path.isfile(sFilename_mesh_boundary):
            errors.append(
                f"The mesh boundary file does not exist: {sFilename_mesh_boundary}"
                if sFilename_mesh_boundary
                else "The mesh boundary flag is enabled, but sFilename_mesh_boundary is not set."
            )

    uses_coastline_mask = mesh_type_name is None or (
        mesh_type_name == "mpas"
        or (mesh_type_name in ("tin", "unstructured_tin") and iFlag_run_jigsaw == 1)
    )
    if iFlag_land_ocean_mask == 1:
        if not uses_coastline_mask:
            warnings.append(
                f"iFlag_land_ocean_mask=1 is ignored during {mesh_type_name} mesh generation."
            )
        else:
            coastline_missing = not sFilename_coastline or not os.path.isfile(
                sFilename_coastline
            )
            if expect_coastline_file is True:
                if coastline_missing:
                    errors.append(
                        f"The land ocean mask coastal boundary file does not exist: {sFilename_coastline}"
                        if sFilename_coastline
                        else "The land ocean mask coastal boundary file does not exist!"
                    )
            else:
                aConfig_preprocessing = _extract_param(
                    case_or_config, "aConfig_preprocessing"
                )
                naturalearth_land = (
                    aConfig_preprocessing.get("naturalearth_land")
                    if isinstance(aConfig_preprocessing, dict)
                    else None
                )
                has_local_naturalearth = bool(
                    naturalearth_land and os.path.isfile(naturalearth_land)
                )
                if naturalearth_land and not has_local_naturalearth:
                    errors.append(
                        f"The naturalearth_land file does not exist: {naturalearth_land}"
                    )
                if coastline_missing and not has_local_naturalearth:
                    reason = (
                        f"does not exist: {sFilename_coastline}"
                        if sFilename_coastline
                        else "is not provided"
                    )
                    if iFlag_preprocess_coastline == 0:
                        warnings.append(
                            f"sFilename_coastline_boundary {reason}; enabling "
                            "iFlag_preprocess_coastline=1 to download from Natural Earth by default."
                        )
                        _set_param(case_or_config, "iFlag_preprocess_coastline", 1)
                    elif sFilename_coastline:
                        warnings.append(
                            f"sFilename_coastline_boundary {reason}; "
                            "preprocessing will download from Natural Earth by default."
                        )

    if iFlag_run_jigsaw == 1:
        aConfig_jigsaw = _extract_param(
            case_or_config, "aConfig_jigsaw"
        ) or _extract_param(case_or_config, "jigsaw")
        if aConfig_jigsaw is None and not _extract_param(
            case_or_config, "sFilename_jigsaw_configuration"
        ):
            warnings.append(
                "iFlag_run_jigsaw is enabled without aConfig_jigsaw; default JigsawConfig will be used."
            )
        resolved_jigsaw = _resolve_jigsaw_config(case_or_config)
        _set_param(case_or_config, "aConfig_jigsaw", resolved_jigsaw)
    elif mesh_type_name == "mpas":
        sFilename_mpas = _extract_param(case_or_config, "sFilename_mpas_mesh_netcdf")
        if not sFilename_mpas or not os.path.isfile(sFilename_mpas):
            errors.append(
                f"The MPAS mesh file does not exist: {sFilename_mpas}"
                if sFilename_mpas
                else "The MPAS mesh file does not exist!"
            )

    # Resolve reference projection / DEM boundary for non-global domains
    if iFlag_global == 0:
        sFilename_raster = _extract_param(case_or_config, "sFilename_raster", "") or ""
        sFilename_sr = (
            _extract_param(case_or_config, "sFilename_spatial_reference", "") or ""
        )
        pProjection_model = (
            _extract_param(case_or_config, "pProjection_model", "") or ""
        )
        dResolution_meter = _extract_param(case_or_config, "dResolution_meter", None)

        def _apply_raster_boundary() -> None:
            if not pProjection_model:
                return
            raster_boundary = set_boundary_based_on_dem(
                sFilename_raster, pProjection_model, dResolution_meter
            )
            if raster_boundary is not None:
                for key, value in raster_boundary.items():
                    _set_param(case_or_config, key, value)

        if mesh_type_name in ("hexagon", "square"):
            if iFlag_mesh_boundary == 1:
                proj = resolve_reference_projection(
                    sFilename_sr, sFilename_raster, fallback_to_dem=True
                )
                if proj is not None:
                    _set_param(case_or_config, "pProjection_reference", proj)
            elif sFilename_raster and os.path.isfile(sFilename_raster):
                _apply_raster_boundary()
            else:
                proj = resolve_reference_projection(sFilename_sr)
                if proj is not None:
                    _set_param(case_or_config, "pProjection_reference", proj)
                else:
                    warnings.append(
                        "No spatial reference information can be defined because there is no raster or spatial reference file!"
                    )
        elif mesh_type_name in ("latlon", "mpas", "dggrid", "tin", "unstructured_tin"):
            if (
                mesh_type_name == "dggrid"
                and int(
                    bool(
                        _extract_param(case_or_config, "iFlag_user_provided_binary", 0)
                    )
                )
                == 1
            ):
                sFilename_dggrid = (
                    _extract_param(case_or_config, "sFilename_dggrid", "") or ""
                )
                if not sFilename_dggrid or not os.path.isfile(sFilename_dggrid):
                    warnings.append(
                        "The dggrid binary file does not exist, you need to update this parameter before running the model!"
                    )
            if (
                iFlag_mesh_boundary != 1
                and sFilename_raster
                and os.path.isfile(sFilename_raster)
            ):
                _apply_raster_boundary()

    for msg in warnings:
        logger.warning(msg)
    for msg in errors:
        logger.error(msg)

    if strict and errors:
        raise ValueError("; ".join(errors))

    return {"warnings": warnings, "errors": errors}


def determine_mesh_boundary(
    pBoundary_wkt: str | None = None,
    sFilename_mesh_boundary: str | None = None,
    iFlag_mesh_boundary: int = 0,
    dLongitude_left: float = -180.0,
    dLongitude_right: float = 180.0,
    dLatitude_bot: float = -90.0,
    dLatitude_top: float = 90.0,
    iFlag_global: int = 0,
) -> tuple[str | None, tuple[float, float, float, float] | None]:
    """Determine the appropriate boundary geometry (WKT) for mesh generation.

    Resolution order:
    1. Explicit ``pBoundary_wkt`` if provided.
    2. Vector boundary file (``sFilename_mesh_boundary``) if ``iFlag_mesh_boundary == 1``
       or if a valid vector file is provided.
    3. Rectangular bounding box constructed from coordinates
       (``dLongitude_left``, ``dLatitude_top``, ``dLongitude_right``, ``dLatitude_bot``)
       when not a global domain.
    4. None (representing a global or unrestricted mesh).

    Parameters
    ----------
    pBoundary_wkt : str, optional
        Pre-existing WKT boundary string.
    sFilename_mesh_boundary : str, optional
        Path to a boundary vector file (GeoJSON, Shapefile, etc.).
    iFlag_mesh_boundary : int, optional
        Flag indicating vector boundary usage (1 = enabled, 0 = disabled).
    dLongitude_left : float
        Western bounding longitude.
    dLongitude_right : float
        Eastern bounding longitude.
    dLatitude_bot : float
        Southern bounding latitude.
    dLatitude_top : float
        Northern bounding latitude.
    iFlag_global : int
        1 if mesh is global, 0 if regional.

    Returns
    -------
    tuple
        (boundary_wkt, (min_x, max_x, min_y, max_y) or None)
    """
    if pBoundary_wkt:
        return pBoundary_wkt, None

    # Option 1: Vector file boundary
    if iFlag_mesh_boundary == 1 or (
        sFilename_mesh_boundary and os.path.isfile(sFilename_mesh_boundary)
    ):
        if sFilename_mesh_boundary and os.path.isfile(sFilename_mesh_boundary):
            try:
                from pyearth.gis.gdal.read.vector.gdal_get_vector_boundary import (
                    gdal_get_vector_boundary,
                )

                wkt, extent = gdal_get_vector_boundary(sFilename_mesh_boundary)
                if wkt:
                    return wkt, extent
            except Exception as e:
                logger.warning(
                    "gdal_get_vector_boundary failed on %s: %s; trying MPASWorkflow fallback",
                    sFilename_mesh_boundary,
                    e,
                )
                try:
                    from pyearthmesh.config.workflows.mpas_workflow import (
                        MPASWorkflow,
                    )

                    wkt = MPASWorkflow._boundary_wkt_from_geojson(
                        sFilename_mesh_boundary
                    )
                    if wkt:
                        return wkt, None
                except Exception:
                    pass

    # Option 2: Coordinate bounding box for regional domain
    if not bool(iFlag_global):
        # Verify coordinates define a regional sub-box
        if not (
            float(dLongitude_left) == -180.0
            and float(dLongitude_right) == 180.0
            and float(dLatitude_bot) == -90.0
            and float(dLatitude_top) == 90.0
        ):
            pRing = ogr.Geometry(ogr.wkbLinearRing)
            pRing.AddPoint(float(dLongitude_left), float(dLatitude_top))
            pRing.AddPoint(float(dLongitude_right), float(dLatitude_top))
            pRing.AddPoint(float(dLongitude_right), float(dLatitude_bot))
            pRing.AddPoint(float(dLongitude_left), float(dLatitude_bot))
            pRing.AddPoint(float(dLongitude_left), float(dLatitude_top))
            pBoundary = ogr.Geometry(ogr.wkbPolygon)
            pBoundary.AddGeometry(pRing)
            wkt = pBoundary.ExportToWkt()
            extent = (
                float(dLongitude_left),
                float(dLongitude_right),
                float(dLatitude_bot),
                float(dLatitude_top),
            )
            return wkt, extent

    return None, None


def generate_mesh(
    case_or_type: Any = "mpas",
    *,
    sMesh_type: str | int | None = None,
    sFilename_mesh: str | None = None,
    # Boundary arguments
    iFlag_mesh_boundary: int | None = None,
    sFilename_mesh_boundary: str | None = None,
    pBoundary_wkt: str | None = None,
    # Extents
    dLongitude_left: float | None = None,
    dLongitude_right: float | None = None,
    dLatitude_bot: float | None = None,
    dLatitude_top: float | None = None,
    dLatitude_mean: float | None = None,
    dLongitude_mean: float | None = None,
    # Resolutions
    dResolution_degree: float | None = None,
    dResolution_meter: float | None = None,
    # Projected bounds
    dX_lowerleft: float | None = None,
    dY_lowerleft: float | None = None,
    dX_lowerright: float | None = None,
    dY_upperleft: float | None = None,
    pProjection_reference: Any = None,
    # Flags & options
    iFlag_global: int | None = None,
    iFlag_save_mesh: int | None = None,
    iFlag_rotation: int | None = None,
    iFlag_fill_hole: int | None = None,
    iFlag_land_ocean_mask: int | None = None,
    sFilename_land_ocean_mask: str | None = None,
    iFlag_run_jigsaw: int | None = None,
    sWorkspace_jigsaw: str | None = None,
    sFilename_mpas_mesh_netcdf: str | None = None,
    sFilename_jigsaw_mesh_netcdf: str | None = None,
    aConfig_jigsaw: dict | None = None,
    iFlag_antarctic: int | None = None,
    iFlag_arctic: int | None = None,
    iFlag_antarctic_in: int | None = None,
    iFlag_arctic_in: int | None = None,
    # DGGRID parameters
    iResolution_index: int | None = None,
    sDggrid_type: str | None = None,
    sWorkspace_output: str | None = None,
    **kwargs: Any,
) -> list:
    """Central entry point to determine boundary and generate mesh cells.

    Can be invoked with a case instance (such as PyFlowline's ``flowlinecase`` or
    PyEarthMesh's ``BaseCase``), a configuration dictionary, or explicit keyword
    arguments.

    Parameters
    ----------
    case_or_type : Any
        Case object, config dictionary, or mesh type identifier.

    Returns
    -------
    list
        List of generated mesh cell objects (e.g. pympas, pyhexagon, pysquare,
        pylatlon, etc.).
    """
    # Extract properties from case object or dictionary if provided
    is_obj = hasattr(case_or_type, "__dict__") and not isinstance(
        case_or_type, (str, int, dict)
    )
    is_dict = isinstance(case_or_type, dict)

    def _get(key: str, default: Any = None) -> Any:
        return _extract_param(case_or_type, key, default, **kwargs)

    # Mesh type
    raw_mesh_type = (
        sMesh_type
        or _get("iMesh_type")
        or _get("sMesh_type")
        or (case_or_type if isinstance(case_or_type, (str, int)) else "mpas")
    )
    mesh_type_name = MESH_TYPE_MAP.get(raw_mesh_type, str(raw_mesh_type).lower())

    # Core parameters
    _sFilename_mesh = sFilename_mesh or _get("sFilename_mesh", "mesh.geojson")
    _iFlag_global = (
        iFlag_global if iFlag_global is not None else _get("iFlag_global", 0)
    )
    _iFlag_save_mesh = (
        iFlag_save_mesh if iFlag_save_mesh is not None else _get("iFlag_save_mesh", 1)
    )
    _iFlag_rotation = (
        iFlag_rotation if iFlag_rotation is not None else _get("iFlag_rotation", 0)
    )
    _iFlag_fill_hole = (
        iFlag_fill_hole
        if iFlag_fill_hole is not None
        else _get("iFlag_fill_hole", _get("fill_holes", _get("fill_hole", 0)))
    )
    _iFlag_mesh_boundary = (
        iFlag_mesh_boundary
        if iFlag_mesh_boundary is not None
        else _get("iFlag_mesh_boundary", 0)
    )
    _sFilename_mesh_boundary = (
        sFilename_mesh_boundary
        or _get("sFilename_mesh_boundary_geojson")
        or _get("sFilename_mesh_boundary")
    )
    _pBoundary_wkt = pBoundary_wkt or _get("pBoundary_wkt")

    # Extents
    _dLongitude_left = (
        dLongitude_left
        if dLongitude_left is not None
        else _get("dLongitude_left", -180.0)
    )
    _dLongitude_right = (
        dLongitude_right
        if dLongitude_right is not None
        else _get("dLongitude_right", 180.0)
    )
    _dLatitude_bot = (
        dLatitude_bot if dLatitude_bot is not None else _get("dLatitude_bot", -90.0)
    )
    _dLatitude_top = (
        dLatitude_top if dLatitude_top is not None else _get("dLatitude_top", 90.0)
    )

    # Determine boundary WKT
    resolved_wkt, extent = determine_mesh_boundary(
        pBoundary_wkt=_pBoundary_wkt,
        sFilename_mesh_boundary=_sFilename_mesh_boundary,
        iFlag_mesh_boundary=_iFlag_mesh_boundary,
        dLongitude_left=_dLongitude_left,
        dLongitude_right=_dLongitude_right,
        dLatitude_bot=_dLatitude_bot,
        dLatitude_top=_dLatitude_top,
        iFlag_global=_iFlag_global,
    )

    # Update extents if resolved from vector file
    if extent:
        _dLongitude_left, _dLongitude_right, _dLatitude_bot, _dLatitude_top = (
            extent[0],
            extent[1],
            extent[2],
            extent[3],
        )

    # Latitude / Longitude mean
    _dLatitude_mean = (
        dLatitude_mean
        if dLatitude_mean is not None
        else _get("dLatitude_mean", 0.5 * (_dLatitude_bot + _dLatitude_top))
    )
    _dLongitude_mean = (
        dLongitude_mean
        if dLongitude_mean is not None
        else _get("dLongitude_mean", 0.5 * (_dLongitude_left + _dLongitude_right))
    )

    # Resolution handling
    _dResolution_degree = (
        dResolution_degree
        if dResolution_degree is not None
        else _get("dResolution_degree")
    )
    _dResolution_meter = (
        dResolution_meter
        if dResolution_meter is not None
        else _get("dResolution_meter")
    )

    if _dResolution_degree is not None and _dResolution_meter is None:
        try:
            _dResolution_meter = degree_to_meter(_dResolution_degree, _dLatitude_mean)
        except Exception:
            pass
    elif _dResolution_meter is not None and _dResolution_degree is None:
        try:
            _dResolution_degree = meter_to_degree(_dResolution_meter, _dLatitude_mean)
        except Exception:
            pass

    # Projected bounds
    _dX_lowerleft = dX_lowerleft if dX_lowerleft is not None else _get("dX_lowerleft")
    _dY_lowerleft = dY_lowerleft if dY_lowerleft is not None else _get("dY_lowerleft")
    _dX_lowerright = (
        dX_lowerright if dX_lowerright is not None else _get("dX_lowerright")
    )
    _dY_upperleft = dY_upperleft if dY_upperleft is not None else _get("dY_upperleft")
    _pProjection_reference = (
        pProjection_reference
        if pProjection_reference is not None
        else _get("pProjection_reference")
    )

    # Polar flags
    _iFlag_antarctic = (
        iFlag_antarctic_in
        if iFlag_antarctic_in is not None
        else (
            iFlag_antarctic
            if iFlag_antarctic is not None
            else _get("iFlag_antarctic", 0)
        )
    )
    _iFlag_arctic = (
        iFlag_arctic_in
        if iFlag_arctic_in is not None
        else (iFlag_arctic if iFlag_arctic is not None else _get("iFlag_arctic", 0))
    )

    # Other options
    _iFlag_land_ocean_mask = (
        iFlag_land_ocean_mask
        if iFlag_land_ocean_mask is not None
        else _get("iFlag_land_ocean_mask", 0)
    )
    _sFilename_land_ocean_mask = (
        sFilename_land_ocean_mask
        or _get("sFilename_coastline_boundary_geojson")
        or _get("sFilename_land_ocean_mask")
        or _get("sFilename_coastline_boundary")
    )
    _iFlag_run_jigsaw = (
        iFlag_run_jigsaw
        if iFlag_run_jigsaw is not None
        else _get("iFlag_run_jigsaw", 0)
    )
    _sWorkspace_jigsaw = sWorkspace_jigsaw or _get("sWorkspace_jigsaw")
    _sFilename_mpas_mesh_netcdf = sFilename_mpas_mesh_netcdf or _get(
        "sFilename_mpas_mesh_netcdf"
    )
    _sFilename_jigsaw_mesh_netcdf = sFilename_jigsaw_mesh_netcdf or _get(
        "sFilename_jigsaw_mesh_netcdf"
    )
    _aConfig_jigsaw = aConfig_jigsaw or _get("aConfig_jigsaw") or _get("jigsaw")
    if _aConfig_jigsaw is None and _iFlag_run_jigsaw == 1:
        _aConfig_jigsaw = _resolve_jigsaw_config(case_or_type)
    if isinstance(_aConfig_jigsaw, dict):
        if _dResolution_meter is not None:
            _res_km = _dResolution_meter / 1000.0
            if "dResolution_river_network" not in _aConfig_jigsaw:
                _aConfig_jigsaw["dResolution_river_network"] = _res_km
            if "dResolution_watershed_boundary" not in _aConfig_jigsaw:
                _aConfig_jigsaw["dResolution_watershed_boundary"] = _res_km
    _iResolution_index = (
        iResolution_index
        if iResolution_index is not None
        else _get("iResolution_index", 10)
    )
    _sDggrid_type = sDggrid_type or _get("sDggrid_type", "ISEA3H")
    _sWorkspace_output = sWorkspace_output or _get("sWorkspace_output", "./output")

    check_mesh_parameters(
        {
            "sMesh_type": mesh_type_name,
            "iFlag_global": _iFlag_global,
            "iFlag_mesh_boundary": _iFlag_mesh_boundary,
            "pBoundary_wkt": _pBoundary_wkt,
            "sFilename_mesh_boundary": _sFilename_mesh_boundary,
            "iFlag_land_ocean_mask": _iFlag_land_ocean_mask,
            "sFilename_land_ocean_mask": _sFilename_land_ocean_mask,
            "iFlag_run_jigsaw": _iFlag_run_jigsaw,
            "aConfig_jigsaw": _aConfig_jigsaw,
        },
        strict=False,
        expect_coastline_file=True,
    )

    # ──────────────────────────────────────────────────────────────────────────
    # Generate requested mesh type
    # ──────────────────────────────────────────────────────────────────────────
    if mesh_type_name == "hexagon":
        if _dResolution_meter is None:
            _dResolution_meter = degree_to_meter(_dResolution_degree, _dLatitude_mean)
        dArea = np.power(_dResolution_meter, 2.0)
        dLength_edge = np.sqrt(2.0 * dArea / (3.0 * np.sqrt(3.0)))
        if _iFlag_rotation == 0:
            dX_spacing = dLength_edge * np.sqrt(3.0)
            dY_spacing = dLength_edge * 1.5
            ncolumn = int((_dX_lowerright - _dX_lowerleft) / dX_spacing)
            nrow = int((_dY_upperleft - _dY_lowerleft) / dY_spacing)
        else:
            dX_spacing = dLength_edge * 1.5
            dY_spacing = dLength_edge * np.sqrt(3.0)
            ncolumn = int((_dX_lowerright - _dX_lowerleft) / dX_spacing) + 1
            nrow = int((_dY_upperleft - _dY_lowerleft) / dY_spacing)

        return create_hexagon_mesh(
            _iFlag_rotation,
            _dX_lowerleft,
            _dY_lowerleft,
            _dResolution_meter,
            ncolumn,
            nrow,
            _sFilename_mesh,
            _pProjection_reference,
            resolved_wkt,
        )

    elif mesh_type_name == "square":
        ncolumn = int((_dX_lowerright - _dX_lowerleft) / _dResolution_meter)
        nrow = int((_dY_upperleft - _dY_lowerleft) / _dResolution_meter)
        return create_square_mesh(
            _dX_lowerleft,
            _dY_lowerleft,
            _dResolution_meter,
            ncolumn,
            nrow,
            _sFilename_mesh,
            _pProjection_reference,
            resolved_wkt,
        )

    elif mesh_type_name == "latlon":
        ncolumn = int((_dLongitude_right - _dLongitude_left) / _dResolution_degree)
        nrow = int((_dLatitude_top - _dLatitude_bot) / _dResolution_degree)
        return create_latlon_mesh(
            _dLongitude_left,
            _dLatitude_bot,
            _dResolution_degree,
            ncolumn,
            nrow,
            _sFilename_mesh,
            resolved_wkt,
            iFlag_fill_hole_in=bool(_iFlag_fill_hole),
        )

    elif mesh_type_name == "mpas":
        boundary_for_mpas = (
            None if (_iFlag_antarctic == 1 or _iFlag_arctic == 1) else resolved_wkt
        )
        mask_for_mpas = (
            _sFilename_land_ocean_mask if _iFlag_land_ocean_mask == 1 else None
        )
        cells = create_mpas_mesh(
            _sFilename_mesh,
            iFlag_global_in=_iFlag_global,
            iFlag_save_mesh_in=_iFlag_save_mesh,
            iFlag_run_jigsaw_in=_iFlag_run_jigsaw,
            iFlag_antarctic_in=_iFlag_antarctic,
            iFlag_arctic_in=_iFlag_arctic,
            sWorkspace_jigsaw_in=_sWorkspace_jigsaw,
            sFilename_mpas_mesh_netcdf_in=_sFilename_mpas_mesh_netcdf,
            sFilename_jigsaw_mesh_netcdf_in=_sFilename_jigsaw_mesh_netcdf,
            sFilename_land_ocean_mask_in=mask_for_mpas,
            aConfig_jigsaw_in=_aConfig_jigsaw,
            pBoundary_in=boundary_for_mpas,
            sFilename_mesh_boundary_in=_sFilename_mesh_boundary,
        )
        if _iFlag_run_jigsaw == 1 and _sWorkspace_jigsaw:
            sFilename_invert_mesh = os.path.join(
                _sWorkspace_jigsaw, "out", "invert_mesh.nc"
            )
            if os.path.isfile(sFilename_invert_mesh):
                _set_param(
                    case_or_type, "sFilename_mpas_mesh_netcdf", sFilename_invert_mesh
                )
        return cells

    elif mesh_type_name == "dggrid":
        dggrid_dir = os.path.join(_sWorkspace_output, "dggrid")
        os.makedirs(dggrid_dir, exist_ok=True)
        boundary_file = _sFilename_mesh_boundary if _iFlag_mesh_boundary == 1 else None
        if boundary_file:
            return create_dggrid_mesh(
                _iFlag_global,
                _iFlag_save_mesh,
                _sFilename_mesh,
                dggrid_dir,
                iResolution_index_in=_iResolution_index,
                iFlag_antarctic_in=_iFlag_antarctic,
                iFlag_arctic_in=_iFlag_arctic,
                sDggrid_type_in=_sDggrid_type,
                sFilename_boundary_in=boundary_file,
            )
        else:
            return create_dggrid_mesh(
                _iFlag_global,
                _iFlag_save_mesh,
                _sFilename_mesh,
                dggrid_dir,
                iResolution_index_in=_iResolution_index,
                sDggrid_type_in=_sDggrid_type,
            )

    elif mesh_type_name in ("triangular", "structured_tin"):
        dArea = np.power(_dResolution_meter, 2.0)
        dLength_edge = np.sqrt(4.0 * dArea / np.sqrt(3.0))
        dX_shift = 0.5 * dLength_edge
        dY_shift = 0.5 * dLength_edge * np.sqrt(3.0)
        ncolumn = int((_dX_lowerright - _dX_lowerleft) / dX_shift)
        nrow = int((_dY_upperleft - _dY_lowerleft) / dY_shift)
        return create_triangular_mesh(
            _dX_lowerleft,
            _dY_lowerleft,
            _dResolution_meter,
            ncolumn,
            nrow,
            _sFilename_mesh,
            _pProjection_reference,
        )

    elif mesh_type_name in ("tin", "unstructured_tin"):
        boundary_for_tin = (
            None if (_iFlag_antarctic == 1 or _iFlag_arctic == 1) else resolved_wkt
        )
        return create_tin_mesh(
            _iFlag_global,
            _iFlag_save_mesh,
            _sFilename_jigsaw_mesh_netcdf,
            _sFilename_mesh,
            iFlag_run_jigsaw_in=_iFlag_run_jigsaw,
            iFlag_antarctic_in=_iFlag_antarctic,
            iFlag_arctic_in=_iFlag_arctic,
            sWorkspace_jigsaw_in=_sWorkspace_jigsaw,
            pBoundary_in=boundary_for_tin,
        )

    elif mesh_type_name == "cubicsphere":
        cubicsphere_dir = os.path.join(_sWorkspace_output, "tempestremap")
        os.makedirs(cubicsphere_dir, exist_ok=True)
        return create_cubicsphere_mesh(
            _iFlag_global,
            _iFlag_save_mesh,
            _dResolution_meter,
            _sFilename_mesh,
            cubicsphere_dir,
            pBoundary_in=resolved_wkt,
        )

    elif mesh_type_name == "healpix":
        from pyearthmesh.meshes.structured.dggs.healpix.create_healpix_mesh import (
            create_healpix_mesh,
        )

        output_ws = _sWorkspace_output or os.path.dirname(_sFilename_mesh) or "./output"
        return create_healpix_mesh(
            _dResolution_meter,
            _sFilename_mesh,
            output_ws,
            iFlag_netcdf=_get("iFlag_netcdf", 0),
            pBoundary_in=resolved_wkt,
            iFlag_use_tiles=_get("iFlag_use_tiles", 0),
            nTile=_get("nTile"),
            tile_mode=_get("tile_mode", "simple"),
            zone_level=_get("zone_level"),
            tiles_per_base=_get("tiles_per_base"),
        )

    elif mesh_type_name == "isea":
        from pyearthmesh.meshes.structured.dggs.isea.create_isea_mesh import (
            create_isea_mesh,
        )

        output_ws = _sWorkspace_output or os.path.dirname(_sFilename_mesh) or "./output"
        return create_isea_mesh(
            _dResolution_meter,
            _get("sISEA_type", "ISEA3H"),
            _sFilename_mesh,
            output_ws,
            iFlag_netcdf=_get("iFlag_netcdf", 0),
            pBoundary_in=resolved_wkt,
            iFlag_use_tiles=_get("iFlag_use_tiles", 0),
            nTile=_get("nTile"),
            tile_mode=_get("tile_mode", "simple"),
            zone_level=_get("zone_level"),
            tiles_per_base=_get("tiles_per_base"),
        )

    elif mesh_type_name == "rhealpix":
        from pyearthmesh.meshes.structured.dggs.healpix.create_rhealpix_mesh import (
            create_rhealpix_mesh,
        )

        output_ws = _sWorkspace_output or os.path.dirname(_sFilename_mesh) or "./output"
        return create_rhealpix_mesh(
            _dResolution_meter,
            _sFilename_mesh,
            output_ws,
            iFlag_netcdf=_get("iFlag_netcdf", 0),
            pBoundary_in=resolved_wkt,
            iFlag_use_tiles=_get("iFlag_use_tiles", 0),
            nTile=_get("nTile"),
            tile_mode=_get("tile_mode", "simple"),
            zone_level=_get("zone_level"),
            tiles_per_base=_get("tiles_per_base"),
        )

    else:
        raise ValueError(f"Unsupported mesh type: {mesh_type_name}")


__all__ = [
    "MESH_TYPE_MAP",
    "MESH_TYPE_TO_ID",
    "check_mesh_parameters",
    "determine_mesh_boundary",
    "generate_mesh",
    "resolve_mesh_type",
    "setup_mesh_binaries",
]
