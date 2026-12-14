cwlVersion: v1.2
$namespaces:
  s: https://schema.org/
s:softwareVersion: 1.0.2
s:name: eocis-climate-stack
s:author:
  - class: s:Person
    s:name: James Hinton
    s:affiliation: Telespazio UK
s:codeRepository: https://github.com/james-hinton/eodh-warming-seas-vanishing-ice
s:license: https://opensource.org/licenses/MIT
schemas:
  - http://schema.org/version/9.0/schemaorg-current-http.rdf

$graph:
  - class: Workflow
    id: eocis-climate-stack
    label: EOCIS climate stack
    doc: >
      Monthly mean of a daily EOCIS SST CDR v3 variable (sea_ice_fraction or analysed_sst)
      for every year in a range, over an area of interest. Writes a multi-band COG
      (one band per year), a change preview and a STAC item.
    requirements:
      - class: ResourceRequirement
        coresMax: 2
        ramMax: 3072
    inputs:
      variable:
        label: Variable (sea_ice_fraction or analysed_sst)
        type: string
      bbox:
        label: Area of interest as west,south,east,north (EPSG:4326)
        type: string
      month:
        label: Month (1-12)
        type: int
      start_year:
        label: First year
        type: int
      end_year:
        label: Last year
        type: int
      crs:
        label: Output CRS, e.g. EPSG:4326 or EPSG:6931
        type: string?
        default: EPSG:4326
      resolution:
        label: Output pixel size in CRS units (only used when reprojecting)
        type: string?
      name:
        label: Short name for the area, used in the output id
        type: string?
        default: aoi
    outputs:
      - id: results
        type: Directory
        outputSource:
          - climate-stack/results
    steps:
      climate-stack:
        run: "#climate-stack"
        in:
          variable: variable
          bbox: bbox
          month: month
          start_year: start_year
          end_year: end_year
          crs: crs
          resolution: resolution
          name: name
        out: [results]

  - class: CommandLineTool
    id: climate-stack
    requirements:
      - class: ResourceRequirement
        coresMax: 2
        ramMax: 3072
      - class: NetworkAccess
        networkAccess: true
    hints:
      DockerRequirement:
        dockerPull: ghcr.io/james-hinton/eodh-warming-seas-vanishing-ice:1.0.2
    baseCommand: ["python", "/app/workflow/climate_stack.py"]
    inputs:
      variable:
        type: string
        inputBinding: {prefix: --variable}
      bbox:
        type: string
        inputBinding: {prefix: "--bbox=", separate: false}
      month:
        type: int
        inputBinding: {prefix: --month}
      start_year:
        type: int
        inputBinding: {prefix: --start-year}
      end_year:
        type: int
        inputBinding: {prefix: --end-year}
      crs:
        type: string?
        inputBinding: {prefix: --crs}
      resolution:
        type: string?
        inputBinding: {prefix: --resolution}
      name:
        type: string?
        inputBinding: {prefix: --name}
    outputs:
      results:
        type: Directory
        outputBinding:
          glob: "."
