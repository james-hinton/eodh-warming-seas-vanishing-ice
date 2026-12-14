"""eocis-climate-stack: one band per year from daily EOCIS climate data.

Searches the EODH catalogue for the ESA CCI / EOCIS SST CDR v3 (daily, 0.05 deg),
reads only the area of interest from each day (via the kerchunk reference files),
averages one month per year and writes:

  data.tif       multi-band COG, band N = monthly mean for year N
  visual.tif     RGBA COG of the change (last decade minus first decade)
  thumbnail.png  small preview of the change
  catalog.json + <item_id>.json   STAC output, harvested by the EODH Workflow Runner

The same functions are used by the notebook (quick prototype) and inside the
OGC API Processes workflow (full run).

Copyright (c) 2026 James Hinton. MIT License.
"""

import argparse
import calendar
import datetime as dt
import json
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import aiohttp
import fsspec
import numpy as np
import pyeodh
import rasterio
import rasterio.shutil
import rioxarray  # noqa: F401  (registers the .rio accessor)
import requests
import xarray as xr
from matplotlib import colormaps
from PIL import Image
from rasterio.enums import Resampling
from rasterio.io import MemoryFile

VERSION = "1.0.1"
EODH_URL = "https://eodatahub.org.uk"
CATALOG_PATH = "public/catalogs/ceda-stac-catalogue"
COLLECTION = "eocis-sst-cdrv3"
COLLECTION_URL = f"{EODH_URL}/api/catalogue/stac/catalogs/{CATALOG_PATH}/collections/{COLLECTION}"

# How each variable is stored in the output COG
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


# ---------------------------------------------------------------------------
# 1. Discover daily files in the EODH catalogue
# ---------------------------------------------------------------------------
def find_daily_items(year, month):
    """Return the EODH STAC items for every day of one month."""
    catalog = pyeodh.Client(base_url=EODH_URL).get_catalog_service()
    last_day = calendar.monthrange(year, month)[1]
    items = catalog.search(
        collections=[COLLECTION],
        catalog_paths=[CATALOG_PATH],
        datetime=f"{year}-{month:02d}-01T00:00:00Z/{year}-{month:02d}-{last_day}T23:59:59Z",
        limit=50,
    )
    return sorted(items, key=lambda item: item.datetime)


def source_metadata():
    """Citation and DOI exactly as published on the EODH source collection."""
    collection = requests.get(COLLECTION_URL, timeout=60).json()
    meta = {k: v for k, v in collection.items() if k.startswith("sci:")}
    if "sci:doi" in meta:  # the extension expects a bare DOI ("10.xxxx/...")
        meta["sci:doi"] = meta["sci:doi"].split("doi.org/")[-1]
    return meta


# ---------------------------------------------------------------------------
# 2. Read and average
# ---------------------------------------------------------------------------
NETWORK_ERRORS = (OSError, RuntimeError, TimeoutError, aiohttp.ClientError)


def is_network_error(err):
    """True if a network / server error is anywhere in the exception chain.

    xarray re-raises decoding errors, which can hide the original network error.
    """
    while err is not None:
        if isinstance(err, NETWORK_ERRORS):
            return True
        err = err.__cause__ or err.__context__
    return False


def read_day(reference_url, variable, bbox, retries=6):
    """Read one day for the area of interest, using the item's kerchunk reference.

    The remote data server occasionally returns a 5xx, so retry with a back-off.
    Returns None if the day still cannot be read.
    """
    west, south, east, north = bbox
    for attempt in range(retries):
        try:
            fs = fsspec.filesystem("reference", fo=reference_url, remote_protocol="https", skip_instance_cache=True)
            ds = xr.open_dataset(fs.get_mapper(""), engine="zarr", consolidated=False)
            day = ds[variable].isel(time=0).sel(lat=slice(south, north), lon=slice(west, east))
            return day.load().astype("float32")
        except Exception as err:
            if not is_network_error(err):
                raise
            wait = min(2 ** (attempt + 1), 30)
            print(f"  retry {attempt + 1}/{retries} in {wait}s: {type(err).__name__}: {err}"[:200], flush=True)
            time.sleep(wait)
    print(f"  skipped after {retries} attempts: {reference_url}", flush=True)
    return None


def monthly_mean(year, month, variable, bbox, workers=4, min_days=20):
    """Average every day of one month (running sum keeps memory low)."""
    items = find_daily_items(year, month)
    refs = [item.assets["reference_file"].href for item in items]

    total, count = None, 0
    with ThreadPoolExecutor(workers) as pool:
        for start in range(0, len(refs), workers):
            for day in pool.map(lambda r: read_day(r, variable, bbox), refs[start : start + workers]):
                if day is None:
                    continue  # skipped after retries; recorded via the day count
                total = day if total is None else total + day
                count += 1

    if count < min_days:
        raise RuntimeError(f"Only {count} of {len(refs)} days readable for {year}-{month:02d}")
    mean = total / count
    mean.attrs["days"] = count
    return mean


def to_grid(da, crs, resolution):
    """Attach lat/lon georeferencing and reproject if needed (north-up output)."""
    reproject = crs.upper() not in ("EPSG:4326", "OGC:CRS84")
    if reproject and float(da.lon.max() - da.lon.min()) > 359:
        # Global in longitude: wrap one column each side so the dateline has no seam
        left = da.isel(lon=[-1]).assign_coords(lon=da.lon[-1:] - 360)
        right = da.isel(lon=[0]).assign_coords(lon=da.lon[:1] + 360)
        da = xr.concat([left, da, right], dim="lon")
    da = da.sortby("lat", ascending=False)
    da = da.rio.set_spatial_dims(x_dim="lon", y_dim="lat").rio.write_crs("EPSG:4326")
    if not reproject:
        return da
    # Nearest keeps the original values; the output pixel (~6 km) matches the source (0.05 deg)
    return da.rio.reproject(crs, resolution=resolution, resampling=Resampling.nearest, nodata=np.nan)


