#!/usr/bin/env bash
###############################################################################
#
# Copyright (c) 2026 HERE Europe B.V.
#
# SPDX-License-Identifier: MIT
# License-Filename: LICENSE
#
###############################################################################

set -e

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)
ROOT_DIR=$(cd "$SCRIPT_DIR/.." && pwd -P)

WORKSPACE="$ROOT_DIR/workspace"
XEUS_ROOT_PREFIX="$WORKSPACE/_xeus-prefix-root"
XEUS_KERNELS_DIR="$XEUS_ROOT_PREFIX/envs/xeus-kernels"
PUBLIC_DIR="$WORKSPACE/public"
CONTENT_DIR="$WORKSPACE/content"
NOTEBOOKS_DIR="$ROOT_DIR/notebooks"

RED='\033[31m'
YELLOW='\033[33m'
NC='\033[0m'

printf '%b\n' "${YELLOW}Clean workspace for JupyterLite xeus${NC}"
rm -rf "$WORKSPACE"
mkdir -p "$CONTENT_DIR"

printf '%b\n' "${YELLOW}Copy notebooks${NC}"
mkdir -p "$CONTENT_DIR/route/high_level"
cp "$NOTEBOOKS_DIR"/ch*.ipynb "$CONTENT_DIR"/
cp "$NOTEBOOKS_DIR"/demo.ipynb "$CONTENT_DIR"/demo.ipynb
cp "$NOTEBOOKS_DIR"/basic-demo.ipynb "$CONTENT_DIR"/basic-demo.ipynb
cp "$NOTEBOOKS_DIR"/route/*.ipynb "$CONTENT_DIR"/route/
cp "$NOTEBOOKS_DIR"/route/high_level/*.ipynb "$CONTENT_DIR"/route/high_level/

printf '%b\n' "${YELLOW}Create Python environment${NC}"
# uv venv (not python -m venv): a bare `python` can resolve to a standalone
# build whose ensurepip fails; uv provisions a clean interpreter with pip.
uv venv "$WORKSPACE/venv"
# shellcheck source=/dev/null
source "$WORKSPACE/venv/bin/activate"

printf '%b\n' "${YELLOW}Install build dependencies${NC}"
export UV_PROJECT_ENVIRONMENT="$WORKSPACE/venv"
uv sync --only-group xeus_build --no-install-project

printf '%b\n' "${YELLOW}Strip notebooks${NC}"
# jl-forge notebooks --strip replaces jupyterlite_build.strip_notebooks
# (clears code-cell outputs/execution counts recursively, in place).
jl-forge notebooks "$CONTENT_DIR" --strip

printf '%b\n' "${YELLOW}Add credentials${NC}"
# Jupyter UI on xeus does not render/edit credentials.properties correctly.
# credentials.properties.txt is OK
cp "$NOTEBOOKS_DIR"/credentials.properties.txt "$CONTENT_DIR"/

printf '%b\n' "${YELLOW}Build Xeus prefix${NC}"
# jl-forge xeus-env solves the kernel environment (xeus-python runtime + the pyproject
# dependencies) for emscripten-wasm32 from jl-forge's default conda channels.
jl-forge xeus-env \
	--root-prefix "$XEUS_ROOT_PREFIX" \
	--pyproject "$ROOT_DIR/pyproject.toml"

# jl-forge xeus-mount derives the in-kernel site-packages path from the Python
# actually installed in the prefix, so the mount path is never hard-coded.
MOUNT=$(jl-forge xeus-mount "$ROOT_DIR/src/here_search_demo" --prefix "$XEUS_KERNELS_DIR")
# empack config that leaves out files a browser kernel never uses (tests, headers, ...).
EMPACK_CONFIG=$(jl-forge xeus-pack-config --out "$WORKSPACE/empack.yml")

printf '%b\n' "${YELLOW}Build JupyterLite site${NC}"
# Built from its own directory: jupyter lite build keeps its doit database in the working directory.
pushd "$WORKSPACE" >/dev/null
jupyter lite build --apps notebooks --apps voici --apps tree --apps edit --apps lab \
	--contents "$CONTENT_DIR"/ \
	--output-dir "$PUBLIC_DIR" \
	--XeusAddon.prefix="$XEUS_KERNELS_DIR" \
	--XeusAddon.empack_config="$EMPACK_CONFIG" \
	--XeusAddon.mount_jupyterlite_content=True \
	--XeusAddon.mounts="$MOUNT"
popd >/dev/null

printf '%b\n' "${YELLOW}Check widget extensions${NC}"
# Fails the build if a federated extension the widgets need was not copied into the site
# (the site would build fine but its widgets would fail in the browser).
jl-forge extensions "$PUBLIC_DIR" \
	--require anywidget \
	--require jupyter-leaflet \
	--require @jupyter-widgets/jupyterlab-manager

printf '%b\n' "${YELLOW}Reduce site size${NC}"
find "$PUBLIC_DIR"/build -type f \( -name '*.js.map' -o -name '*.css.map' \) -delete
# Serve from the site the files it would otherwise fetch from other hosts at run time
# (the conda-to-PyPI mapping the xeus kernel loads at start, Voici's Font Awesome).
jl-forge self-host "$PUBLIC_DIR"
# Hardlink identical files, stored once on disk. Run it last: a later in-place
# edit would change every linked copy.
jl-forge dedup "$PUBLIC_DIR"
# GitHub Pages limit: 1 GB, every hardlinked copy counted in full.
jl-forge size "$PUBLIC_DIR" --max 1G
echo "Top 10 largest packages:"
ls -lS "$PUBLIC_DIR"/xeus/xeus-kernels/kernel_packages/* | head -10

jl-forge urls "$PUBLIC_DIR"
deactivate
