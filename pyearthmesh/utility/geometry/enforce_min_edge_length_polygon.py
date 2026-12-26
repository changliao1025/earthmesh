"""Topology-preserving minimum edge length enforcement for coastline polygons."""

from __future__ import annotations

import heapq
import logging
import math
import os
from collections import defaultdict
from typing import Iterable

from osgeo import ogr
from pyearth.gis.geometry.calculate_distance_based_on_longitude_latitude import (
    calculate_distance_based_on_longitude_latitude,
)
from pyearth.gis.geometry.calculate_spherical_triangle_area import (
    calculate_spherical_triangle_area,
)

try:
    from rtree.index import Index as _RTreeIndex

    _HAS_RTREE = True
except ImportError:
    _RTreeIndex = None
    _HAS_RTREE = False

logger = logging.getLogger(__name__)

_EPS = 1e-12


def _triangle_area_m2(
    ax: float, ay: float, bx: float, by: float, cx: float, cy: float
) -> float:
    """Spherical triangle area in m² via pyearth (returns 0.0 for collinear vertices)."""
    try:
        return float(calculate_spherical_triangle_area([ax, bx, cx], [ay, by, cy]))
    except ValueError:
        return 0.0


def _orient2d(
    ax: float, ay: float, bx: float, by: float, cx: float, cy: float
) -> float:
    """Signed 2D cross product (b - a) x (c - a)."""
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _on_segment(
    ax: float, ay: float, bx: float, by: float, px: float, py: float
) -> bool:
    """Return True if point p lies within the closed bounding box of segment (a, b)."""
    return (
        min(ax, bx) - _EPS <= px <= max(ax, bx) + _EPS
        and min(ay, by) - _EPS <= py <= max(ay, by) + _EPS
    )


def _segments_intersect(
    ax: float,
    ay: float,
    bx: float,
    by: float,
    cx: float,
    cy: float,
    dx: float,
    dy: float,
) -> bool:
    """Return True if closed segments (a, b) and (c, d) intersect."""
    if (
        max(ax, bx) + _EPS < min(cx, dx)
        or max(cx, dx) + _EPS < min(ax, bx)
        or max(ay, by) + _EPS < min(cy, dy)
        or max(cy, dy) + _EPS < min(ay, by)
    ):
        return False

    o1 = _orient2d(ax, ay, bx, by, cx, cy)
    o2 = _orient2d(ax, ay, bx, by, dx, dy)
    o3 = _orient2d(cx, cy, dx, dy, ax, ay)
    o4 = _orient2d(cx, cy, dx, dy, bx, by)

    if (o1 > _EPS and o2 < -_EPS or o1 < -_EPS and o2 > _EPS) and (
        o3 > _EPS and o4 < -_EPS or o3 < -_EPS and o4 > _EPS
    ):
        return True

    if abs(o1) <= _EPS and _on_segment(ax, ay, bx, by, cx, cy):
        return True
    if abs(o2) <= _EPS and _on_segment(ax, ay, bx, by, dx, dy):
        return True
    if abs(o3) <= _EPS and _on_segment(cx, cy, dx, dy, ax, ay):
        return True
    if abs(o4) <= _EPS and _on_segment(cx, cy, dx, dy, bx, by):
        return True

    return False


def _point_in_triangle_closed(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
    cx: float,
    cy: float,
) -> bool:
    """Return True if point p lies inside or on the boundary of triangle (a, b, c)."""
    if (
        px < min(ax, bx, cx) - _EPS
        or px > max(ax, bx, cx) + _EPS
        or py < min(ay, by, cy) - _EPS
        or py > max(ay, by, cy) + _EPS
    ):
        return False

    d1 = _orient2d(ax, ay, bx, by, px, py)
    d2 = _orient2d(bx, by, cx, cy, px, py)
    d3 = _orient2d(cx, cy, ax, ay, px, py)

    has_neg = (d1 < -_EPS) or (d2 < -_EPS) or (d3 < -_EPS)
    has_pos = (d1 > _EPS) or (d2 > _EPS) or (d3 > _EPS)
    return not (has_neg and has_pos)


