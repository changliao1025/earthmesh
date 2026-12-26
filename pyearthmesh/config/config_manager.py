import importlib.resources as importlib_resources
import platform
from pathlib import Path
from typing import Any

# ==============================================================================
# Project & Package Path Resolution
# ==============================================================================


def package_root(package_name: str = "pyearthmesh") -> Path:
    """Get the installation root directory of the package."""
    try:
        return Path(str(importlib_resources.files(package_name))).resolve()
    except Exception:
        return Path(__file__).resolve().parents[1]


def project_root() -> Path:
    """Find repository root by searching upward for setup.py or pyproject.toml."""
    this_path = Path(__file__).resolve()
    for parent in this_path.parents:
        if (parent / "setup.py").exists() or (parent / "pyproject.toml").exists():
            return parent
    return package_root().parent


def join_project_path(*args: str) -> Path:
    """Join components of a path relative to the project root."""
    return project_root().joinpath(*args)


# ==============================================================================
# Workflow configuration loader and dumper
#
# This is the single, sectioned, human-editable configuration schema. It is the
# one and only source of truth for a run; there is no intermediate flat config
# file any more.
#
# Configuration files use YAML (.yaml / .yml) to allow inline and block
# comments (#), making workflow specifications transparent and user-friendly.
#
# ``load_workflow_config`` resolves platform-specific and relative paths and
# normalises the run date.
# ==============================================================================

DEFAULT_MESH_CONFIG: dict[str, Any] = {
    "iFlag_save_mesh": 1,
    "iFlag_create_mesh": 1,
    "iFlag_global": 0,
    "iFlag_rotation": 0,
    "iFlag_run_jigsaw": 0,
    "iFlag_run_dggrid": 0,
    "iFlag_preprocess_coastline": 1,
    "iFlag_fill_hole": 0,
    "iFlag_user_provided_binary": 0,
    "iResolution_index": 10,
    "sDggrid_type": "ISEA3H",
    "dResolution_degree": 0.5,
    "dResolution_meter": 50000.0,
    "dLongitude_left": -180.0,
    "dLongitude_right": 180.0,
    "dLatitude_bot": -90.0,
    "dLatitude_top": 90.0,
    "sMesh_type": "hexagon",
    "sFilename_mesh_info": "mesh_info.json",
    "sFilename_spatial_reference": "",
    "sFilename_raster": "",
    "sFilename_mpas_mesh_netcdf": "",
    "sFilename_jigsaw_mesh_netcdf": "",
    "sFilename_mesh_boundary": "",
    "sFilename_coastline_boundary": "",
    "sFilename_jigsaw_configuration": "",
    "sFilename_dggrid": "",
}

