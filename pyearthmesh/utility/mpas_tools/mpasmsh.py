import numpy
import numpy as np
import xarray
from jigsawpy import jigsaw_msh_t
from mpas_tools.mesh.creation.util import circumcenter, lonlat2xyz
from netCDF4 import Dataset as NetCDFFile
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import distance


def subtract_critical_passages(dsMask, dsPassages):
    """
    Subtract the masks associated with one or more passages from the land
    mask.

    Parameters
    ----------
    dsMask : `xarray.Dataset`
        The mask to which critical passages should be added
    dsPassages : `xarray.Dataset`
        The transect masks defining critical passages to be kept open for
        ocean flow

    Returns
    -------
    dsMask : `xarray.Dataset`
        The mask with critical passages included
    """
    # Authors: Darren Engwirda

    dsMask = dsMask.copy()

    nTransects = dsPassages.sizes["nTransects"]
    for transectIndex in range(nTransects):
        index = dsPassages.transectCellMasks[:, transectIndex] > 0
        dsMask.regionCellMasks[index, 0] = 0

    return dsMask


def mask_reachable_ocean(dsMesh, dsMask, fcSeed):
    """
    Return a new land mask that ensures all ocean cells are "reachable" from
    (at least) one of the ocean points. Isolated patches of ocean cells will
    be added to the land mask.

    Parameters
    ----------
    dsMesh : `xarray.Dataset`
        The unculled base mesh object to which the land mask is applied.

    dsMask : `xarray.Dataset`
        The current land mask.

    fcSeed : `geometric_features.FeatureCollection`
        A set of "seed" points associated with the ocean domain. Used to
        determine which cells in the ocean mesh are "unreachable" wrt. the
        land mask via a flood-fill.

    Returns
    -------
    dsMask : `xarray.Dataset`
        The updated land mask, with the set of unreachable ocean cells added.
    """
    # Authors: Darren Engwirda

    dsMask = dsMask.copy()

    cellMasks = numpy.array(dsMask.regionCellMasks[:, 0])

    nCells = dsMesh.sizes["nCells"]

    # a sparse matrix representation of masked cell-to-cell connectivity
    iNext = +0
    iPtrs = numpy.zeros(nCells + 1, dtype=int)
    xData = numpy.zeros(nCells * dsMesh.sizes["maxEdges"], dtype=int)
    iCols = numpy.zeros(nCells * dsMesh.sizes["maxEdges"], dtype=int)

    countOnCell = numpy.array(dsMesh.nEdgesOnCell)
    cellsOnCell = numpy.array(dsMesh.cellsOnCell)

    # add graph edges between adjacent cells as long as they share common
    # mask entries
    for iCell in range(nCells):
        for iEdge in range(countOnCell[iCell]):
            iPair = cellsOnCell[iCell, iEdge] - 1
            if cellMasks[iCell] == cellMasks[iPair]:
                xData[iNext] = +1
                iCols[iNext] = iPair
                iNext = iNext + 1

        iPtrs[iCell + 1] = iNext

    xData.resize(iPtrs[nCells])
    iCols.resize(iPtrs[nCells])

    spMesh = csr_matrix((xData, iCols, iPtrs), dtype=int)

    # find "connected" parts of masked mesh, as the connected components of
    # the masked cell-to-cell matrix
    nLabel, labels = connected_components(
        csgraph=spMesh, directed=False, return_labels=True
    )

    # set seedMasks = +1 for the cells closest to any "seed" points defined
    # for the ocean
    seedMasks = numpy.zeros(nCells, dtype=int)

    x, y, z = lonlat2xyz(dsMesh.lonCell, dsMesh.latCell, R=1.0e0)

    xyzCell = numpy.empty((nCells, 3), dtype=float)
    xyzCell[:, 0] = x
    xyzCell[:, 1] = y
    xyzCell[:, 2] = z

    for feature in fcSeed.features:
        point = feature["geometry"]["coordinates"]

        x, y, z = lonlat2xyz(point[0], point[1], R=1.0e0)

        index = distance.cdist([[x, y, z]], xyzCell).argmin()

        if cellMasks[index] == 0:
            seedMasks[index] = +1

    # reset the land mask: mark all cells in any "connected" component that
    # contains an ocean point as 0
    dsMask.regionCellMasks[:, 0] = +1

    for iLabel in range(nLabel):
        labelMasks = seedMasks[labels == iLabel]
        if numpy.any(labelMasks > +0):
            dsMask.regionCellMasks[labels == iLabel, 0] = 0

    return dsMask