class _EdgeSpatialIndex:
    """Dynamic bounding-box spatial index for polygon edges (R-tree with grid fallback)."""

    def __init__(self, cell_size: float = 0.05) -> None:
        self._use_rtree = _HAS_RTREE
        if self._use_rtree:
            self._rtree = _RTreeIndex()
            self._bboxes: dict[int, tuple[float, float, float, float]] = {}
        else:
            self._cell_size = max(cell_size, 1e-4)
            self._cells: dict[tuple[int, int], set[int]] = defaultdict(set)
            self._edge_cells: dict[int, list[tuple[int, int]]] = {}

    def _cell_range(
        self, minx: float, miny: float, maxx: float, maxy: float
    ) -> Iterable[tuple[int, int]]:
        cs = self._cell_size
        ix0 = math.floor(minx / cs)
        ix1 = math.floor(maxx / cs)
        iy0 = math.floor(miny / cs)
        iy1 = math.floor(maxy / cs)
        for ix in range(ix0, ix1 + 1):
            for iy in range(iy0, iy1 + 1):
                yield (ix, iy)

    def insert(self, edge_id: int, bbox: tuple[float, float, float, float]) -> None:
        if self._use_rtree:
            self._rtree.insert(edge_id, bbox)
            self._bboxes[edge_id] = bbox
        else:
            cells = list(self._cell_range(*bbox))
            self._edge_cells[edge_id] = cells
            for cell in cells:
                self._cells[cell].add(edge_id)

    def delete(self, edge_id: int) -> None:
        if self._use_rtree:
            bbox = self._bboxes.pop(edge_id, None)
            if bbox is not None:
                self._rtree.delete(edge_id, bbox)
        else:
            cells = self._edge_cells.pop(edge_id, None)
            if cells is not None:
                for cell in cells:
                    bucket = self._cells.get(cell)
                    if bucket is not None:
                        bucket.discard(edge_id)

    def query(self, bbox: tuple[float, float, float, float]) -> list[int]:
        if self._use_rtree:
            return list(self._rtree.intersection(bbox))
        seen: set[int] = set()
        for cell in self._cell_range(*bbox):
            bucket = self._cells.get(cell)
            if bucket:
                seen.update(bucket)
        return list(seen)


def _extract_ring_coords(ring: ogr.Geometry) -> list[tuple[float, float]]:
    """Extract unique consecutive ring vertices without the duplicated closing point."""
    n = ring.GetPointCount()
    if n < 4:
        return []
    pts: list[tuple[float, float]] = []
    for idx in range(n):
        x, y = ring.GetX(idx), ring.GetY(idx)
        if not pts or abs(x - pts[-1][0]) > _EPS or abs(y - pts[-1][1]) > _EPS:
            pts.append((x, y))
    if (
        len(pts) >= 2
        and abs(pts[0][0] - pts[-1][0]) <= _EPS
        and abs(pts[0][1] - pts[-1][1]) <= _EPS
    ):
        pts.pop()
    return pts


