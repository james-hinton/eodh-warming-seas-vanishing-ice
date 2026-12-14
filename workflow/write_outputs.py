# I had some help from AI 
# I'm a software engineer, not a climate scientist!

import calendar
import datetime as dt
import json
import warnings
from pathlib import Path

import numpy as np
import rasterio.shutil
from matplotlib import colormaps
from PIL import Image
from rasterio.io import MemoryFile

if __package__:
    from .read_data import COLLECTION_URL, source_metadata
else:
    from read_data import COLLECTION_URL, source_metadata

VERSION = "1.0.2"

VARIABLES = {
    "sea_ice_fraction": {
        "title": "Sea ice concentration",
        "unit": "%",
        "dtype": "uint8",
        "nodata": 255,
        "scale": 100,  # fraction 0-1 -> percent 0-100
        "offset": 0,
        "change_cmap": "RdBu",  # ice loss (negative) shows red
        "change_range": 60,
    },
    "analysed_sst": {
        "title": "Sea surface temperature",
        "unit": "°C",
        "dtype": "float32",
        "nodata": np.nan,
        "scale": 1,
        "offset": -273.15,  # kelvin -> Celsius
        "change_cmap": "RdBu_r",  # warming (positive) shows red
        "change_range": 2.5,
    },
}


def encode(stack, variable):
    cfg = VARIABLES[variable]
    values = stack.values * cfg["scale"] + cfg["offset"]
    if cfg["dtype"] == "uint8":
        values = np.where(np.isnan(values), cfg["nodata"], np.clip(np.round(values), 0, 100))
    return values.astype(cfg["dtype"])


def write_cog(path, array, stack, nodata, descriptions, tags=None, predictor=2):
    profile = {
        "driver": "GTiff",
        "count": array.shape[0],
        "height": array.shape[1],
        "width": array.shape[2],
        "dtype": array.dtype.name,
        "crs": stack.rio.crs,
        "transform": stack.rio.transform(),
        "nodata": nodata,
    }
    with MemoryFile() as mem, mem.open(**profile) as tmp:
        tmp.write(array)
        for i, text in enumerate(descriptions, start=1):
            tmp.set_band_description(i, text)
        tmp.update_tags(**(tags or {}))
        rasterio.shutil.copy(
            tmp, path, driver="COG", compress="DEFLATE", predictor=predictor, overview_resampling="average"
        )