def inject_edge_tags(mesh):
    """
    Injects "edge" ID-tags onto nodes, flagging MPAS cells associated
    with (Delaunay) edge constraints.

    Parameters
    ----------
    mesh : jigsaw_msh_t
        A JIGSAW mesh object, modified in-place.

    """
    # Authors: Darren Engwirda

    if mesh.edge2 is not None:
        for epos in range(mesh.edge2.size):

            inod = mesh.edge2["index"][epos, 0]
            jnod = mesh.edge2["index"][epos, 1]
            itag = mesh.edge2["IDtag"][epos]

            mesh.point["IDtag"][inod] = max(itag, mesh.point["IDtag"][inod])

            mesh.point["IDtag"][jnod] = max(itag, mesh.point["IDtag"][jnod])

    return


def enforce_spherical_delaunay(mesh, max_passes=20, tol=1e-12):
    """Flip unconstrained non-Delaunay interior edges on a spherical JIGSAW mesh.

    On a unit sphere, an interior edge ``(a, b)`` shared by CCW outward triangles
    ``(a, b, c)`` and ``(b, a, d)`` violates the spherical Delaunay condition
    when ``d`` lies strictly inside the spherical circumcircle of ``(a, b, c)``,
    i.e. ``dot(cross(b - a, c - a), d - a) > 0``.

    Constrained edges listed in ``mesh.edge2`` are never flipped.

    Parameters
    ----------
    mesh : jigsaw_msh_t
        A spherical JIGSAW mesh object (``vert3`` and ``tria3`` populated).
        Modified in-place.
    max_passes : int, optional
        Maximum number of vectorized flip passes. Default is 20.
    tol : float, optional
        Relative tolerance on the spherical in-circle determinant. Default is 1e-12.

    Returns
    -------
    int
        Total number of unconstrained edges flipped.
    """
    if (
        getattr(mesh, "vert3", None) is None
        or mesh.vert3.size == 0
        or getattr(mesh, "tria3", None) is None
        or mesh.tria3.size == 0
    ):
        return 0

    pts = np.asarray(mesh.vert3["coord"], dtype=np.float64)
    norms = np.linalg.norm(pts, axis=1, keepdims=True)
    pts = pts / np.where(norms > 0.0, norms, 1.0)
    tris = np.asarray(mesh.tria3["index"], dtype=np.int64).copy()
    n_pts = len(pts)
    n_tris = len(tris)
    if n_tris < 2:
        return 0

    # Normalize to consistent outward CCW winding for the in-circle test,
    # then restore original winding convention at the end.
    p0, p1, p2 = pts[tris[:, 0]], pts[tris[:, 1]], pts[tris[:, 2]]
    dots = np.einsum("ij,ij->i", np.cross(p1 - p0, p2 - p0), p0)
    was_inward = int((dots < 0).sum()) > int((dots >= 0).sum())
    neg = dots < 0
    if neg.any():
        tris[neg, 1], tris[neg, 2] = tris[neg, 2].copy(), tris[neg, 1].copy()

    constrained = set()
    if getattr(mesh, "edge2", None) is not None and mesh.edge2.size > 0:
        e2 = np.asarray(mesh.edge2["index"], dtype=np.int64)
        u = np.minimum(e2[:, 0], e2[:, 1])
        v = np.maximum(e2[:, 0], e2[:, 1])
        constrained = {(int(a) * n_pts + int(b)) for a, b in zip(u, v)}

    total_flips = 0
    for _ in range(max_passes):
        edges_u = np.concatenate([tris[:, 0], tris[:, 1], tris[:, 2]])
        edges_v = np.concatenate([tris[:, 1], tris[:, 2], tris[:, 0]])
        edges_opp = np.concatenate([tris[:, 2], tris[:, 0], tris[:, 1]])
        edges_tri = np.tile(np.arange(n_tris, dtype=np.int64), 3)

        emin = np.minimum(edges_u, edges_v)
        emax = np.maximum(edges_u, edges_v)
        keys = emin * n_pts + emax
        order = np.argsort(keys)
        keys_s = keys[order]

        # Match interior edges (appear consecutively twice after sorting)
        same = keys_s[:-1] == keys_s[1:]
        idx1 = order[:-1][same]
        idx2 = order[1:][same]
        edge_keys = keys_s[:-1][same]

        ta = edges_u[idx1]
        tb = edges_v[idx1]
        tc = edges_opp[idx1]
        td = edges_opp[idx2]
        pa, pb, pc, pd = pts[ta], pts[tb], pts[tc], pts[td]
        n1 = np.cross(pb - pa, pc - pa)
        n1_norm = np.linalg.norm(n1, axis=1)
        incircle = np.einsum("ij,ij->i", n1, pd - pa)
        bad_idx = np.where(incircle > tol * n1_norm)[0]
        if bad_idx.size == 0:
            break

        existing_edges = set(keys_s.tolist())
        used_tris = set()
        flips_this_pass = 0
        for k in bad_idx:
            ek = int(edge_keys[k])
            if ek in constrained:
                continue
            t1 = int(edges_tri[idx1[k]])
            t2 = int(edges_tri[idx2[k]])
            if t1 in used_tris or t2 in used_tris:
                continue
            a, b, c, d = int(ta[k]), int(tb[k]), int(tc[k]), int(td[k])
            if c == d:
                continue
            new_key = min(c, d) * n_pts + max(c, d)
            if new_key in existing_edges:
                continue
            na = np.cross(pts[d] - pts[a], pts[c] - pts[a])
            nb = np.cross(pts[c] - pts[b], pts[d] - pts[b])
            if np.dot(na, pts[a]) <= 0.0 or np.dot(nb, pts[b]) <= 0.0:
                continue
            tris[t1] = (a, d, c)
            tris[t2] = (b, c, d)
            used_tris.add(t1)
            used_tris.add(t2)
            existing_edges.add(new_key)
            flips_this_pass += 1

        total_flips += flips_this_pass
        if flips_this_pass == 0:
            break

    if total_flips > 0:
        if was_inward:
            tris[:, 1], tris[:, 2] = tris[:, 2].copy(), tris[:, 1].copy()
        mesh.tria3["index"] = tris.astype(mesh.tria3["index"].dtype)

    return total_flips