def _enforce_single_polygon(poly: ogr.Geometry, dDistance_meter: float) -> ogr.Geometry:
    """Enforce minimum geodesic edge length on a single OGR Polygon while preserving topology."""
    n_rings = poly.GetGeometryCount()
    if n_rings == 0:
        return poly.Clone()

    ring_coords: list[list[tuple[float, float]]] = []
    for r_idx in range(n_rings):
        ring = poly.GetGeometryRef(r_idx)
        pts = _extract_ring_coords(ring)
        if len(pts) < 3:
            if r_idx == 0:
                return poly.Clone()
            continue
        ring_coords.append(pts)

    xs: list[float] = []
    ys: list[float] = []
    ring_ids: list[int] = []
    prev_v: list[int] = []
    next_v: list[int] = []
    alive: list[bool] = []
    edge_ver: list[int] = []
    ring_size: list[int] = []
    ring_head: list[int] = []

    for r_idx, pts in enumerate(ring_coords):
        start_vid = len(xs)
        m = len(pts)
        ring_size.append(m)
        ring_head.append(start_vid)
        for j, (x, y) in enumerate(pts):
            xs.append(x)
            ys.append(y)
            ring_ids.append(r_idx)
            prev_v.append(start_vid + (j - 1) % m)
            next_v.append(start_vid + (j + 1) % m)
            alive.append(True)
            edge_ver.append(0)

    approx_deg = max(dDistance_meter / 111320.0, 1e-4)
    spatial_index = _EdgeSpatialIndex(cell_size=approx_deg * 2.0)
    heap: list[tuple[float, int, int]] = []

    for u in range(len(xs)):
        v = next_v[u]
        bbox = (
            min(xs[u], xs[v]),
            min(ys[u], ys[v]),
            max(xs[u], xs[v]),
            max(ys[u], ys[v]),
        )
        spatial_index.insert(u, bbox)
        dist_m = float(
            calculate_distance_based_on_longitude_latitude(xs[u], ys[u], xs[v], ys[v])
        )
        if dist_m < dDistance_meter:
            heapq.heappush(heap, (dist_m, u, 0))

    def _can_remove_vertex(cand: int) -> bool:
        r_idx = ring_ids[cand]
        if ring_size[r_idx] <= 3:
            return False
        p = prev_v[cand]
        q = next_v[cand]
        if p == q:
            return False
        px, py = xs[p], ys[p]
        cx, cy = xs[cand], ys[cand]
        qx, qy = xs[q], ys[q]
        if abs(px - qx) <= _EPS and abs(py - qy) <= _EPS:
            return False

        tri_bbox = (
            min(px, cx, qx) - _EPS,
            min(py, cy, qy) - _EPS,
            max(px, cx, qx) + _EPS,
            max(py, cy, qy) + _EPS,
        )
        prev_p = prev_v[p]

        for e_start in spatial_index.query(tri_bbox):
            if not alive[e_start]:
                continue
            if e_start == p or e_start == cand:
                continue
            e_end = next_v[e_start]
            if not alive[e_end]:
                continue

            # Edges incident to p or q: ensure the new chord doesn't fold back onto them
            if e_start == prev_p and e_end == p:
                if abs(
                    _orient2d(px, py, qx, qy, xs[e_start], ys[e_start])
                ) <= _EPS and _on_segment(px, py, qx, qy, xs[e_start], ys[e_start]):
                    return False
                continue
            if e_start == q:
                if abs(
                    _orient2d(px, py, qx, qy, xs[e_end], ys[e_end])
                ) <= _EPS and _on_segment(px, py, qx, qy, xs[e_end], ys[e_end]):
                    return False
                continue

            ex1, ey1 = xs[e_start], ys[e_start]
            ex2, ey2 = xs[e_end], ys[e_end]

            # Guard 1: new chord (p, q) must not intersect any non-adjacent edge
            if _segments_intersect(px, py, qx, qy, ex1, ey1, ex2, ey2):
                return False

            # Guard 2: no vertex of any other edge/ring may lie inside triangle (p, cand, q)
            if _point_in_triangle_closed(ex1, ey1, px, py, cx, cy, qx, qy):
                return False
            if _point_in_triangle_closed(ex2, ey2, px, py, cx, cy, qx, qy):
                return False

        return True

    def _remove_vertex(cand: int) -> None:
        r_idx = ring_ids[cand]
        p = prev_v[cand]
        q = next_v[cand]

        spatial_index.delete(p)
        spatial_index.delete(cand)

        alive[cand] = False
        ring_size[r_idx] -= 1
        if ring_head[r_idx] == cand:
            ring_head[r_idx] = q

        next_v[p] = q
        prev_v[q] = p

        edge_ver[cand] += 1
        edge_ver[p] += 1

        new_bbox = (
            min(xs[p], xs[q]),
            min(ys[p], ys[q]),
            max(xs[p], xs[q]),
            max(ys[p], ys[q]),
        )
        spatial_index.insert(p, new_bbox)

        new_dist = float(
            calculate_distance_based_on_longitude_latitude(xs[p], ys[p], xs[q], ys[q])
        )
        if new_dist < dDistance_meter:
            heapq.heappush(heap, (new_dist, p, edge_ver[p]))

    modified = False
    while heap:
        _, u, ver = heapq.heappop(heap)
        if not alive[u] or edge_ver[u] != ver:
            continue
        r_idx = ring_ids[u]
        if ring_size[r_idx] <= 3:
            continue
        v = next_v[u]
        if not alive[v]:
            continue

        # Prefer dropping the endpoint with smaller spherical triangle area (Visvalingam-Whyatt heuristic)
        u_prev = prev_v[u]
        v_next = next_v[v]
        area_u = _triangle_area_m2(xs[u_prev], ys[u_prev], xs[u], ys[u], xs[v], ys[v])
        area_v = _triangle_area_m2(xs[u], ys[u], xs[v], ys[v], xs[v_next], ys[v_next])
        candidates = (u, v) if area_u <= area_v else (v, u)

        for cand in candidates:
            if _can_remove_vertex(cand):
                _remove_vertex(cand)
                modified = True
                break

    if not modified:
        return poly.Clone()

    new_poly = ogr.Geometry(ogr.wkbPolygon)
    for r_idx in range(len(ring_coords)):
        head = ring_head[r_idx]
        ring_geom = ogr.Geometry(ogr.wkbLinearRing)
        curr = head
        count = 0
        while True:
            ring_geom.AddPoint_2D(xs[curr], ys[curr])
            curr = next_v[curr]
            count += 1
            if curr == head or count > ring_size[r_idx] + 1:
                break
        ring_geom.AddPoint_2D(xs[head], ys[head])
        new_poly.AddGeometry(ring_geom)

    if new_poly.IsEmpty() or not new_poly.IsValid():
        logger.warning(
            "Enforced polygon failed validity check; keeping original polygon geometry."
        )
        return poly.Clone()

    return new_poly


