# Coastline & Land-Ocean Mask Preprocessing

This package (`pyearthmesh.utility.coastline`) implements a modular separation of concerns for coastline preprocessing, vector buffering, raster buffering, river-network reconciliation, and land mesh-cell extraction:

- `preprocess_coastline.py`: vector coastline retrieval (Natural Earth or user-provided), cleaning/simplification, river reconciliation, rasterization, and end-to-end orchestration.
- `create_coastline_vector_buffer.py`: geodesic vector buffering only (`pyearthbuffer.gcsbuffer_file`).
- `create_coastline_raster_buffer.py`: raster-space pixel buffering + ±180° antimeridian wrap fixing only.

## End-to-End Preprocessing Flow

```mermaid
flowchart TD
    Start["preprocess_coastline_and_land_ocean_mask()"] --> CacheCheck{"not force and cached\nvector (+ raster if rasterize)?"}
    CacheCheck -- "Yes (cache hit)" --> ReturnDict["Return dict:\ncoastline_vector, coastline_vector_buffered,\ncoastline_raster, nrow_space, ncolumn_space"]

    CacheCheck -- "No" --> SourceCheck{"sFilename_coastline_boundary\nprovided and exists?"}

    subgraph S1["1. Vector Coastline Retrieval & Cleaning — preprocess_coastline.py"]
        SourceCheck -- "Yes" --> CustomVec["Use user-provided coastline vector"]
        SourceCheck -- "No" --> NEFallback["Download Natural Earth land\n(land_ocean_mask_naturalearth.parquet)"]
        CustomVec --> AntCheck{"not antarctic?"}
        NEFallback --> AntCheck
        AntCheck -- "Yes" --> FilterAnt["filter_antarctic_polygons()\nFilter max_y < -60 deg\n(land_ocean_mask_wo_antarctic.parquet)"]
        AntCheck -- "No" --> SmallIsland{"dThreshold_area_island > 0?"}
        FilterAnt --> SmallIsland
        SmallIsland -- "Yes" --> RemoveSmall["remove_small_polygon()\n(land_ocean_mask_wo_island.parquet)"]
        SmallIsland -- "No" --> RingsCheck{"remove_internal_rings?"}
        RemoveSmall --> RingsCheck
        RingsCheck -- "Yes" --> RemoveRings["remove_internal_polygon()\n(land_ocean_mask_wo_internal_ring.parquet)"]
        RingsCheck -- "No" --> CleanedVec["Cleaned coastline vector"]
        RemoveRings --> CleanedVec
    end

    subgraph S2["2. River Reconciliation & Merge — preprocess_coastline.py / extend_land_mask_to_rivers.py"]
        CleanedVec --> RiverCheck{"reconcile_rivers and\nriver_network_vector exists?"}
        RiverCheck -- "Yes" --> ExtendRivers["extend_land_mask_to_rivers()\nBuffer protruding flowlines & union with land\n(land_ocean_mask_wo_island_fixed.geojson)"]
        ExtendRivers --> MergeUpdated["merge_features()\n(land_ocean_mask_wo_island_merged.geojson)"]
        RiverCheck -- "No" --> MergeRaw["merge_features()\n(land_ocean_mask_wo_island_merged.geojson)"]
        MergeUpdated --> MinEdgeCheck{"min_edge_length_meter\nprovided?"}
        MergeRaw --> MinEdgeCheck
        MinEdgeCheck -- "Yes" --> EnforceMinEdge["enforce_min_edge_length_polygon()\nTopology-safe geodesic min edge (m)"]
        MinEdgeCheck -- "No" --> RegionCheck{"region_geometry exists?"}
        EnforceMinEdge --> RegionCheck
        RegionCheck -- "Yes" --> TagRegion["Copy region attributes\nadd_field_to_vector_file()"]
        RegionCheck -- "No" --> MergedVec["Final coastline_vector\n(land_ocean_mask_wo_island_merged.geojson)"]
        TagRegion --> MergedVec
    end

    subgraph S3["3. Optional Buffers & Cleanup — create_coastline_vector_buffer.py / create_coastline_raster_buffer.py"]
        MergedVec --> VecBufCheck{"buffer_vector == True?"}
        VecBufCheck -- "Yes" --> VecBufCall["create_coastline_vector_buffer()\n(land_ocean_mask_wo_island_buffered.geojson)"]
        VecBufCheck -- "No" --> RasterCheck{"rasterize == True?"}
        VecBufCall --> RasterCheck
        RasterCheck -- "No" --> CleanupCheck{"keep_intermediate == False?"}
        RasterCheck -- "Yes" --> GlobalRast["convert_vector_to_global_raster()\ndFill_value_in = 2 (land)\n(land_ocean_mask_wo_island.tif)"]
        GlobalRast --> RastBufCall["create_coastline_raster_buffer()\n(iRaster_buffer_pixel >= 1)"]
        RastBufCall --> RastBuf["create_raster_buffer_zone()\nfill = 1 (coastline buffer)\n(land_ocean_mask_wo_island_buffered.tif)"]
        RastBuf --> FixAntiBuf["fix_raster_antimeridian_issue()\nFix +/-180 deg wrap (1=buffer, 2=land)\n(land_ocean_mask_wo_island_buffered_fixed.tif)"]
        FixAntiBuf --> CleanupCheck
        CleanupCheck -- "Yes" --> Cleanup["Remove intermediate .parquet,\n_fixed.geojson, and unfixed .tif"]
        CleanupCheck -- "No" --> ReturnDict
        Cleanup --> ReturnDict
    end
```