DEFAULT_CONFIG: dict[str, dict[str, Any]] = {
    "workflow": {
        "date": None,
        "mesh_type": "mpas",
        "case_index": 1,
        "model": "jigsaw",
        "simplify_hydrosheds_river_network": False,
        "preprocess_coastline": False,
        "debug": True,
        "largest_outlets": 10,
        "run_on_hpc": False,
        "job": "",
        "region": "",
        "standalone": True,
    },
    "resolutions": {
        "degree": None,
        "meter": None,
        "resolution_index": None,
        "ocean_km": 100,
        "land_km": 100,
        "river_network_km": 10,
        "coastline_km": 10,
        "lake_boundary_km": 10,
        "watershed_boundary_km": 10,
        "dam_km": None,
        "city_km": None,
    },
    "flags": {
        "global": False,
        "mesh_boundary": False,
        "land_ocean_mask": False,
        "preprocess_coastline": True,
        "save_mesh": True,
        "visualization": False,
        "rotation": False,
        "use_tiles": False,
        "netcdf": False,
        "check_mesh_quality": False,
        "convert_to_parquet": False,
    },
    "paths": {
        "workspace_input": "",
        "workspace_output": "./output",
        "mesh_boundary": "",
        "region_geometry": "",
        "dam_vector": "",
        "city_vector": "",
        "river_network_vector": "",
        "coastline_vector": "",
        "watershed_boundary_vector": "",
        "lake_boundary_vector": "",
        "naturalearth_land": "",
        "spatial_reference": "",
        "output_mesh": "",
    },
    "region": {
        "bbox": {},
        "wkt": "",
        "longitude_left": None,
        "longitude_right": None,
        "latitude_bot": None,
        "latitude_top": None,
        "boundary_file": "",
    },
    "features": {
        "coastline": False,
        "simplify_hydrosheds_river_network": False,
        "use_tiles": False,
        "tile_mode": "simple",
        "nTile": None,
        "zone_level": None,
        "tiles_per_base": None,
        "isea_type": "ISEA3H",
        "convert_to_parquet": False,
        "check_mesh_quality": False,
        "endorheic_lake": True,
    },
    "jigsaw": {
        "standalone": True,
        "create_directory": True,
        "hours": 5,
        "slurm": "slurm",
        "ncolumn_space": None,
        "nrow_space": None,
        "iFlag_geom": False,
        "iFlag_spac": False,
        "iFlag_init": False,
        "iFlag_opts": False,
        "iFlag_spac_ocean": False,
        "iFlag_spac_land": True,
        "iFlag_geom_dam": False,
        "iFlag_spac_dam": False,
        "iFlag_geom_city": False,
        "iFlag_spac_city": False,
        "iFlag_geom_river_network": False,
        "iFlag_spac_river_network": False,
        "iFlag_geom_coastline": False,
        "iFlag_spac_coastline": False,
        "iFlag_geom_watershed_boundary": False,
        "iFlag_spac_watershed_boundary": False,
        "iFlag_geom_lake_boundary": False,
        "iFlag_spac_lake_boundary": False,
        "dhdx_lim": 0.25,
        "hfun_hmax": "inf",
        "hfun_hmin": 0.0,
        "hfun_scal": "absolute",
        "mesh_dims": 2,
        "bisection": -1,
        "optm_qlim": 0.95,
        "optm_iter": 32,
        "optm_qtol": 1.0e-05,
        "mesh_rad2": 1.5,
        "mesh_rad3": 2.0,
        "mesh_eps1": 0.333,
        "mesh_eps2": 0.333,
        "mesh_top": 1,
        "mesh_iter": 3,
        "geom_mshID": "ellipsoid-mesh",
        "spac_mshID": "ellipsoid-grid",
        "FULL_SPHERE_RADIUS": 6371.0,
        "verbosity": 0,
        "mesh_kern": "delfront",
        "optm_kern": "odt+dqdx",
        "geom_feat": True,
    },
    "preprocessing": {
        "ocean_km": None,
        "land_km": None,
        "coastline_km": None,
        "island_area_multiplier": 10.0,
        "naturalearth_resolution": "110m",
        "naturalearth_land": None,
        "region_geometry": None,
        "river_network_vector": None,
        "remove_internal_rings": True,
        "antarctic": False,
        "reconcile_rivers": True,
        "min_edge_length_river_network": None,
        "min_edge_length_river_mode": "all",
        "min_edge_length_coastline": None,
        "min_edge_length_watershed_boundary": None,
        "min_edge_length_lake_boundary": None,
        "rasterize": False,
        "raster_buffer_pixel": 1,
        "buffer_vector": False,
        "vector_buffer_meter": None,
        "simplify_vector_buffer": True,
        "keep_intermediate": True,
        "force": False,
    },
}


def _merge(
    defaults: dict[str, Any], values: dict[str, Any], section: str
) -> dict[str, Any]:
    if section != "flags":
        unknown = set(values) - set(defaults)
        if unknown:
            raise ValueError(
                f"Unknown {section} setting(s): {', '.join(sorted(unknown))}"
            )
    result = defaults.copy()
    result.update(values)
    return result


def _select_platform_path(value: Any) -> str:
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        raise ValueError("Path values must be strings or platform-specific objects")

    current_platform = platform.system()
    selected = value.get(current_platform, value.get("default", ""))
    if not isinstance(selected, str):
        raise ValueError(f"Path for {current_platform} must be a string")
    return selected


def _resolve_config_path(filename: str | Path) -> Path:
    path = Path(filename).expanduser().resolve()
    if path.is_dir():
        for candidate_name in (
            "workflow_config.yaml",
            "workflow_config.yml",
        ):
            candidate = path / candidate_name
            if candidate.is_file():
                return candidate
        raise FileNotFoundError(
            f"No workflow configuration file (workflow_config.yaml or "
            f"workflow_config.yml) found in directory: {path}"
        )
    if not path.is_file():
        for ext in (".yaml", ".yml"):
            candidate = path.with_suffix(ext)
            if candidate.is_file():
                return candidate
    return path


