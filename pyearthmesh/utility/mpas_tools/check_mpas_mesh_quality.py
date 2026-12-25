"""Diagnostic utilities for validating MPAS NetCDF meshes (raw or culled).

Designed to catch degenerate topology that causes ``MpasMeshConverter.x`` to
fail during ``Order vertices on cell.`` (for example,
``vector::_M_range_check: __n (which is 0) >= this->size() (which is 0)``)
after ``MpasCellCuller.x`` removes cells along a complex boundary.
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
        _print_report(report)

    return report


def _print_report(report: dict[str, Any]) -> None:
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check MPAS NetCDF mesh (raw or culled) topology and quality."
    )
    parser.add_argument("mesh_path", help="Path to MPAS NetCDF mesh file.")
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress summary output; rely on exit code only.",
    )
    args = parser.parse_args(argv)
    report = check_mpas_mesh_quality(args.mesh_path, verbose=not args.quiet)
    return 0 if report["is_valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
