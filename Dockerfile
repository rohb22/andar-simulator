# ANDAR backend image: FastAPI + SUMO in one container (AGENTS.md §3, §11; Task 5.1).
#
# Base choice is recorded in docs/assumptions.md (row N6). Probed on 2026-12-07:
#   python:3.13-slim  = Debian 13.8 (trixie) -> apt sumo 1.18.0  (below MIN_SUMO_VERSION 1.19)
#   python:3.12-slim  = Debian 13.8 (trixie) -> apt sumo 1.18.0  (same)
#   ubuntu:24.04      = noble                -> apt sumo 1.18.0  (same)
#   ubuntu:26.04      = resolute LTS         -> apt sumo 1.25.0  <- chosen
# SUMO's own repositories were checked as the documented fallback: the openSUSE
# Build Service (science:dlr / Debian_13) publishes amd64 only, which would make
# the image unusable on the ARM Oracle Always Free VM (AGENTS §11), so plain apt
# on Ubuntu 26.04 is both simpler and ARM-safe.
FROM ubuntu:26.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# SUMO from apt: no paid binaries, no third-party repository.
# Ubuntu splits SUMO in two: `sumo` (binaries in /usr/bin) and `sumo-tools`
# (the /usr/share/sumo data + tools tree). netconvert aborts on OSM import
# without `$SUMO_HOME/data/typemap/osmNetconvert.typ.xml`, but installing
# `sumo-tools` via apt drags a whole JRE (`jarwrapper`), so only its read-only
# data tree is extracted here. Verified: netconvert 1.25.0 builds the fixture
# network with SUMO_HOME=/usr/share/sumo and this data tree alone.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        sumo \
        python3 \
        python3-venv \
        ca-certificates \
    && apt-get download sumo-tools \
    && dpkg-deb -x sumo-tools_*.deb /tmp/sumo-tools \
    && mkdir -p /usr/share/sumo \
    && cp -a /tmp/sumo-tools/usr/share/sumo/data /usr/share/sumo/ \
    && rm -rf /tmp/sumo-tools sumo-tools_*.deb \
    && rm -rf /var/lib/apt/lists/*

# Matches the conventional SUMO layout: $SUMO_HOME/bin, $SUMO_HOME/data.
# backend/app/sim/binaries.py resolves /usr/bin/sumo from PATH first anyway.
ENV SUMO_HOME=/usr/share/sumo

# Dedicated venv so pip packages never mix with apt's dist-packages.
RUN python3 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# backend/ includes app/ (the API), tests/fixtures/ (the CLI fixture inputs) and
# scripts/ the Phase-1 CLI entry points; both are needed for the container checks.
COPY backend/ ./backend/
COPY scripts/ ./scripts/

# No secrets in the image: config comes from env vars only (docs/api.md).
# Project data (networks, runs, SQLite) lives on a mounted volume at /data.
ENV ANDAR_DATA_DIR=/data
RUN mkdir -p /data
VOLUME /data
EXPOSE 8000

CMD ["python", "-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8000"]