def _parse_config_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Workflow configuration file not found: {path}")
    ext = path.suffix.lower()
    if ext not in (".yaml", ".yml"):
        raise ValueError(
            f"Unsupported configuration file format {ext!r} for {path}. "
            "Only YAML (.yaml, .yml) files are supported."
        )
    try:
        import yaml
    except ImportError as exc:
        raise ImportError(
            "PyYAML is required to parse YAML workflow configuration files. "
            "Please install pyyaml with `pip install pyyaml` or `conda install pyyaml`."
        ) from exc
    with path.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(
            f"Workflow configuration in {path} must contain a mapping/dictionary object"
        )
    return raw


def load_workflow_config(filename: str | Path) -> dict[str, Any]:
    """Load a workflow YAML file, apply defaults, and resolve relative paths.

    Supports:
        - YAML (.yaml, .yml) with inline/block comments (#)
        - Directory paths containing workflow_config.yaml / .yml
        - Path stems without file extension
    """
    resolved_path = _resolve_config_path(filename)
    raw_dict = _parse_config_file(resolved_path)

    unknown_sections = set(raw_dict) - set(DEFAULT_CONFIG)
    if unknown_sections:
        raise ValueError(
            f"Unknown top-level configuration section(s): "
            f"{', '.join(sorted(unknown_sections))}"
        )

    config: dict[str, Any] = {
        section: _merge(DEFAULT_CONFIG[section], raw_dict.get(section, {}), section)
        for section in DEFAULT_CONFIG
    }
    config["config_file"] = resolved_path
    for key, value in config["paths"].items():
        if key == "output_mesh":
            continue
        value = _select_platform_path(value)
        if value:
            p = Path(value).expanduser()
            if not p.is_absolute():
                p = resolved_path.parent / p
            config["paths"][key] = str(p.resolve())
        else:
            config["paths"][key] = ""
    if not config["workflow"]["date"]:
        from datetime import datetime

        config["workflow"]["date"] = datetime.now().strftime("%Y%m%d")
    return config


def dump_workflow_config(
    config: dict[str, Any],
    filename: str | Path,
) -> None:
    """Dump a workflow configuration dictionary to a YAML file.

    Args:
        config (dict[str, Any]): Workflow configuration dictionary.
        filename (str | Path): Destination YAML file path.
    """
    dest = Path(filename).expanduser().resolve()
    if dest.suffix.lower() not in (".yaml", ".yml"):
        raise ValueError(
            f"Unsupported configuration file format {dest.suffix!r} for {dest}. "
            "Only YAML (.yaml, .yml) files are supported."
        )
    dest.parent.mkdir(parents=True, exist_ok=True)

    # Clean serializable dictionary: exclude internal/bulky raw geometry keys and convert Path to str
    _skip_keys = {
        "config_file",
        "pBoundary_wkt",
        "pBoundary",
        "pBoundary_polygon",
        "pProjection_model",
        "pProjection_reference",
    }

    def _clean(obj: Any) -> Any:
        if isinstance(obj, Path):
            return str(obj)
        if isinstance(obj, dict):
            return {
                k: _clean(v)
                for k, v in obj.items()
                if k not in _skip_keys
                and not (k == "wkt" and isinstance(v, str) and len(v) > 200)
            }
        if isinstance(obj, list):
            return [_clean(v) for v in obj]
        return obj

    export_dict = _clean(config)

    try:
        import yaml
    except ImportError as exc:
        raise ImportError(
            "PyYAML is required to write YAML workflow configuration files. "
            "Please install pyyaml with `pip install pyyaml`."
        ) from exc
    with dest.open("w", encoding="utf-8") as f:
        yaml.safe_dump(export_dict, f, sort_keys=True, default_flow_style=False)


