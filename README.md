# Warming Seas, Vanishing Ice

EODH Community Notebook Competition 2026 · James Hinton (Telespazio UK)

Arctic sea ice and UK sea temperatures since 1980, using the EO DataHub end to end: catalogue search, an OGC API Process, STAC, TiTiler and STAC Browser.

## Run

Open [`warming_seas_vanishing_ice.ipynb`](warming_seas_vanishing_ice.ipynb) on the EODH Notebook Service and run all cells. No credentials are needed.

To run the processing in your own workspace, add a `.env` file with `EODH_WORKSPACE` and `EODH_API_TOKEN`.

## Files

- `workflow/climate_stack.py`: processing code
- `workflow/eocis-climate-stack.cwl`: the OGC API Process (CWL)
- `workflow/Dockerfile`: its container, `ghcr.io/james-hinton/eodh-warming-seas-vanishing-ice`

## Data and licence

Data: EOCIS / ESA SST CCI Sea Surface Temperature CDR v3, CC-BY-4.0 ([Embury et al. 2024](https://doi.org/10.1038/s41597-024-03147-w)).
Code: MIT.
