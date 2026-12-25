"""Concrete generic mesh case adapter covering all PyEarthMesh mesh types."""

from __future__ import annotations

import os
from typing import Any

from osgeo import osr

from pyearthmesh.classes.base_case import BaseCase
from pyearthmesh.meshes.generate_mesh import (
    check_mesh_parameters,
    generate_mesh,
    resolve_mesh_type,
    setup_mesh_binaries,
)
from pyearthmesh.meshes.preprocess_boundaries import (
    get_lake_boundary_vector,
    preprocess_mesh_boundaries,
    preprocess_mesh_coastline,
    update_jigsaw_river_network,
)


class MeshCase(BaseCase):
    """Generic runtime adapter wrapping PyEarthMesh setup, preprocessing, and generation.

    Designed to be instantiated directly by upstream orchestrators such as
    ``pyflowline`` (similar to how ``pyhexwatershed`` drives ``flowlinecase``)
    across all supported mesh types (``hexagon``, ``square``, ``latlon``,
    ``mpas``, ``dggrid``, ``tin``, ``cubicsphere``, ``healpix``, ``rhealpix``).
    """

    def __init__(self, config: dict[str, Any]):
        super().__init__(config)
        if int(self.config.get("iFlag_run_jigsaw", 0)) == 1:
            if "aConfig_jigsaw" not in self.config and isinstance(
                self.config.get("jigsaw"), dict
            ):
                self.config["aConfig_jigsaw"] = self.config["jigsaw"]

        raw_mesh_type = self.config.get("sMesh_type")
        if raw_mesh_type:
            i_type, s_type = resolve_mesh_type(raw_mesh_type)
            self.config["iMesh_type"] = i_type
            self.config["sMesh_type"] = s_type

        self._ensure_derived_paths()

    def _ensure_derived_paths(self, overwrite: bool = False) -> None:
        ws_out = self.config.get("sWorkspace_output")
        if ws_out:
            ws_str = str(ws_out)
            for key, filename in (
                ("sFilename_mesh_boundary_geojson", "mesh_boundary.geojson"),
                ("sFilename_coastline_boundary_geojson", "coastline_boundary.geojson"),
            ):
                if overwrite or key not in self.config:
                    self.config[key] = os.path.join(ws_str, filename)

    @property
    def should_preprocess_coastline(self) -> bool:
        """Whether coastline preprocessing is enabled for this mesh case."""
        return (
            int(bool(self.config.get("iFlag_preprocess_coastline", 1))) == 1
            and int(bool(self.config.get("iFlag_land_ocean_mask", 0))) == 1
        )

    @property
    def lake_boundary_vector(self) -> str:
        """Lake boundary vector path from ``config`` or nested ``aConfig_jigsaw``."""
        return get_lake_boundary_vector(self.config)

    def check_parameters(self, strict: bool = False) -> dict[str, list[str]]:
        """Validate mesh, boundary, coastline, projection, and backend parameters."""
        if not self.config.get("pProjection_model"):
            srs = osr.SpatialReference()
            srs.ImportFromEPSG(4326)
            self.config["pProjection_model"] = srs.ExportToWkt()
        self._ensure_derived_paths()
        return check_mesh_parameters(self.config, strict=strict)

    def preprocess(
        self,
        output_workspace: str | None = None,
        river_network_vector: list[str] | None = None,
        preprocessing_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Preprocess coastline/land-ocean mask and reconcile with river vectors."""
        ws_out = output_workspace or self.output_workspace
        return preprocess_mesh_coastline(
            mesh_config=self.config,
            output_workspace=ws_out,
            river_network_vector=river_network_vector,
            preprocessing_config=preprocessing_config,
        )

    def setup(
        self,
        river_network_vector: list[str] | None = None,
    ) -> dict[str, Any]:
        """Run optional coastline preprocessing, prepare boundary GeoJSONs, and locate binaries."""
        self._ensure_derived_paths()
        if self.should_preprocess_coastline:
            self.preprocess(river_network_vector=river_network_vector)
        boundary_result = preprocess_mesh_boundaries(
            mesh_config=self.config,
            mesh_boundary_geojson=self.config.get(
                "sFilename_mesh_boundary_geojson", ""
            ),
            coastline_boundary_geojson=self.config.get(
                "sFilename_coastline_boundary_geojson", ""
            ),
            use_mesh_boundary=(
                int(bool(self.config.get("iFlag_mesh_boundary", 0))) == 1
            ),
        )
        if boundary_result["dLongitude_mean"] is not None:
            self.config["dLongitude_mean"] = boundary_result["dLongitude_mean"]
            self.config["dLatitude_mean"] = boundary_result["dLatitude_mean"]
        setup_mesh_binaries(self.config)
        return boundary_result

    def update_river_network(self, sFilename_river_network: str) -> bool:
        """Update nested JIGSAW config river network path when enabled."""
        return update_jigsaw_river_network(self.config, sFilename_river_network)

    def run(
        self,
        iFlag_antarctic_in: int | None = None,
        iFlag_arctic_in: int | None = None,
    ) -> list:
        """Generate mesh cells using ``self.config`` and return the cell list."""
        iFlag_antarctic = (
            iFlag_antarctic_in
            if iFlag_antarctic_in is not None
            else int(bool(self.config.get("iFlag_antarctic", 0)))
        )
        iFlag_arctic = (
            iFlag_arctic_in
            if iFlag_arctic_in is not None
            else int(bool(self.config.get("iFlag_arctic", 0)))
        )
        return generate_mesh(
            self.config,
            iFlag_antarctic_in=iFlag_antarctic,
            iFlag_arctic_in=iFlag_arctic,
        )


__all__ = ["MeshCase"]
