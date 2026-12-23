"""PyEarthMesh meshes module."""

from pyearthmesh.meshes.generate_mesh import (
    MESH_TYPE_MAP,
    MESH_TYPE_TO_ID,
    check_mesh_parameters,
    determine_mesh_boundary,
    generate_mesh,
    resolve_mesh_type,
    setup_mesh_binaries,
)
from pyearthmesh.meshes.preprocess_boundaries import (
    get_lake_boundary_vector,
    preprocess_mesh_boundaries,
    preprocess_mesh_coastline,
    resolve_reference_projection,
    set_boundary_based_on_dem,
    update_jigsaw_river_network,
)
from pyearthmesh.meshes.structured import (
    create_cubicsphere_mesh,
    create_dggrid_mesh,
    create_hexagon_mesh,
    create_latlon_mesh,
    create_square_mesh,
    create_triangular_mesh,
    dggrid_find_resolution_by_index,
)
from pyearthmesh.meshes.unstructured import *

__all__ = [
    "MESH_TYPE_MAP",
    "MESH_TYPE_TO_ID",
    "check_mesh_parameters",
    "determine_mesh_boundary",
    "generate_mesh",
    "get_lake_boundary_vector",
    "preprocess_mesh_boundaries",
    "preprocess_mesh_coastline",
    "resolve_mesh_type",
    "resolve_reference_projection",
    "set_boundary_based_on_dem",
    "setup_mesh_binaries",
    "update_jigsaw_river_network",
    "create_hexagon_mesh",
    "create_square_mesh",
    "create_latlon_mesh",
    "create_triangular_mesh",
    "create_cubicsphere_mesh",
    "create_dggrid_mesh",
    "dggrid_find_resolution_by_index",
]
