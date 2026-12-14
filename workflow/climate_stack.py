"""eocis-climate-stack: one band per year from daily EOCIS climate data.

Copyright (c) 2026 James Hinton. MIT License.
"""

import argparse

import numpy as np
import rioxarray  # registers the .rio accessor
import xarray as xr
from rasterio.enums import Resampling

if __package__:  # imported by the notebook
    from .read_data import find_daily_items, monthly_mean
    from .write_outputs import VARIABLES, VERSION, write_outputs
else:
    from read_data import find_daily_items, monthly_mean
    from write_outputs import VARIABLES, VERSION, write_outputs


def to_grid(da, crs, resolution):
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
    return da.rio.reproject(crs, resolution=resolution, resampling=Resampling.nearest, nodata=np.nan)


def build_stack(variable, bbox, month, start_year, end_year, crs="EPSG:4326", resolution=None, workers=4, log=print):
    grids = []
    days = []
    for year in range(start_year, end_year + 1):
        mean = monthly_mean(year, month, variable, bbox, workers)
        grid = to_grid(mean, crs, resolution)
        grids.append(grid.expand_dims(year=[year]))
        days.append(mean.attrs["days"])
        log(f"{year}-{month:02d}: {mean.attrs['days']} days averaged")
    stack = xr.concat(grids, dim="year")
    stack.attrs["days"] = days
    return stack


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
