"""Concrete generic mesh case adapter covering all PyEarthMesh mesh types."""

from __future__ import annotations

import os
from typing import Any

from osgeo import osr
from pyearth.gis.gdal.read.vector.gdal_get_vector_boundary import (
    gdal_get_vector_boundary,
)

from pyearthmesh.classes.basecase import BaseCase
from pyearthmesh.meshes.generate_mesh import (
    check_mesh_parameters,
    generate_mesh,
    resolve_mesh_type,
    setup_mesh_binaries,
)
from pyearthmesh.utility.conversion.convert_boundary_to_vector import (
    convert_boundary_to_vector,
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

    @staticmethod
    def _resolve_min_edge_length_meter(
        feature_name: str,
        prep: dict[str, Any],
        jigsaw_cfg: dict[str, Any] | None,
    ) -> float | None:
        """Resolve ``min_edge_length_<feature>`` in meters.

        Priority:
        1. Explicit ``prep["min_edge_length_<feature>"]``: positive value overrides;
           ``<= 0`` disables min-edge conditioning.
        2. Default from feature resolution in km (``dResolution_<feature> * 1000.0``,
           or ``prep["coastline_km"] * 1000.0`` for coastline).
        """
        raw = prep.get(f"min_edge_length_{feature_name}")
        if raw is not None:
            val = float(raw)
            return val if val > 0.0 else None

        res_km: Any = None
        if feature_name == "coastline" and prep.get("coastline_km") is not None:
            res_km = prep.get("coastline_km")
        elif isinstance(jigsaw_cfg, dict):
            res_km = jigsaw_cfg.get(f"dResolution_{feature_name}")

        if res_km is not None and float(res_km) > 0.0:
            return float(res_km) * 1000.0
        return None

    def _has_jigsaw_feature_preprocessing(self) -> bool:
        """Whether any JIGSAW feature requires spacing rasterization or min_edge_length conditioning."""
        jigsaw_cfg = self.config.get("aConfig_jigsaw")
        prep = self.config.get("aConfig_preprocessing") or {}
        if not isinstance(jigsaw_cfg, dict):
            return False
        prep_dict = prep if isinstance(prep, dict) else {}
        for feature in ("river_network", "watershed_boundary", "lake_boundary"):
            if jigsaw_cfg.get(f"iFlag_spac_{feature}"):
                return True
            if (
                jigsaw_cfg.get(f"iFlag_geom_{feature}")
                and self._resolve_min_edge_length_meter(feature, prep_dict, jigsaw_cfg)
                is not None
            ):
                return True
        return False

    @property
    def lake_boundary_vector(self) -> str:
        """Lake boundary vector path from ``config`` or nested ``aConfig_jigsaw``."""
        val = self.config.get("sFilename_lake_boundary_vector")
        if val:
            return str(val)
        jigsaw_cfg = self.config.get("aConfig_jigsaw")
        if isinstance(jigsaw_cfg, dict):
            val = jigsaw_cfg.get("sFilename_lake_boundary_vector")
            if val:
                return str(val)
        return ""

    def check_parameters(self, strict: bool = False) -> dict[str, list[str]]:
        """Validate mesh, boundary, coastline, projection, and backend parameters."""
        if not self.config.get("pProjection_model"):
            srs = osr.SpatialReference()
            srs.ImportFromEPSG(4326)
            self.config["pProjection_model"] = srs.ExportToWkt()
        self._ensure_derived_paths()
        return check_mesh_parameters(self.config, strict=strict)

    def resolve_spac_grid(self) -> tuple[int, int, float]:
        """Resolve a single target global JIGSAW ``spac`` grid ``(ncolumn_space, nrow_space, res_deg)``.

        Resolution order:
        1. Explicit positive ``ncolumn_space`` and ``nrow_space`` in ``aConfig_jigsaw``.
        2. Finest resolution (in km) across all active ``iFlag_spac_*`` features,
           converted via ``30.0 / 3600.0 * min_res_km``.
        3. Fallback to ``360 x 180`` (1.0 degree).

        Writes the resolved ``ncolumn_space`` and ``nrow_space`` back into
        ``aConfig_jigsaw`` so all feature rasterizers and ``run_jigsaw`` share
        the exact same global grid.
        """
        jigsaw_cfg = self.config.get("aConfig_jigsaw")
        if not isinstance(jigsaw_cfg, dict):
            return 360, 180, 1.0

        ncol = jigsaw_cfg.get("ncolumn_space")
        nrow = jigsaw_cfg.get("nrow_space")
        if ncol is not None and nrow is not None and int(ncol) > 0 and int(nrow) > 0:
            ncol_i = int(ncol)
            nrow_i = int(nrow)
            return ncol_i, nrow_i, 360.0 / ncol_i

        active_km: list[float] = []
        feature_map = (
            ("iFlag_spac_river_network", "dResolution_river_network"),
            ("iFlag_spac_coastline", "dResolution_coastline"),
            ("iFlag_spac_watershed_boundary", "dResolution_watershed_boundary"),
            ("iFlag_spac_lake_boundary", "dResolution_lake_boundary"),
            ("iFlag_spac_dam", "dResolution_dam"),
            ("iFlag_spac_city", "dResolution_city"),
            ("iFlag_spac_land", "dResolution_land"),
            ("iFlag_spac_ocean", "dResolution_ocean"),
        )
        for flag_key, res_key in feature_map:
            if jigsaw_cfg.get(flag_key):
                val = jigsaw_cfg.get(res_key)
                if val is not None and float(val) > 0:
                    active_km.append(float(val))

        if not active_km:
            for fallback_key in (
                "dResolution_coastline",
                "dResolution_land",
                "dSpac_value",
            ):
                val = jigsaw_cfg.get(fallback_key)
                if val is not None and float(val) > 0:
                    active_km.append(float(val))
                    break

        if active_km:
            min_km = min(active_km)
            res_deg = 30.0 / 3600.0 * min_km
            ncol_i = max(1, int(round(360.0 / res_deg)))
            nrow_i = max(1, int(round(180.0 / res_deg)))
            res_deg = 360.0 / ncol_i
        else:
            ncol_i, nrow_i, res_deg = 360, 180, 1.0

        jigsaw_cfg["ncolumn_space"] = ncol_i
        jigsaw_cfg["nrow_space"] = nrow_i
        return ncol_i, nrow_i, res_deg

    def preprocess_river_network(
        self,
        output_workspace: str | None = None,
        river_network_vector: list[str] | None = None,
        preprocessing_config: dict[str, Any] | None = None,
        resolution_deg: float | None = None,
    ) -> dict[str, Any] | None:
        """Preprocess river network vector(s) and update ``aConfig_jigsaw``."""
        from pyearthmesh.utility.preprocess.river_network import (
            preprocess_river_network,
        )

        jigsaw_cfg = self.config.get("aConfig_jigsaw")
        if not isinstance(jigsaw_cfg, dict):
            return None
        flag_geom = bool(jigsaw_cfg.get("iFlag_geom_river_network", False))
        flag_spac = bool(jigsaw_cfg.get("iFlag_spac_river_network", False))
        if not (flag_geom or flag_spac):
            return None

        prep = dict(
            preprocessing_config
            if preprocessing_config is not None
            else (self.config.get("aConfig_preprocessing") or {})
        )
        min_edge_meter = self._resolve_min_edge_length_meter(
            "river_network", prep, jigsaw_cfg
        )
        if min_edge_meter is None and not flag_spac:
            return None

        candidates: list[str] = []
        for path in river_network_vector or []:
            if path and os.path.isfile(path) and path not in candidates:
                candidates.append(path)
        jigsaw_river = jigsaw_cfg.get("sFilename_river_network_vector")
        if (
            jigsaw_river
            and os.path.isfile(str(jigsaw_river))
            and str(jigsaw_river) not in candidates
        ):
            candidates.append(str(jigsaw_river))
        if not candidates:
            return None

        ws_out = output_workspace or self.output_workspace
        result = preprocess_river_network(
            river_network_vector=candidates,
            output_workspace=ws_out,
            min_edge_length_meter=min_edge_meter,
            mode=str(prep.get("min_edge_length_river_mode", "all")),
            rasterize=flag_spac,
            resolution_km=float(jigsaw_cfg.get("dResolution_river_network", 3.0)),
            resolution_deg=resolution_deg,
        )

        if min_edge_meter is not None:
            jigsaw_cfg["sFilename_river_network_vector"] = result["vectors"][0]
        if result["raster"]:
            jigsaw_cfg["sFilename_river_network_raster"] = result["raster"]
        return result

    def preprocess_coastline(
        self,
        output_workspace: str | None = None,
        river_network_vector: list[str] | None = None,
        preprocessing_config: dict[str, Any] | None = None,
        resolution_deg: float | None = None,
    ) -> dict[str, Any]:
        """Preprocess coastline/land-ocean mask and update ``self.config`` (and nested JIGSAW cfg)."""
        from pyearthmesh.utility.coastline.preprocess_coastline import (
            preprocess_coastline_and_land_ocean_mask,
        )

        prep = dict(
            preprocessing_config
            if preprocessing_config is not None
            else (self.config.get("aConfig_preprocessing") or {})
        )
        river_vectors: list[str] = []
        for candidate in (prep.get("river_network_vector"),):
            if isinstance(candidate, (list, tuple)):
                river_vectors.extend(str(p) for p in candidate if p)
            elif candidate:
                river_vectors.append(str(candidate))
        for path in river_network_vector or []:
            if path and path not in river_vectors:
                river_vectors.append(path)

        jigsaw_cfg = self.config.get("aConfig_jigsaw")
        ocean_km = prep.get("ocean_km")
        if ocean_km is None and isinstance(jigsaw_cfg, dict):
            ocean_km = jigsaw_cfg.get("dResolution_ocean", 100.0)
        land_km = prep.get("land_km")
        if land_km is None and isinstance(jigsaw_cfg, dict):
            land_km = jigsaw_cfg.get("dResolution_land", 50.0)
        coastline_km = prep.get("coastline_km")
        if coastline_km is None and isinstance(jigsaw_cfg, dict):
            coastline_km = jigsaw_cfg.get("dResolution_coastline")

        ws_out = output_workspace or self.output_workspace
        result = preprocess_coastline_and_land_ocean_mask(
            output_workspace=ws_out,
            ocean_km=float(ocean_km if ocean_km is not None else 100.0),
            land_km=float(land_km if land_km is not None else 50.0),
            coastline_km=float(coastline_km) if coastline_km is not None else None,
            island_area_multiplier=float(prep.get("island_area_multiplier", 10.0)),
            naturalearth_resolution=str(prep.get("naturalearth_resolution", "110m")),
            sFilename_coastline_boundary=(
                prep.get("naturalearth_land")
                or self.config.get("sFilename_coastline_boundary")
                or None
            ),
            river_network_vector=river_vectors or None,
            region_geometry=prep.get("region_geometry") or None,
            remove_internal_rings=bool(prep.get("remove_internal_rings", True)),
            antarctic=bool(prep.get("antarctic", False)),
            min_edge_length_meter=self._resolve_min_edge_length_meter(
                "coastline", prep, jigsaw_cfg if isinstance(jigsaw_cfg, dict) else None
            ),
            reconcile_rivers=bool(prep.get("reconcile_rivers", True)),
            rasterize=bool(prep.get("rasterize", False)),
            raster_buffer_pixel=int(prep.get("raster_buffer_pixel", 1)),
            buffer_vector=bool(prep.get("buffer_vector", False)),
            vector_buffer_meter=(
                float(prep["vector_buffer_meter"])
                if prep.get("vector_buffer_meter") is not None
                else None
            ),
            simplify_vector_buffer=bool(prep.get("simplify_vector_buffer", True)),
            keep_intermediate=bool(prep.get("keep_intermediate", True)),
            force=bool(prep.get("force", True)),
            resolution_deg=resolution_deg,
        )

        self.config["sFilename_coastline_boundary"] = result["coastline_vector"]
        self.config["sFilename_coastline_boundary_geojson"] = result["coastline_vector"]
        if isinstance(jigsaw_cfg, dict):
            jigsaw_cfg["sFilename_coastline_vector"] = result["coastline_vector"]
            jigsaw_cfg["iFlag_geom_coastline"] = True
            if jigsaw_cfg.get("nrow_space") is None:
                jigsaw_cfg["nrow_space"] = result["nrow_space"]
            if jigsaw_cfg.get("ncolumn_space") is None:
                jigsaw_cfg["ncolumn_space"] = result["ncolumn_space"]
            if result.get("coastline_raster"):
                jigsaw_cfg["sFilename_coastline_raster"] = result["coastline_raster"]
                jigsaw_cfg["iFlag_spac_coastline"] = True

        return result

    def preprocess_polygon_feature(
        self,
        feature_name: str,
        output_workspace: str | None = None,
        preprocessing_config: dict[str, Any] | None = None,
        resolution_deg: float | None = None,
    ) -> dict[str, Any] | None:
        """Preprocess a polygon feature (e.g. ``watershed_boundary`` or ``lake_boundary``)."""
        from pyearthmesh.utility.preprocess.polygon_feature import (
            preprocess_polygon_feature,
        )

        jigsaw_cfg = self.config.get("aConfig_jigsaw")
        if not isinstance(jigsaw_cfg, dict):
            return None

        flag_geom = bool(jigsaw_cfg.get(f"iFlag_geom_{feature_name}", False))
        flag_spac = bool(jigsaw_cfg.get(f"iFlag_spac_{feature_name}", False))
        if not (flag_geom or flag_spac):
            return None

        prep = dict(
            preprocessing_config
            if preprocessing_config is not None
            else (self.config.get("aConfig_preprocessing") or {})
        )
        min_edge_meter = self._resolve_min_edge_length_meter(
            feature_name, prep, jigsaw_cfg
        )
        if min_edge_meter is None and not flag_spac:
            return None

        vec_key = f"sFilename_{feature_name}_vector"
        src = jigsaw_cfg.get(vec_key) or self.config.get(vec_key)
        if not src or not os.path.isfile(str(src)):
            return None

        ws_out = output_workspace or self.output_workspace
        result = preprocess_polygon_feature(
            vector_in=str(src),
            output_workspace=ws_out,
            feature_name=feature_name,
            min_edge_length_meter=min_edge_meter,
            rasterize=flag_spac,
            resolution_km=float(jigsaw_cfg.get(f"dResolution_{feature_name}", 3.0)),
            resolution_deg=resolution_deg,
        )

        if min_edge_meter is not None:
            jigsaw_cfg[vec_key] = result["vector"]
            if vec_key in self.config and self.config.get(vec_key):
                self.config[vec_key] = result["vector"]
        if result["raster"]:
            jigsaw_cfg[f"sFilename_{feature_name}_raster"] = result["raster"]
        return result

    def preprocess_boundaries(
        self,
        mesh_boundary_geojson: str | None = None,
        coastline_boundary_geojson: str | None = None,
        use_mesh_boundary: bool | None = None,
    ) -> dict[str, Any]:
        """Convert mesh and coastline boundary files to standardized GeoJSON vectors."""
        mesh_bndry_out = (
            mesh_boundary_geojson
            if mesh_boundary_geojson is not None
            else str(self.config.get("sFilename_mesh_boundary_geojson", ""))
        )
        coast_bndry_out = (
            coastline_boundary_geojson
            if coastline_boundary_geojson is not None
            else str(self.config.get("sFilename_coastline_boundary_geojson", ""))
        )
        use_bndry = (
            use_mesh_boundary
            if use_mesh_boundary is not None
            else (int(bool(self.config.get("iFlag_mesh_boundary", 0))) == 1)
        )

        result: dict[str, Any] = {
            "mesh_boundary_geojson": mesh_bndry_out,
            "coastline_boundary_geojson": coast_bndry_out,
            "dLongitude_mean": None,
            "dLatitude_mean": None,
        }

        if use_bndry:
            sFilename_mesh_raw = self.config.get("sFilename_mesh_boundary", "")
            if sFilename_mesh_raw and os.path.isfile(sFilename_mesh_raw):
                convert_boundary_to_vector(
                    sFilename_mesh_raw, mesh_bndry_out, iFlag_largest_polygon_in=1
                )
                _, aExtent = gdal_get_vector_boundary(mesh_bndry_out)
                result["dLongitude_mean"] = 0.5 * (aExtent[0] + aExtent[2])
                result["dLatitude_mean"] = 0.5 * (aExtent[1] + aExtent[3])
            else:
                print("The mesh boundary file does not exist!")
                return result

        if int(bool(self.config.get("iFlag_land_ocean_mask", 0))) == 1:
            sFilename_coast_raw = self.config.get("sFilename_coastline_boundary", "")
            if sFilename_coast_raw and os.path.abspath(
                sFilename_coast_raw
            ) == os.path.abspath(coast_bndry_out):
                return result
            if sFilename_coast_raw and os.path.isfile(sFilename_coast_raw):
                convert_boundary_to_vector(sFilename_coast_raw, coast_bndry_out)
            else:
                print("The coastal boundary file does not exist!")

        return result

    def preprocess(
        self,
        output_workspace: str | None = None,
        river_network_vector: list[str] | None = None,
        preprocessing_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Preprocess active mesh features one by one according to their flags.

        Runs in dependency order:
        1. River network conditioning (``iFlag_geom_river_network`` / ``iFlag_spac_river_network``)
        2. Coastline / land-ocean mask preprocessing (``should_preprocess_coastline``)
        3. Watershed boundary conditioning (``iFlag_geom_watershed_boundary`` / ``iFlag_spac_watershed_boundary``)
        4. Lake boundary conditioning (``iFlag_geom_lake_boundary`` / ``iFlag_spac_lake_boundary``)
        """
        ws_out = output_workspace or self.output_workspace
        result: dict[str, Any] = {}

        # Resolve one unified target JIGSAW spac grid resolution for all feature rasters
        _, _, spac_res_deg = self.resolve_spac_grid()

        # 1. River network (runs first so coastline river-reconciliation uses conditioned rivers)
        river_result = self.preprocess_river_network(
            output_workspace=ws_out,
            river_network_vector=river_network_vector,
            preprocessing_config=preprocessing_config,
            resolution_deg=spac_res_deg,
        )
        effective_rivers = (
            river_result["vectors"]
            if river_result is not None
            else river_network_vector
        )
        if river_result is not None:
            result["river_network"] = river_result

        # 2. Coastline / land-ocean mask
        if self.should_preprocess_coastline:
            coastline_result = self.preprocess_coastline(
                output_workspace=ws_out,
                river_network_vector=effective_rivers,
                preprocessing_config=preprocessing_config,
                resolution_deg=spac_res_deg,
            )
            result.update(coastline_result)

        # 3. Watershed boundary & 4. Lake boundary
        for feature in ("watershed_boundary", "lake_boundary"):
            feature_result = self.preprocess_polygon_feature(
                feature_name=feature,
                output_workspace=ws_out,
                preprocessing_config=preprocessing_config,
                resolution_deg=spac_res_deg,
            )
            if feature_result is not None:
                result[feature] = feature_result

        return result

    def setup(
        self,
        river_network_vector: list[str] | None = None,
    ) -> dict[str, Any]:
        """Run optional feature preprocessing, convert boundary GeoJSONs, and locate binaries."""
        self._ensure_derived_paths()
        if self.should_preprocess_coastline or self._has_jigsaw_feature_preprocessing():
            self.preprocess(river_network_vector=river_network_vector)
        boundary_result = self.preprocess_boundaries()
        if boundary_result["dLongitude_mean"] is not None:
            self.config["dLongitude_mean"] = boundary_result["dLongitude_mean"]
            self.config["dLatitude_mean"] = boundary_result["dLatitude_mean"]
        setup_mesh_binaries(self.config)
        return boundary_result

    def update_river_network(self, sFilename_river_network: str) -> bool:
        """Update nested JIGSAW config river network path when enabled."""
        jigsaw_cfg = self.config.get("aConfig_jigsaw")
        if (
            int(self.config.get("iFlag_run_jigsaw", 0)) == 1
            and isinstance(jigsaw_cfg, dict)
            and jigsaw_cfg.get("iFlag_geom_river_network")
            and sFilename_river_network
            and os.path.isfile(sFilename_river_network)
        ):
            print(
                "Updating JIGSAW river network to simplified flowline:",
                sFilename_river_network,
            )
            jigsaw_cfg["sFilename_river_network_vector"] = sFilename_river_network
            return True
        return False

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