def change_map(stack, variable, decade=10):
    cfg = VARIABLES[variable]
    values = stack.values * cfg["scale"]  # offsets cancel in a difference
    # For shorter runs compare equal, non-overlapping periods.
    n = max(1, min(decade, len(stack.year) // 2))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN pixels (land)
        return np.nanmean(values[-n:], axis=0) - np.nanmean(values[:n], axis=0)


def colourise(change, variable):
    cfg = VARIABLES[variable]
    rng = cfg["change_range"]
    norm = np.clip((change + rng) / (2 * rng), 0, 1)
    rgba = (colormaps[cfg["change_cmap"]](np.nan_to_num(norm, nan=0.5)) * 255).astype("uint8")
    rgba[..., 3] = np.where(np.isnan(change), 0, 255)
    return rgba


def write_outputs(stack, variable, month, bbox, outdir, name):
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    years = [int(y) for y in stack.year.values]
    item_id = f"{name}-{variable.replace('_', '-')}-m{month:02d}-{years[0]}-{years[-1]}"

    write_data(outdir, stack, variable, month, years)
    write_preview(outdir, stack, variable)
    item = stac_item(item_id, stack, variable, month, bbox, years)
    write_stac(outdir, item)
    return outdir / f"{item_id}.json"


def write_data(outdir, stack, variable, month, years):
    cfg = VARIABLES[variable]
    data = encode(stack, variable)
    write_cog(
        outdir / "data.tif",
        data,
        stack,
        nodata=cfg["nodata"],
        descriptions=[str(y) for y in years],
        tags={"units": cfg["unit"], "variable": variable, "month": str(month)},
        predictor=3 if data.dtype.kind == "f" else 2,
    )


def write_preview(outdir, stack, variable):
    change = change_map(stack, variable)
    rgba = colourise(change, variable)
    write_cog(
        outdir / "visual.tif",
        np.moveaxis(rgba, -1, 0),
        stack,
        nodata=None,
        descriptions=["red", "green", "blue", "alpha"],
    )
    thumb = Image.fromarray(rgba)
    thumb.thumbnail((512, 512))
    thumb.save(outdir / "thumbnail.png")


def raster_bands(cfg, month_name, years, days):
    return [
        {
            "name": str(year),
            "description": f"{month_name} {year} mean of {count} daily fields",
            "data_type": cfg["dtype"],
            "nodata": "nan" if np.isnan(cfg["nodata"]) else cfg["nodata"],
            "unit": cfg["unit"],
        }
        for year, count in zip(years, days)
    ]


def stac_item(item_id, stack, variable, month, bbox, years):
    cfg = VARIABLES[variable]
    west, south, east, north = bbox
    month_name = calendar.month_name[month]
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    last_day = calendar.monthrange(years[-1], month)[1]

    return {
        "type": "Feature",
        "stac_version": "1.0.0",
        "stac_extensions": [
            "https://stac-extensions.github.io/projection/v1.1.0/schema.json",
            "https://stac-extensions.github.io/raster/v1.1.0/schema.json",
            "https://stac-extensions.github.io/scientific/v1.0.0/schema.json",
        ],
        "id": item_id,
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[west, south], [east, south], [east, north], [west, north], [west, south]]],
        },
        "bbox": [west, south, east, north],
        "properties": {
            "title": f"{cfg['title']}, {month_name} mean, {years[0]}-{years[-1]}",
            "description": (
                f"{month_name} mean {cfg['title'].lower()} for each year {years[0]}-{years[-1]} "
                f"(one band per year), from the ESA CCI / EOCIS SST CDR v3 on the EO DataHub."
            ),
            "datetime": None,
            "start_datetime": f"{years[0]}-{month:02d}-01T00:00:00Z",
            "end_datetime": f"{years[-1]}-{month:02d}-{last_day}T23:59:59Z",
            "created": now,
            "license": "CC-BY-4.0",
            "proj:epsg": stack.rio.crs.to_epsg(),
            "proj:shape": list(stack.shape[1:]),
            "proj:transform": list(stack.rio.transform())[:6],
            **source_metadata(),
            "climate_stack:variable": variable,
            "climate_stack:month": month,
            "climate_stack:years": years,
            "climate_stack:version": VERSION,
        },
        "assets": {
            "data": {
                "href": "./data.tif",
                "type": "image/tiff; application=geotiff; profile=cloud-optimized",
                "title": f"{cfg['title']} ({cfg['unit']}), one band per year",
                "roles": ["data"],
                "raster:bands": raster_bands(cfg, month_name, years, stack.attrs["days"]),
            },
            "visual": {
                "href": "./visual.tif",
                "type": "image/tiff; application=geotiff; profile=cloud-optimized",
                "title": "Change: last decade minus first decade",
                "roles": ["visual"],
            },
            "thumbnail": {
                "href": "./thumbnail.png",
                "type": "image/png",
                "title": "Change preview",
                "roles": ["thumbnail"],
            },
        },
        "links": [
            {"rel": "root", "href": "./catalog.json", "type": "application/json"},
            {"rel": "parent", "href": "./catalog.json", "type": "application/json"},
            {"rel": "self", "href": f"./{item_id}.json", "type": "application/geo+json"},
            {"rel": "derived_from", "href": COLLECTION_URL, "type": "application/json", "title": "EODH source collection"},
            {"rel": "license", "href": "https://creativecommons.org/licenses/by/4.0/", "title": "CC-BY-4.0"},
        ],
    }


def write_stac(outdir, item):
    catalog = {
        "type": "Catalog",
        "stac_version": "1.0.0",
        "id": "eocis-climate-stack",
        "title": "eocis-climate-stack outputs",
        "description": "Outputs of the eocis-climate-stack workflow.",
        "links": [
            {"rel": "root", "href": "./catalog.json", "type": "application/json"},
            {"rel": "self", "href": "./catalog.json", "type": "application/json"},
            {"rel": "item", "href": f"./{item['id']}.json", "type": "application/geo+json"},
        ],
    }
    (outdir / "catalog.json").write_text(json.dumps(catalog, indent=2))
    (outdir / f"{item['id']}.json").write_text(json.dumps(item, indent=2))
