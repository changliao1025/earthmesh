import os

from pyearthmesh.utility.coastline.create_coastline_vector_buffer import (
    create_coastline_vector_buffer,
)
from pyearthmesh.utility.coastline.preprocess_coastline import (
    preprocess_coastline_vector,
)

dThreshold_area_island = 1000 * 1000 * 10  # 10 km2
dDistance_buffer_meter = 10000  # 10 km

sResolution_buffer = str(int(dDistance_buffer_meter / 1000)) + "km"

sResolution_nature_earth_coastline = "10m"
sWorkspace_data = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data"))
sWorkspace_out = os.path.join(sWorkspace_data, "healpix")
os.makedirs(sWorkspace_out, exist_ok=True)

sFilename_coastline = preprocess_coastline_vector(
    sWorkspace_output=sWorkspace_out,
    sResolution_nature_earth_coastline_in=sResolution_nature_earth_coastline,
    iFlag_antarctic_in=0,
    dThreshold_area_island=dThreshold_area_island,
    iFlag_verbose_in=1,
)

sFilename_out = os.path.join(
    sWorkspace_out,
    "coastline_buffer_"
    + sResolution_nature_earth_coastline
    + "_"
    + sResolution_buffer
    + ".parquet",
)

create_coastline_vector_buffer(
    sFilename_vector_in=sFilename_coastline,
    sFilename_vector_out=sFilename_out,
    dDistance_buffer_meter=dDistance_buffer_meter,
    iFlag_simplify_in=1,  # Dissolve overlapping buffers
    dThreshold_area_island=dThreshold_area_island,
    iFlag_verbose_in=1,
)