def enforce_min_edge_length_geometry(
    geom: ogr.Geometry, dDistance_meter: float
) -> ogr.Geometry:
    """Enforce a minimum geodesic edge length on an OGR Polygon or MultiPolygon.

    Parameters
    ----------
    geom : ogr.Geometry
        Input valid OGR Polygon or MultiPolygon in geographic coordinates (lon, lat).
    dDistance_meter : float
        Minimum edge length threshold in meters (must be > 0).

    Returns
    -------
    ogr.Geometry
        Simplified valid geometry with short edges collapsed wherever topology permits.
    """
    if dDistance_meter <= 0:
        raise ValueError(f"dDistance_meter must be > 0, got {dDistance_meter}")
    if geom is None or geom.IsEmpty():
        return geom.Clone() if geom is not None else geom

    gtype = ogr.GT_Flatten(geom.GetGeometryType())
    if gtype == ogr.wkbPolygon:
        return _enforce_single_polygon(geom, dDistance_meter)
    if gtype == ogr.wkbMultiPolygon:
        out_multi = ogr.Geometry(ogr.wkbMultiPolygon)
        for i in range(geom.GetGeometryCount()):
            part = geom.GetGeometryRef(i)
            out_multi.AddGeometry(_enforce_single_polygon(part, dDistance_meter))
        if out_multi.IsEmpty() or not out_multi.IsValid():
            return geom.Clone()
        return out_multi

    return geom.Clone()


def enforce_min_edge_length_polygon(
    sFilename_vector_in: str,
    sFilename_vector_out: str,
    dDistance_meter: float,
    verbose: bool = False,
) -> str:
    """Enforce a minimum geodesic edge length across all polygons in a vector file.

    Preserves polygon topology (no self-intersections, no hole crossings, no ring collapse)
    while prioritizing the shortest geodesic edges in meters.

    Parameters
    ----------
    sFilename_vector_in : str
        Path to the input polygon vector file (EPSG:4326 lon/lat).
    sFilename_vector_out : str
        Path to the output polygon vector file.
    dDistance_meter : float
        Minimum edge length threshold in meters (must be > 0).
    verbose : bool, default=False
        If True, log vertex reduction summary.

    Returns
    -------
    str
        Path to the output vector file (``sFilename_vector_out``).
    """
    if dDistance_meter <= 0:
        raise ValueError(f"dDistance_meter must be > 0, got {dDistance_meter}")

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

        out_dir = os.path.dirname(sFilename_vector_out)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)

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
            n_features = 0
            for pFeat in pLayer_in:
                pGeom = pFeat.GetGeometryRef()
                if pGeom is None or pGeom.IsEmpty():
                    continue
                pGeom_out = enforce_min_edge_length_geometry(pGeom, dDistance_meter)
                pFeat_out = ogr.Feature(pOut_defn)
                for i in range(pOut_defn.GetFieldCount()):
                    pFeat_out.SetField(i, pFeat.GetField(i))
                pFeat_out.SetGeometry(pGeom_out)
                pLayer_out.CreateFeature(pFeat_out)
                pFeat_out = None
                n_features += 1

            if verbose:
                logger.info(
                    "Enforced minimum edge length (%.1f m) on %d feature(s): %s",
                    dDistance_meter,
                    n_features,
                    sFilename_vector_out,
                )
        finally:
            pDs_out = None
    finally:
        pDs_in = None

    return sFilename_vector_out
