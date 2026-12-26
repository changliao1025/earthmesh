"""Create geodesic vector buffer zones around coastlines."""

from __future__ import annotations

import os


def create_coastline_vector_buffer(
    sFilename_vector_in: str,
    sFilename_vector_out: str,
    dDistance_buffer_meter: float,
    iFlag_simplify_in: int = 1,
    dThreshold_area_island: float | None = None,
    iFlag_verbose_in: int = 0,
) -> int:
    """Create geodesic vector buffer zones around a preprocessed coastline vector using ``pyearthbuffer``.

    Parameters
    ----------
    sFilename_vector_in : str
        Path to the input coastline/land polygon vector file (e.g. produced by
        :func:`pyearthmesh.utility.coastline.preprocess_coastline.preprocess_coastline_vector`).
    sFilename_vector_out : str
        Output buffered vector file path.
    dDistance_buffer_meter : float
        Buffer distance in meters.
    iFlag_simplify_in : int, optional
        Buffer simplification mode (default: 1 = dissolve and split):
        - ``0``: No simplification (individual overlapping buffers)
        - ``1``: Dissolve overlapping buffers and split into individual polygons
    dThreshold_area_island : float | None, optional
        Optional minimum polygon area passed to ``pyearthbuffer.gcsbuffer_file``
        as ``min_area`` (default: ``None``).
    iFlag_verbose_in : int, optional
        Verbosity level (default: ``0``).

    Returns
    -------
    int
        Number of buffer features created.
    """
    try:
        from pyearthbuffer import gcsbuffer_file
    except ModuleNotFoundError as exc:
        if exc.name != "pyearthbuffer":
            raise
        raise ModuleNotFoundError(
            "create_coastline_vector_buffer requires pyearthbuffer; "
            "install it with `pip install pyearthbuffer` or `pip install pyearthmesh[buffer]`."
        ) from exc

    if not os.path.exists(sFilename_vector_in):
        raise FileNotFoundError(
            f"Input coastline vector file not found: {sFilename_vector_in}"
        )

    sWorkspace_output = os.path.dirname(sFilename_vector_out) or os.getcwd()
    os.makedirs(sWorkspace_output, exist_ok=True)

    n_buffered = gcsbuffer_file(
        sFilename_vector_in,
        sFilename_vector_out,
        dDistance_buffer_meter,
        dissolve=bool(iFlag_simplify_in),
        min_area=dThreshold_area_island,
        verbose=bool(iFlag_verbose_in),
    )

    return n_buffered