def build_stack(variable, bbox, month, start_year, end_year, crs="EPSG:4326", resolution=None, workers=4, log=print):
    """Monthly mean for every year, on the output grid. Returns an xarray (year, y, x)."""
    years, days = [], []
    for year in range(start_year, end_year + 1):
        mean = monthly_mean(year, month, variable, bbox, workers)
        years.append(to_grid(mean, crs, resolution).expand_dims(year=[year]))
        days.append(mean.attrs["days"])
        log(f"{year}-{month:02d}: {mean.attrs['days']} days averaged")
    stack = xr.concat(years, dim="year")
    stack.attrs["days"] = days
    return stack


# ---------------------------------------------------------------------------
# 3. Write outputs
# ---------------------------------------------------------------------------
def encode(stack, variable):
    """Apply units and the storage data type for the variable."""
    cfg = VARIABLES[variable]
    values = stack.values * cfg["scale"] + cfg["offset"]
    if cfg["dtype"] == "uint8":
        values = np.where(np.isnan(values), cfg["nodata"], np.clip(np.round(values), 0, 100))
    return values.astype(cfg["dtype"])


def write_cog(path, array, stack, nodata, descriptions, tags=None, predictor=2):
    """Write a (bands, y, x) array as a Cloud Optimised GeoTIFF."""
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
    """Last-decade mean minus first-decade mean, in output units."""
    cfg = VARIABLES[variable]
    values = stack.values * cfg["scale"]  # offsets cancel in a difference
    n = min(decade, len(stack.year) // 2) or 1
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN pixels (land)
        return np.nanmean(values[-n:], axis=0) - np.nanmean(values[:n], axis=0)


def colourise(change, variable):
    """RGBA uint8 image of the change, transparent where there is no data."""
    cfg = VARIABLES[variable]
    rng = cfg["change_range"]
    norm = np.clip((change + rng) / (2 * rng), 0, 1)
    rgba = (colormaps[cfg["change_cmap"]](np.nan_to_num(norm, nan=0.5)) * 255).astype("uint8")
    rgba[..., 3] = np.where(np.isnan(change), 0, 255)
    return rgba


def write_outputs(stack, variable, month, bbox, outdir, name):
    """Write data.tif, visual.tif, thumbnail.png and the STAC catalog/item."""
    cfg = VARIABLES[variable]
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    years = [int(y) for y in stack.year.values]
    item_id = f"{name}-{variable.replace('_', '-')}-m{month:02d}-{years[0]}-{years[-1]}"

    # Analysis product: one band per year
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

    # Visual product: change map for catalogue browsers and thumbnails
    change = change_map(stack, variable)
    rgba = colourise(change, variable)
    write_cog(
        outdir / "visual.tif",
        np.moveaxis(rgba, -1, 0),
        stack,
        nodata=None,
        descriptions=["red", "green", "blue", "alpha"],
    )
    thumb = Image.fromarray(rgba, "RGBA")
    thumb.thumbnail((512, 512))
    thumb.save(outdir / "thumbnail.png")

    item = stac_item(item_id, stack, variable, month, bbox, years, data)
    write_stac(outdir, item)
    return outdir / f"{item_id}.json"


# ---------------------------------------------------------------------------
# 4. STAC metadata (same flat layout as the EODH example workflows)
# ---------------------------------------------------------------------------
def stac_item(item_id, stack, variable, month, bbox, years, data):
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
            "proj:shape": list(data.shape[1:]),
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
                "raster:bands": [
                    {
                        "name": str(y),
                        "description": f"{month_name} {y} mean of {d} daily fields",
                        "data_type": cfg["dtype"],
                        "nodata": "nan" if np.isnan(cfg["nodata"]) else cfg["nodata"],
                        "unit": cfg["unit"],
                    }
                    for y, d in zip(years, stack.attrs["days"])
                ],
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
    (Path(outdir) / "catalog.json").write_text(json.dumps(catalog, indent=2))
    (Path(outdir) / f"{item['id']}.json").write_text(json.dumps(item, indent=2))


# ---------------------------------------------------------------------------
# Command line (used by the CWL workflow)
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--variable", required=True, choices=sorted(VARIABLES))
    parser.add_argument("--bbox", required=True, help="west,south,east,north in degrees")
    parser.add_argument("--month", type=int, required=True)
    parser.add_argument("--start-year", type=int, required=True)
    parser.add_argument("--end-year", type=int, required=True)
    parser.add_argument("--crs", default="EPSG:4326")
    parser.add_argument("--resolution", type=float, default=None, help="output pixel size in CRS units")
    parser.add_argument("--name", default="aoi", help="short name for the area, used in the item id")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--outdir", default=".")
    args = parser.parse_args()

    bbox = [float(v) for v in args.bbox.split(",")]
    stack = build_stack(
        args.variable, bbox, args.month, args.start_year, args.end_year,
        crs=args.crs, resolution=args.resolution, workers=args.workers,
    )
    item_path = write_outputs(stack, args.variable, args.month, bbox, args.outdir, args.name)
    print(f"Wrote {item_path}")


if __name__ == "__main__":
    main()
