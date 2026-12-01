#!/usr/bin/env bash
#
# Generate build/KatahdinPlant.fmu from modelica/Katahdin.mo,
# build/BeechPlant.fmu from modelica/Beech.mo and build/ElmPlant.fmu from
# modelica/Elm.mo with the OpenModelica compiler, run in the Dockerfile's
# fmu stage so the host needs docker and nothing else. An FMU's binary is for Linux on the host's processor: it
# loads on a Linux host and in a Linux container of the same architecture.
# The same stage checks that the component plants
# (modelica/KatahdinComponents.mo, modelica/Beech.mo, modelica/Elm.mo)
# translate.
#
# Usage: scripts/build_fmu.sh
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

docker build --target fmu-file --output "$REPO/build" "$REPO"
echo "built KatahdinPlant.fmu, BeechPlant.fmu and ElmPlant.fmu in $REPO/build"