## Standalone Companion Workflows

```mermaid
flowchart LR
    subgraph VBuf["Geodesic Vector Buffer — preprocess_coastline.py -> create_coastline_vector_buffer.py"]
        VIn["User vector or Natural Earth"] --> VPrep["preprocess_coastline_vector()"]
        VPrep --> GCSBuf["create_coastline_vector_buffer()\npyearthbuffer.gcsbuffer_file(distance_m, dissolve, min_area)"]
        GCSBuf --> VOut["Buffered coastline vector"]
    end

    subgraph Extract["Land Mesh Extraction — extract_land_meshcells_vectorized.py"]
        MeshIn["Mesh cells (single file or tiles)"] --> STR["Shapely STRtree spatial index\nagainst land polygons"]
        LandIn["Cleaned coastline_vector"] --> STR
        STR --> LandCells["Filtered land mesh cells"]
    end
```

## Module Overview

| Module | Primary Function(s) | Role |
| :--- | :--- | :--- |
| `preprocess_coastline.py` | `preprocess_coastline_and_land_ocean_mask`, `preprocess_coastline_vector`, `filter_antarctic_polygons` | Retrieves Natural Earth or user-provided coastline vectors, filters Antarctica/islands/rings, reconciles rivers, enforces minimum geodesic edge length, rasterizes to GeoTIFF, and orchestrates the full pipeline. |
| `create_coastline_vector_buffer.py` | `create_coastline_vector_buffer` | Geodesic vector buffering only (via `pyearthbuffer.gcsbuffer_file`). |
| `create_coastline_raster_buffer.py` | `create_coastline_raster_buffer` | Raster-space coastal buffering (`create_raster_buffer_zone`) and ±180° antimeridian wrap fixing (`fix_raster_antimeridian_issue`) only. |
| `extend_land_mask_to_rivers.py` | `extend_land_mask_to_rivers` | Buffers coastal river flowlines protruding outside the land mask and unions them into the land polygon. |
| `extract_land_meshcells.py`, `extract_land_meshcells_vectorized.py` | `extract_land_meshcells_vectorized` | Filters generated mesh cells against land polygons (single-file or parallel multi-tile). |

## Raster Mask Value Encoding (JIGSAW Spacing)

When `rasterize=True`, `preprocess_coastline_and_land_ocean_mask()` rasterizes land polygons and delegates to `create_coastline_raster_buffer()` to write a global GeoTIFF consumed by JIGSAW spacing (`run_jigsaw.py`):

| Pixel Value | Meaning | Used By |
| :---: | :--- | :--- |
| `missingValue` | Ocean | `iFlag_spac_ocean` |
| `1` | Coastline buffer zone (`raster_buffer_pixel` pixels wide) | `iFlag_spac_coastline` |
| `2` | Land interior | `iFlag_spac_land` |

## Output Workspace Layout

Artifacts are cached under `<output_workspace>/coastline/<coastline_buffer_m>_<island_area_m2>/`:

- `land_ocean_mask_naturalearth.parquet` — Natural Earth download (when no custom vector is provided)
- `land_ocean_mask_wo_antarctic.parquet` — Antarctic polygons removed before island/ring filtering (when `antarctic=False`)
- `land_ocean_mask_wo_island.parquet` — Small islands removed
- `land_ocean_mask_wo_internal_ring.parquet` — Interior lakes/holes removed (optional)
- `land_ocean_mask_preprocessed.parquet` — Geodesic minimum-edge-length conditioned vector (when `dMin_edge_length_meter` is set on `preprocess_coastline_vector`)
- `preprocess_cache_manifest.json` — Stage-level cache manifest (`vector`, `raster_raw`, `raster`)
- `land_ocean_mask_wo_island_fixed.geojson` — River-reconciled land vector (optional)
- `land_ocean_mask_wo_island_merged.geojson` — **Final dissolved `coastline_vector`**
- `land_ocean_mask_wo_island_buffered.geojson` — **Final geodesic-buffered `coastline_vector_buffered`** (when `buffer_vector=True`)
- `land_ocean_mask_wo_island.tif` — Raw global rasterized land mask (`land = 2`)
- `land_ocean_mask_wo_island_buffered.tif` — Pixel-buffered raster (`buffer = 1`, `land = 2`)
- `land_ocean_mask_wo_island_buffered_fixed.tif` — **Final antimeridian-fixed `coastline_raster`**
- `preprocess_cache_manifest.json` — Stage-level cache manifest (`vector`, `vector_buffer`, `raster_raw`, `raster`)
