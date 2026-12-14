FROM python:3.12-slim

LABEL org.opencontainers.image.source="https://github.com/james-hinton/eodh-warming-seas-vanishing-ice"
LABEL org.opencontainers.image.description="eocis-climate-stack: one band per year from EOCIS climate data on the EO DataHub"
LABEL org.opencontainers.image.licenses="MIT"

ENV PYTHONUNBUFFERED=1 \
    MPLCONFIGDIR=/tmp/matplotlib

RUN apt-get update \
    && apt-get install -y --no-install-recommends libexpat1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY climate_stack.py read_data.py write_outputs.py /app/workflow/

CMD ["python", "/app/workflow/climate_stack.py", "--help"]