def jigsaw_mesh_to_netcdf(mesh, output_name, on_sphere, sphere_radius=None):
    """
    Converts mesh data defined in JIGSAW format to MPAS NetCDF format

    Parameters
    ----------
    mesh : jigsaw_msh_t
        A JIGSAW mesh object
    output_name: str
        The name of the output file
    on_sphere : bool
        Whether the mesh is spherical or planar
    sphere_radius : float, optional
        The radius of the sphere in meters.  If ``on_sphere=True`` this argument
        is required, otherwise it is ignored.
    """
    # Authors: Phillip J. Wolfram, Matthew Hoffman, Xylar Asay-Davis
    #          and Darren Engwirda

    grid = NetCDFFile(output_name, "w", format="NETCDF3_CLASSIC")
    # grid = NetCDFFile(output_name, 'w', format='NETCDF4')

    # Get dimensions
    # Get nCells
    nCells = mesh.point.shape[0]

    # Get vertexDegree and nVertices
    vertexDegree = 3  # always triangles
    nVertices = mesh.tria3.shape[0]

    if vertexDegree != 3:
        ValueError(
            "This script can only compute vertices with triangular "
            "dual meshes currently."
        )

    grid.createDimension("nCells", nCells)
    grid.createDimension("nVertices", nVertices)
    grid.createDimension("vertexDegree", vertexDegree)

    # Create cell variables and sphere_radius
    if mesh.vert3.size > 0:
        xCell_full = np.asarray(mesh.vert3["coord"][:, 0], dtype=np.float64).copy()
        yCell_full = np.asarray(mesh.vert3["coord"][:, 1], dtype=np.float64).copy()
        zCell_full = np.asarray(mesh.vert3["coord"][:, 2], dtype=np.float64).copy()
    else:
        xCell_full = np.asarray(mesh.vert2["coord"][:, 0], dtype=np.float64).copy()
        yCell_full = np.asarray(mesh.vert2["coord"][:, 1], dtype=np.float64).copy()
        zCell_full = np.zeros(nCells, dtype=np.float64)

    for cells in [xCell_full, yCell_full, zCell_full]:
        assert cells.shape[0] == nCells, (
            "Number of anticipated nodes is " "not correct!"
        )
    if on_sphere:
        grid.on_a_sphere = "YES"
        grid.sphere_radius = sphere_radius
        # Project cell centers onto the exact sphere of radius sphere_radius (meters)
        # so radial drift from JIGSAW does not tilt triangle planes or invert circumcenters.
        radii = np.sqrt(xCell_full**2 + yCell_full**2 + zCell_full**2)
        valid_r = radii > 0.0
        scale = np.where(valid_r, sphere_radius / np.where(valid_r, radii, 1.0), 1.0)
        xCell_full *= scale
        yCell_full *= scale
        zCell_full *= scale

        # Flip any unconstrained non-Delaunay interior edges before computing circumcenters
        n_flips = enforce_spherical_delaunay(mesh)
        if n_flips > 0:
            print(
                f"Flipped {n_flips} unconstrained non-Delaunay spherical edge(s) "
                "before MPAS conversion."
            )
    else:
        grid.on_a_sphere = "NO"
        grid.sphere_radius = 0.0

    # Create cellsOnVertex
    cellsOnVertex_full = mesh.tria3["index"] + 1
    assert cellsOnVertex_full.shape == (
        nVertices,
        vertexDegree,
    ), "cellsOnVertex_full is not the right shape!"

    # Create vertex variables
    xVertex_full = np.zeros((nVertices,))
    yVertex_full = np.zeros((nVertices,))
    zVertex_full = np.zeros((nVertices,))

    for iVertex in range(nVertices):
        cell1 = cellsOnVertex_full[iVertex, 0]
        cell2 = cellsOnVertex_full[iVertex, 1]
        cell3 = cellsOnVertex_full[iVertex, 2]

        x1 = xCell_full[cell1 - 1]
        y1 = yCell_full[cell1 - 1]
        z1 = zCell_full[cell1 - 1]
        x2 = xCell_full[cell2 - 1]
        y2 = yCell_full[cell2 - 1]
        z2 = zCell_full[cell2 - 1]
        x3 = xCell_full[cell3 - 1]
        y3 = yCell_full[cell3 - 1]
        z3 = zCell_full[cell3 - 1]

        # pv = circumcenter(on_sphere, x1, y1, z1, x2, y2, z2, x3, y3, z3)
        # xVertex_full[iVertex] = pv.x
        # yVertex_full[iVertex] = pv.y
        # zVertex_full[iVertex] = pv.z

        # the mpas tool was updated, so this function is now updated
        x, y, z = circumcenter(on_sphere, x1, y1, z1, x2, y2, z2, x3, y3, z3)
        xVertex_full[iVertex] = x
        yVertex_full[iVertex] = y
        zVertex_full[iVertex] = z

    xCell = grid.createVariable("xCell", "f8", ("nCells",))
    yCell = grid.createVariable("yCell", "f8", ("nCells",))
    zCell = grid.createVariable("zCell", "f8", ("nCells",))
    featureTagCell = grid.createVariable("featureTagCell", "i4", ("nCells",))
    xVertex = grid.createVariable("xVertex", "f8", ("nVertices",))
    yVertex = grid.createVariable("yVertex", "f8", ("nVertices",))
    zVertex = grid.createVariable("zVertex", "f8", ("nVertices",))
    featureTagVertex = grid.createVariable("featureTagVertex", "i4", ("nVertices",))
    cellsOnVertex = grid.createVariable(
        "cellsOnVertex",
        "i4",
        (
            "nVertices",
            "vertexDegree",
        ),
    )
    # grid.enddef()

    xCell[:] = xCell_full
    yCell[:] = yCell_full
    zCell[:] = zCell_full
    featureTagCell[:] = mesh.point["IDtag"]
    xVertex[:] = xVertex_full
    yVertex[:] = yVertex_full
    zVertex[:] = zVertex_full
    featureTagVertex[:] = mesh.tria3["IDtag"]
    cellsOnVertex[:] = cellsOnVertex_full

    grid.close()
    return
