"""Topology quality checks and summary statistics for MPAS NetCDF meshes.

Designed to:
1. Catch degenerate topology that causes ``MpasMeshConverter.x`` to fail during
   ``Order vertices on cell.`` (for example,
   ``vector::_M_range_check: __n (which is 0) >= this->size() (which is 0)``)
   after ``MpasCellCuller.x`` removes cells along a complex boundary.
2. Report geometric and topological summary statistics (cell counts, extent,
   ``areaCell``, ``sqrt(areaCell)``, ``dcEdge``, ``dvEdge``, and
   ``nEdgesOnCell`` distribution).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import numpy as np
from netCDF4 import Dataset

_MAX_SAMPLE_IDS = 10


def _sample_ids(mask: np.ndarray, limit: int = _MAX_SAMPLE_IDS) -> list[int]:
    """Return up to ``limit`` 1-based entity IDs where ``mask`` is True."""
    return [int(idx) + 1 for idx in np.flatnonzero(mask)[:limit]]


def _summary_stats(values: np.ndarray) -> dict[str, float] | None:
    """Compute min/max/mean/median on finite positive entries."""
    arr = np.asarray(values, dtype=np.float64)
    valid = arr[np.isfinite(arr) & (arr > 0.0)]
    if valid.size == 0:
        return None
    return {
        "min": float(valid.min()),
        "max": float(valid.max()),
        "mean": float(valid.mean()),
        "median": float(np.median(valid)),
    }


def _to_lon_180(lon_rad: np.ndarray) -> np.ndarray:
    """Convert radians to degrees in [-180, 180]."""
    lon_deg = np.asarray(lon_rad, dtype=np.float64) * (180.0 / np.pi)
    return np.where(lon_deg > 180.0, lon_deg - 360.0, lon_deg)


def check_mpas_mesh_quality(
    mesh_path: str | Path,
    verbose: bool = True,
) -> dict[str, Any]:
    """Inspect an MPAS NetCDF mesh (unculled or culled) for topology issues.

    Parameters
    ----------
    mesh_path : str or pathlib.Path
        Path to an MPAS NetCDF mesh file (e.g., ``mesh_in.nc`` output by
        ``MpasCellCuller.x`` or a converted ``invert_mesh.nc``).
    verbose : bool, optional
        If True (default), print a formatted diagnostic summary.

    Returns
    -------
    dict[str, Any]
        Structured report containing ``mesh_path``, ``dimensions``,
        ``metrics``, ``checks``, ``issues``, and ``is_valid``.
    """
    path = Path(mesh_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"MPAS mesh file not found: {path}")

    dimensions: dict[str, int] = {}
    metrics: dict[str, Any] = {}
    checks: dict[str, Any] = {}
    issues: list[str] = []

    with Dataset(path, mode="r") as ds:
        ds.set_auto_mask(False)

        for dim_name in ("nCells", "nVertices", "nEdges", "vertexDegree", "maxEdges"):
            if dim_name in ds.dimensions:
                dimensions[dim_name] = int(len(ds.dimensions[dim_name]))

        n_cells = dimensions.get("nCells", 0)
        n_verts = dimensions.get("nVertices", 0)
        n_edges = dimensions.get("nEdges")

        if n_cells > 0 and n_verts > 0:
            metrics["vertices_per_cell"] = n_verts / n_cells
        if n_edges is not None and n_cells > 0 and n_verts > 0:
            metrics["euler_characteristic"] = n_verts - n_edges + n_cells

        if "nEdgesOnCell" in ds.variables:
            ne = np.asarray(ds.variables["nEdgesOnCell"][:], dtype=np.int64)
            zero_mask = ne == 0
            lt3_mask = ne < 3
            checks["nEdgesOnCell"] = {
                "min": int(ne.min()) if ne.size else None,
                "max": int(ne.max()) if ne.size else None,
                "zero_count": int(zero_mask.sum()),
                "zero_sample_ids": _sample_ids(zero_mask),
                "lt3_count": int(lt3_mask.sum()),
                "lt3_sample_ids": _sample_ids(lt3_mask),
            }
            if zero_mask.any():
                issues.append(f"{int(zero_mask.sum())} cell(s) have nEdgesOnCell == 0")
            elif lt3_mask.any():
                issues.append(f"{int(lt3_mask.sum())} cell(s) have nEdgesOnCell < 3")

        if "verticesOnCell" in ds.variables:
            voc = np.asarray(ds.variables["verticesOnCell"][:], dtype=np.int64)
            valid_mask = voc > 0
            if n_verts > 0:
                valid_mask &= voc <= n_verts
            valid_counts = valid_mask.sum(axis=1)
            zero_mask = valid_counts == 0
            lt3_mask = valid_counts < 3
            out_of_range = (voc < 0) | (voc > n_verts if n_verts > 0 else False)

            orphan_vert_count = 0
            if n_verts > 0 and valid_mask.any():
                referenced = np.zeros(n_verts, dtype=bool)
                referenced[voc[valid_mask] - 1] = True
                orphan_vert_count = int((~referenced).sum())

            checks["verticesOnCell"] = {
                "min": int(voc.min()) if voc.size else None,
                "max": int(voc.max()) if voc.size else None,
                "zero_valid_count": int(zero_mask.sum()),
                "zero_valid_sample_ids": _sample_ids(zero_mask),
                "lt3_valid_count": int(lt3_mask.sum()),
                "lt3_valid_sample_ids": _sample_ids(lt3_mask),
                "out_of_range_count": int(out_of_range.sum()),
                "orphan_vertex_count": orphan_vert_count,
            }
            if zero_mask.any():
                issues.append(
                    f"{int(zero_mask.sum())} cell(s) have 0 valid vertices in verticesOnCell"
                )
            elif lt3_mask.any():
                issues.append(
                    f"{int(lt3_mask.sum())} cell(s) have < 3 valid vertices in verticesOnCell"
                )
            if out_of_range.any():
                issues.append(
                    f"{int(out_of_range.sum())} out-of-range index value(s) in verticesOnCell"
                )
            if orphan_vert_count > 0:
                issues.append(
                    f"{orphan_vert_count} vertex/vertices are unreferenced by verticesOnCell"
                )

        if "cellsOnVertex" in ds.variables:
            cov = np.asarray(ds.variables["cellsOnVertex"][:], dtype=np.int64)
            valid_mask = cov > 0
            if n_cells > 0:
                valid_mask &= cov <= n_cells
            valid_counts = valid_mask.sum(axis=1)
            zero_mask = valid_counts == 0
            out_of_range = (cov < 0) | (cov > n_cells if n_cells > 0 else False)

            checks["cellsOnVertex"] = {
                "min": int(cov.min()) if cov.size else None,
                "max": int(cov.max()) if cov.size else None,
                "zero_valid_count": int(zero_mask.sum()),
                "zero_valid_sample_ids": _sample_ids(zero_mask),
                "out_of_range_count": int(out_of_range.sum()),
            }
            if zero_mask.any():
                issues.append(
                    f"{int(zero_mask.sum())} vertex/vertices have 0 valid cells in cellsOnVertex"
                )
            if out_of_range.any():
                issues.append(
                    f"{int(out_of_range.sum())} out-of-range index value(s) in cellsOnVertex"
                )

        if "cellsOnCell" in ds.variables:
            coc = np.asarray(ds.variables["cellsOnCell"][:], dtype=np.int64)
            valid_mask = coc > 0
            if n_cells > 0:
                valid_mask &= coc <= n_cells
            valid_counts = valid_mask.sum(axis=1)
            isolated_mask = valid_counts == 0
            out_of_range = (coc < 0) | (coc > n_cells if n_cells > 0 else False)

            checks["cellsOnCell"] = {
                "isolated_count": int(isolated_mask.sum()),
                "isolated_sample_ids": _sample_ids(isolated_mask),
                "out_of_range_count": int(out_of_range.sum()),
            }
            if isolated_mask.any():
                issues.append(
                    f"{int(isolated_mask.sum())} isolated cell(s) have 0 valid neighbors in cellsOnCell"
                )
            if out_of_range.any():
                issues.append(
                    f"{int(out_of_range.sum())} out-of-range index value(s) in cellsOnCell"
                )

        if "areaCell" in ds.variables:
            area = np.asarray(ds.variables["areaCell"][:], dtype=np.float64)
            non_finite = int((~np.isfinite(area)).sum())
            negative = int((area < 0).sum())
            zero = int((area == 0).sum())
            checks["areaCell"] = {
                "min": float(np.nanmin(area)) if area.size else None,
                "max": float(np.nanmax(area)) if area.size else None,
                "non_finite_count": non_finite,
                "negative_count": negative,
                "zero_count": zero,
            }
            if non_finite > 0:
                issues.append(f"{non_finite} cell(s) have non-finite areaCell")
            if negative > 0:
                issues.append(
                    f"{negative} cell(s) have negative areaCell (incomplete cells)"
                )
            if zero > 0:
                issues.append(f"{zero} cell(s) have zero areaCell")

    report: dict[str, Any] = {
        "mesh_path": str(path),
        "dimensions": dimensions,
        "metrics": metrics,
        "checks": checks,
        "issues": issues,
        "is_valid": len(issues) == 0,
    }

    if verbose:
        _print_quality_report(report)

    return report


def get_mesh_stats(
    mesh_path: str | Path,
    verbose: bool = False,
) -> dict[str, Any]:
    """Compute geometric and topological statistics for an MPAS NetCDF mesh.

    Parameters
    ----------
    mesh_path : str or pathlib.Path
        Path to the MPAS NetCDF mesh file.
    verbose : bool, optional
        If True, print a formatted summary table. Default is False.

    Returns
    -------
    dict[str, Any]
        Dictionary of mesh dimensions, spatial extent, cell area, equivalent
        cell length (``sqrt(areaCell)``), edge lengths (``dcEdge``, ``dvEdge``),
        and ``nEdgesOnCell`` counts when those variables are present.
    """
    path = Path(mesh_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"MPAS mesh file not found: {path}")

    stats: dict[str, Any] = {"mesh_path": str(path)}

    with Dataset(path, mode="r") as ds:
        ds.set_auto_mask(False)

        for dim_name in ("nCells", "nVertices", "nEdges", "maxEdges", "vertexDegree"):
            if dim_name in ds.dimensions:
                stats[dim_name] = int(len(ds.dimensions[dim_name]))

        if hasattr(ds, "on_a_sphere"):
            stats["on_a_sphere"] = str(getattr(ds, "on_a_sphere")).strip()
        if hasattr(ds, "sphere_radius"):
            stats["sphere_radius"] = float(getattr(ds, "sphere_radius"))

        # Spatial extent (prefer cell centers; fall back to vertices)
        if "lonCell" in ds.variables and "latCell" in ds.variables:
            lon_deg = _to_lon_180(ds.variables["lonCell"][:])
            lat_deg = np.asarray(ds.variables["latCell"][:], dtype=np.float64) * (
                180.0 / np.pi
            )
            stats["lonRange"] = (float(np.nanmin(lon_deg)), float(np.nanmax(lon_deg)))
            stats["latRange"] = (float(np.nanmin(lat_deg)), float(np.nanmax(lat_deg)))
        elif "lonVertex" in ds.variables and "latVertex" in ds.variables:
            lon_deg = _to_lon_180(ds.variables["lonVertex"][:])
            lat_deg = np.asarray(ds.variables["latVertex"][:], dtype=np.float64) * (
                180.0 / np.pi
            )
            stats["lonRange"] = (float(np.nanmin(lon_deg)), float(np.nanmax(lon_deg)))
            stats["latRange"] = (float(np.nanmin(lat_deg)), float(np.nanmax(lat_deg)))

        # Cell area (m^2) and equivalent cell length sqrt(areaCell) (m)
        if "areaCell" in ds.variables:
            area = np.asarray(ds.variables["areaCell"][:], dtype=np.float64)
            valid_mask = np.isfinite(area) & (area > 0.0)
            stats.setdefault("nCells", int(area.size))
            stats["nInvalidAreaCells"] = int((~valid_mask).sum())
            area_valid = area[valid_mask]
            if area_valid.size > 0:
                equiv_len = np.sqrt(area_valid)
                stats["cellArea"] = {
                    "min": float(area_valid.min()),
                    "max": float(area_valid.max()),
                    "mean": float(area_valid.mean()),
                    "median": float(np.median(area_valid)),
                    "total": float(area_valid.sum()),
                    "totalKm2": float(area_valid.sum() * 1.0e-6),
                }
                stats["equivCellLength"] = {
                    "min": float(equiv_len.min()),
                    "max": float(equiv_len.max()),
                    "mean": float(equiv_len.mean()),
                    "median": float(np.median(equiv_len)),
                }

        # Actual edge lengths (m) when available
        if "dcEdge" in ds.variables:
            dc_stats = _summary_stats(ds.variables["dcEdge"][:])
            if dc_stats is not None:
                stats["dcEdge"] = dc_stats

        if "dvEdge" in ds.variables:
            dv_stats = _summary_stats(ds.variables["dvEdge"][:])
            if dv_stats is not None:
                stats["dvEdge"] = dv_stats

        # Polygon degree distribution
        if "nEdgesOnCell" in ds.variables:
            ne = np.asarray(ds.variables["nEdgesOnCell"][:], dtype=np.int64)
            if ne.size > 0:
                unique, counts = np.unique(ne, return_counts=True)
                stats["nEdgesOnCell"] = {
                    "min": int(ne.min()),
                    "max": int(ne.max()),
                    "mean": float(ne.mean()),
                    "counts": {int(u): int(c) for u, c in zip(unique, counts)},
                }

    if verbose:
        _print_stats(stats)

    return stats


def _print_quality_report(report: dict[str, Any]) -> None:
    """Print a concise human-readable diagnostic summary."""
    print(f"MPAS mesh check: {report['mesh_path']}")
    dims = report["dimensions"]
    if dims:
        dim_str = ", ".join(f"{k}={v}" for k, v in dims.items())
        print(f"  Dimensions: {dim_str}")

    metrics = report["metrics"]
    if "vertices_per_cell" in metrics:
        print(f"  nVertices / nCells: {metrics['vertices_per_cell']:.3f}")
    if "euler_characteristic" in metrics:
        print(f"  Euler characteristic (V - E + C): {metrics['euler_characteristic']}")

    for name, info in report["checks"].items():
        summary = ", ".join(f"{k}={v}" for k, v in info.items() if v is not None)
        print(f"  {name}: {summary}")

    if report["is_valid"]:
        print("  Status: PASS (no topology issues detected)")
    else:
        print(f"  Status: FAIL ({len(report['issues'])} issue(s) detected)")
        for issue in report["issues"]:
            print(f"    - {issue}")


def _print_stats(stats: dict[str, Any]) -> None:
    """Print a concise summary of MPAS mesh statistics."""
    print(f"MPAS mesh stats: {stats['mesh_path']}")
    dims = [
        f"{k}={stats[k]}"
        for k in ("nCells", "nVertices", "nEdges", "maxEdges", "vertexDegree")
        if k in stats
    ]
    if dims:
        print(f"  Dimensions: {', '.join(dims)}")
    if "lonRange" in stats and "latRange" in stats:
        lon0, lon1 = stats["lonRange"]
        lat0, lat1 = stats["latRange"]
        print(f"  Extent: lon=[{lon0:.3f}, {lon1:.3f}], lat=[{lat0:.3f}, {lat1:.3f}]")
    if "cellArea" in stats:
        ca = stats["cellArea"]
        print(
            f"  areaCell (km^2): min={ca['min']*1e-6:.3f}, max={ca['max']*1e-6:.3f}, "
            f"mean={ca['mean']*1e-6:.3f}, median={ca['median']*1e-6:.3f}, "
            f"total={ca['totalKm2']:,.1f}"
        )
    if stats.get("nInvalidAreaCells", 0) > 0:
        print(f"  Invalid areaCell count: {stats['nInvalidAreaCells']}")
    if "equivCellLength" in stats:
        el = stats["equivCellLength"]
        print(
            f"  sqrt(areaCell) (km): min={el['min']*1e-3:.3f}, max={el['max']*1e-3:.3f}, "
            f"mean={el['mean']*1e-3:.3f}, median={el['median']*1e-3:.3f}"
        )
    for key, label in (("dcEdge", "dcEdge (km)"), ("dvEdge", "dvEdge (km)")):
        if key in stats:
            s = stats[key]
            print(
                f"  {label}: min={s['min']*1e-3:.3f}, max={s['max']*1e-3:.3f}, "
                f"mean={s['mean']*1e-3:.3f}, median={s['median']*1e-3:.3f}"
            )
    if "nEdgesOnCell" in stats:
        ne = stats["nEdgesOnCell"]
        print(
            f"  nEdgesOnCell: min={ne['min']}, max={ne['max']}, "
            f"mean={ne['mean']:.2f}, counts={ne['counts']}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check MPAS NetCDF mesh topology and report summary statistics."
    )
    parser.add_argument("mesh_path", help="Path to MPAS NetCDF mesh file.")
    parser.add_argument(
        "--stats-only",
        action="store_true",
        help="Only print mesh summary statistics.",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Only run topology quality checks.",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress summary output; rely on exit code only.",
    )
    args = parser.parse_args(argv)

    verbose = not args.quiet
    is_valid = True

    if not args.stats_only:
        report = check_mpas_mesh_quality(args.mesh_path, verbose=verbose)
        is_valid = report["is_valid"]

    if not args.check_only:
        get_mesh_stats(args.mesh_path, verbose=verbose)

    return 0 if is_valid else 1


if __name__ == "__main__":
    sys.exit(main())
