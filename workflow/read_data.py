import calendar
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial

import aiohttp
import fsspec
import pyeodh
import requests
import xarray as xr

EODH_URL = "https://eodatahub.org.uk"
CATALOG_PATH = "public/catalogs/ceda-stac-catalogue"
COLLECTION = "eocis-sst-cdrv3"
COLLECTION_URL = f"{EODH_URL}/api/catalogue/stac/catalogs/{CATALOG_PATH}/collections/{COLLECTION}"


def find_daily_items(year, month):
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
    collection = requests.get(COLLECTION_URL, timeout=60).json()
    meta = {k: v for k, v in collection.items() if k.startswith("sci:")}
    if "sci:doi" in meta:  # the extension expects a bare DOI ("10.xxxx/...")
        meta["sci:doi"] = meta["sci:doi"].split("doi.org/")[-1]
    return meta


# xarray sometimes wraps a network error in a decoding error.
def is_network_error(err):
    while err is not None:
        if isinstance(err, (OSError, RuntimeError, aiohttp.ClientError)):
            return True
        err = err.__cause__ or err.__context__
    return False


def read_region(reference_url, variable, bbox):
    west, south, east, north = bbox
    fs = fsspec.filesystem(
        "reference", fo=reference_url, remote_protocol="https", skip_instance_cache=True
    )
    with xr.open_dataset(fs.get_mapper(""), engine="zarr", consolidated=False) as ds:
        day = ds[variable].isel(time=0)
        region = day.sel(lat=slice(south, north), lon=slice(west, east))
        return region.load().astype("float32")


def read_day(reference_url, variable, bbox, retries=6):
    for attempt in range(retries):
        try:
            return read_region(reference_url, variable, bbox)
        except Exception as err:
            if not is_network_error(err):
                raise
            wait = min(2 ** (attempt + 1), 30)
            print(f"  retry {attempt + 1}/{retries} in {wait}s: {type(err).__name__}: {err}"[:200], flush=True)
            time.sleep(wait)
    print(f"  skipped after {retries} attempts: {reference_url}", flush=True)
    return None


def monthly_mean(year, month, variable, bbox, workers=4, min_days=20):
    items = find_daily_items(year, month)
    refs = [item.assets["reference_file"].href for item in items]

    # Keep only one batch of daily grids in memory.
    read = partial(read_day, variable=variable, bbox=bbox)
    total = 0
    count = 0
    with ThreadPoolExecutor(workers) as pool:
        for start in range(0, len(refs), workers):
            batch = refs[start : start + workers]
            for day in pool.map(read, batch):
                if day is None:
                    continue
                total = total + day
                count += 1

    if count < min_days:
        raise RuntimeError(f"Only {count} of {len(refs)} days readable for {year}-{month:02d}")
    mean = total / count
    mean.attrs["days"] = count
    return mean
