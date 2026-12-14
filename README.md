# Warming Seas, Vanishing Ice

EODH Community Notebook Competition 2026 · James Hinton (Telespazio UK)

How much Arctic sea ice have we lost in September? How much warmer are the seas around the UK in August? The notebook uses daily data from 1980 to 2023.

## Run the notebook

Open the whole repository in the EODH Notebook Service. Open [the notebook](warming_seas_vanishing_ice.ipynb) and choose **Run All**. The first code cell installs the dependencies. For local use, select a Python 3.12 kernel and run from the repository root.

Leave `RUN_WORKFLOW = False` for the public data. You don't need a token or credits. The notebook reads one month of daily data, then uses TiTiler for the ice chart, animation and maps. It reads the UK file (about 15 MB) to calculate area-weighted August temperatures.

The notebook saves the animation in `outputs/arctic.gif` and the QGIS tile URL in `outputs/uk-trend.txt`.

## Optional workspace run

To recreate both files, put `EODH_WORKSPACE` and `EODH_API_TOKEN` in a local `.env` beside the notebook. Set `RUN_WORKFLOW = True` in section 4 and run from the top. This replaces any existing `eocis-climate-stack` process in your workspace and starts two jobs that use credits. The optional publishing section explains how to publish the results.

## Workflow

- [read_data.py](workflow/read_data.py) finds daily files and calculates monthly means.
- [climate_stack.py](workflow/climate_stack.py) puts each year's mean on the same grid and provides the command-line interface.
- [write_outputs.py](workflow/write_outputs.py) writes the GeoTIFFs, thumbnail and STAC metadata.
- [The CWL workflow](workflow/eocis-climate-stack.cwl) runs the [Docker image](workflow/Dockerfile).

## Data and licence

EOCIS / ESA SST CCI Sea Surface Temperature CDR v3, CC-BY-4.0 ([Embury et al. 2024](https://doi.org/10.1038/s41597-024-03147-w)).

The code uses the [MIT licence](LICENSE).