def create_configuration(
    filename: str | Path,
    mesh_type: str = "mpas",
    case_index: int = 1,
    date: str | None = None,
    resolution_meter: float | None = None,
    resolution_degree: float | None = None,
    workspace_input: str | Path | None = None,
    workspace_output: str | Path | None = None,
    region: dict[str, Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Generate a PyEarthMesh YAML configuration file.

    Args:
        filename (str | Path): Destination YAML configuration file path.
        mesh_type (str): Target mesh type (e.g. 'mpas', 'hexagon', 'square', 'latlon', 'tin').
        case_index (int): Case index number.
        date (str | None): Simulation run date (YYYYMMDD). Defaults to today.
        resolution_meter (float | None): Resolution in meters.
        resolution_degree (float | None): Resolution in degrees.
        workspace_input (str | Path | None): Input workspace directory.
        workspace_output (str | Path | None): Output workspace directory.
        region (dict[str, Any] | None): Region definition dictionary (e.g. bbox).
        **kwargs: Additional section overrides or configuration parameters.

    Returns:
        dict[str, Any]: The configuration dictionary written to disk.
    """
    import copy
    from datetime import datetime

    dest = Path(filename).expanduser().resolve()
    if dest.suffix.lower() not in (".yaml", ".yml"):
        raise ValueError(
            f"Unsupported configuration file format {dest.suffix!r} for {dest}. "
            "Only YAML (.yaml, .yml) files are supported."
        )
    dest.parent.mkdir(parents=True, exist_ok=True)

    date_str = date or datetime.now().strftime("%Y%m%d")
    ws_in = str(workspace_input) if workspace_input else ""
    ws_out = str(workspace_output) if workspace_output else "./output"

    config_data = copy.deepcopy(DEFAULT_CONFIG)
    config_data["workflow"]["mesh_type"] = mesh_type.lower()
    config_data["workflow"]["case_index"] = int(case_index)
    config_data["workflow"]["date"] = date_str

    if resolution_meter is not None:
        config_data["resolutions"]["meter"] = float(resolution_meter)
    if resolution_degree is not None:
        config_data["resolutions"]["degree"] = float(resolution_degree)

    config_data["paths"]["workspace_input"] = ws_in
    config_data["paths"]["workspace_output"] = ws_out

    if region is not None and isinstance(region, dict):
        config_data["region"].update(region)

    for k, v in kwargs.items():
        if (
            k in config_data
            and isinstance(config_data[k], dict)
            and isinstance(v, dict)
        ):
            config_data[k].update(v)
        else:
            matched = False
            for section in (
                "workflow",
                "resolutions",
                "flags",
                "paths",
                "region",
                "features",
                "preprocessing",
            ):
                if k in config_data[section]:
                    config_data[section][k] = v
                    matched = True
                    break
            if not matched:
                raise ValueError(f"Unknown configuration parameter: {k!r}")

    dump_workflow_config(config_data, dest)
    return config_data


# ==============================================================================
# Workflow factory
#
# Each mesh type owns a class in the ``pyearthmesh/config/workflows/`` subpackage.
# ``create_workflow`` loads the single YAML (if given a path), selects the class
# registered for ``workflow.mesh_type``, and returns an instantiated workflow
# whose underlying case object has already been built in memory.
# ==============================================================================

from pyearthmesh.config.workflows import (  # noqa: E402
    HealpixWorkflow,
    ISEAWorkflow,
    LatLonWorkflow,
    MPASWorkflow,
    RHEALPixWorkflow,
)
from pyearthmesh.config.workflows.base import WorkflowSpec  # noqa: E402

_WORKFLOWS: dict[str, Any] = {
    "healpix": HealpixWorkflow,
    "isea": ISEAWorkflow,
    "latlon": LatLonWorkflow,
    "mpas": MPASWorkflow,
    "rhealpix": RHEALPixWorkflow,
}


def register_workflow(mesh_type: str, workflow_class) -> None:
    """Register a workflow class for a mesh type."""
    _WORKFLOWS[mesh_type.lower()] = workflow_class


def get_available_workflow_types():
    """Return the list of mesh types that have a registered workflow class."""
    return list(_WORKFLOWS.keys())


def _workflow_spec_from_config(config: dict[str, Any], mesh_type: str) -> WorkflowSpec:
    """Normalize a loaded sectioned workflow config into the frontend spec."""
    workflow = config.get("workflow", {}) or {}
    paths = config.get("paths", {}) or {}
    flags = config.get("flags", {}) or {}
    region = dict(config.get("region", {}) or {})
    region.setdefault("geometry", paths.get("region_geometry"))
    boundary_file = paths.get("mesh_boundary")
    if boundary_file:
        region.setdefault("mesh_boundary", boundary_file)

    return WorkflowSpec.from_dict(
        {
            "mesh_type": mesh_type,
            "case_index": workflow.get("case_index", 1),
            "date": workflow.get("date"),
            "region": region,
            "resolution": config.get("resolutions", {}) or {},
            "paths": paths,
            "flags": flags,
            "execution": {
                "debug": workflow.get("debug", False),
                "model": workflow.get("model", "jigsaw"),
                "run_on_hpc": workflow.get("run_on_hpc", False),
            },
            "features": {
                **(config.get("features", {}) or {}),
                "jigsaw": config.get("jigsaw", {}) or {},
                "coastline": workflow.get("preprocess_coastline", False),
                "simplify_hydrosheds_river_network": workflow.get(
                    "simplify_hydrosheds_river_network", False
                ),
            },
            "preprocessing": config.get("preprocessing", {}) or {},
        }
    )


def compile_workflow(spec_or_config):
    """Compile a generic workflow spec or config dict into the backend-native config.

    This is the two-tier compiler boundary: user-facing workflow data is converted
    into the mesh-family-specific config expected by the backend generator.
    """
    if isinstance(spec_or_config, (str, Path)):
        spec_or_config = load_workflow_config(spec_or_config)

    if isinstance(spec_or_config, dict):
        mesh_type = str(
            spec_or_config.get("workflow", {}).get("mesh_type")
            or spec_or_config.get("mesh_type")
            or ""
        ).lower()
        if not mesh_type:
            raise ValueError("mesh_type is required to compile a workflow")
        workflow_cls = _WORKFLOWS.get(mesh_type)
        if workflow_cls is None:
            raise ValueError(
                f"Unknown mesh_type {mesh_type!r}. Available: {', '.join(sorted(_WORKFLOWS))}"
            )
        if "workflow" in spec_or_config:
            return workflow_cls.compile_from_spec(
                _workflow_spec_from_config(spec_or_config, mesh_type)
            )
        return workflow_cls.compile_from_spec(spec_or_config)

    if isinstance(spec_or_config, WorkflowSpec):
        mesh_type = spec_or_config.mesh_type
        workflow_cls = _WORKFLOWS.get(mesh_type)
        if workflow_cls is None:
            raise ValueError(
                f"Unknown mesh_type {mesh_type!r}. Available: {', '.join(sorted(_WORKFLOWS))}"
            )
        return workflow_cls.compile_from_spec(spec_or_config)

    raise TypeError("Expected a workflow spec, config dictionary, or path")


def _apply_overrides(
    config: dict[str, Any], overrides: dict[str, Any]
) -> dict[str, Any]:
    """Apply in-memory kwargs overrides without mutating files on disk."""
    import copy

    updated = copy.deepcopy(config)
    for k, v in overrides.items():
        if v is None:
            continue
        if k in updated and isinstance(updated[k], dict) and isinstance(v, dict):
            updated[k].update(v)
            continue
        matched = False
        for section in (
            "workflow",
            "resolutions",
            "flags",
            "paths",
            "region",
            "features",
            "jigsaw",
            "preprocessing",
        ):
            if (
                section in updated
                and isinstance(updated[section], dict)
                and k in updated[section]
            ):
                updated[section][k] = v
                matched = True
                break
        if not matched:
            raise ValueError(f"Unknown override parameter: {k!r}")
    return updated


def create_workflow(config_or_path, **kwargs: Any):
    """Build the workflow object for a loaded config dict or a YAML file path.

    Args:
        config_or_path (dict | str | Path): Either an already-loaded config
            (as returned by ``load_workflow_config``), a path to a workflow
            YAML file, or a directory containing a workflow configuration.
        **kwargs: Optional in-memory configuration overrides.

    Returns:
        BaseWorkflow: An instantiated workflow object with its case built.

    Raises:
        ValueError: If ``workflow.mesh_type`` has no registered workflow class
            or an unknown override parameter is passed.
    """
    if isinstance(config_or_path, (str, Path)):
        config = load_workflow_config(config_or_path)
    else:
        config = config_or_path

    if kwargs:
        config = _apply_overrides(config, kwargs)

    mesh_type = str(config.get("workflow", {}).get("mesh_type", "")).lower()
    if mesh_type not in _WORKFLOWS:
        raise ValueError(
            f"Unknown mesh_type {mesh_type!r}. "
            f"Available: {', '.join(sorted(_WORKFLOWS))}"
        )
    return _WORKFLOWS[mesh_type](config)


def load_configuration(filename: str | Path, **kwargs: Any):
    """Load a YAML configuration file and return an instantiated workflow object."""
    if not isinstance(filename, (str, Path)):
        raise TypeError("filename must be a path string or Path")
    return create_workflow(filename, **kwargs)
