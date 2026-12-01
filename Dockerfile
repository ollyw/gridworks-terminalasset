# syntax=docker/dockerfile:1
#
# Two things come out of this file:
#
#   the FMUs alone     docker build --target fmu-file --output build .
#                      (what scripts/build_fmu.sh runs)
#   the plant image    docker build --target plant -t gwta:<YYYYMMDD>__<short sha>__dirty .
#
# CI publishes the plant image as
# ghcr.io/thegridelectric/gwta:<YYYYMMDD>__<short sha> (image.yml); the
# local build above takes the same tag with a __dirty suffix (README "The
# image").
#
# The image holds the gwta package and the three FMUs,
# /opt/gwta/KatahdinPlant.fmu, /opt/gwta/BeechPlant.fmu and
# /opt/gwta/ElmPlant.fmu, and runs ta-plant. An FMU's binary is for Linux on the processor the build ran on,
# which is the processor the image is for. Either build fails if a
# component plant does not translate. Every setting is a GWTA_ environment
# variable; no .env is baked in.

FROM openmodelica/openmodelica:v1.27.1-minimal AS fmu
WORKDIR /work
COPY modelica/ ./
RUN omc build_fmu.mos && test -f KatahdinPlant.fmu && test -f BeechPlant.fmu \
    && test -f ElmPlant.fmu
RUN omc check_components.mos > check_components.log; cat check_components.log; \
    test "$(grep -c 'completed successfully' check_components.log)" = 3

FROM scratch AS fmu-file
COPY --from=fmu /work/KatahdinPlant.fmu /work/BeechPlant.fmu /work/ElmPlant.fmu /

FROM python:3.12-slim-bookworm AS plant
COPY --from=ghcr.io/astral-sh/uv:0.12.23 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src/ src/
RUN uv sync --locked --no-dev --no-editable
COPY --from=fmu /work/KatahdinPlant.fmu /work/BeechPlant.fmu /work/ElmPlant.fmu /opt/gwta/

RUN useradd --create-home gwta
USER gwta
WORKDIR /home/gwta
ENV PATH="/app/.venv/bin:$PATH"
ENTRYPOINT ["ta-plant"]
