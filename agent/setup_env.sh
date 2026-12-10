#!/usr/bin/env bash
# Create the conda environment all four configurations run in -- it serves both roles,
# running the agent and serving the model with vLLM.
#
#   bash setup_env.sh
#
# Python must be 3.13 or newer. Package versions are left to vLLM rather than pinned
# here, because vLLM hard-pins `torch==`.
set -euo pipefail

ENV_NAME="gemma4"
PY_VERSION="3.13"
KERNEL_DISPLAY="Python (gemma4)"

CONDA_BASE="$(conda info --base)"
# shellcheck disable=SC1091
source "${CONDA_BASE}/etc/profile.d/conda.sh"

echo "==> conda base: ${CONDA_BASE}"

# ---- create the environment -------------------------------------------------
if conda env list | awk '{print $1}' | grep -qx "${ENV_NAME}"; then
    echo "==> conda environment '${ENV_NAME}' already exists, reusing it."
else
    echo "==> creating conda environment '${ENV_NAME}' (python=${PY_VERSION})"
    conda create -y -n "${ENV_NAME}" "python=${PY_VERSION}" pip
fi

conda activate "${ENV_NAME}"
echo "==> active environment: ${CONDA_DEFAULT_ENV}  ($(python --version))"

# ---- install packages -------------------------------------------------------
python -m pip install --upgrade pip

# Use the default PyPI index, so that torch matches the CUDA runtime the vllm wheel
# was built against.
echo "==> installing vLLM (brings torch, transformers and the CUDA runtime)"
python -m pip install "vllm==0.28.0"

# accelerate: device_map="auto" for the local backend.
# pillow / sentencepiece: the multimodal processor.
echo "==> installing supporting libraries"
python -m pip install \
    "accelerate>=0.30.0" \
    pillow \
    sentencepiece \
    pandas \
    matplotlib \
    jupyter \
    ipykernel \
    ipywidgets

echo "==> installing agent dependencies (rdkit, psycopg v3, pyyaml)"
python -m pip install \
    "rdkit>=2024.3" \
    "psycopg[binary]>=3.1" \
    "pyyaml>=6.0"

# ---- register the Jupyter kernel ---------------------------------------------
echo "==> registering the Jupyter kernel: ${KERNEL_DISPLAY}"
python -m ipykernel install --user \
    --name "${ENV_NAME}" \
    --display-name "${KERNEL_DISPLAY}"

# ---- verify the installation -------------------------------------------------
echo "==> verifying the installation"
python - <<'PY'
import torch, transformers, PIL
print(f"  torch          : {torch.__version__}")
print(f"  CUDA available : {torch.cuda.is_available()}")
if torch.cuda.is_available():
    print(f"  GPU            : {torch.cuda.get_device_name(0)}  x{torch.cuda.device_count()}")
print(f"  transformers   : {transformers.__version__}")
try:
    from transformers import Gemma4ForConditionalGeneration
    print("  Gemma 4 support: OK")
except Exception as e:
    print("  Gemma 4 support: FAIL ->", e)
import rdkit
from rdkit import Chem
print(f"  rdkit          : {rdkit.__version__}  (mol parse: {Chem.MolFromSmiles('CCO') is not None})")
import psycopg
print(f"  psycopg        : {psycopg.__version__}")
import yaml
print(f"  pyyaml         : {yaml.__version__}")
import vllm
print(f"  vllm           : {vllm.__version__}")
PY

echo ""
echo "============================================================"
echo " Setup complete."
echo "  - conda environment : ${ENV_NAME}"
echo "  - Jupyter kernel    : ${KERNEL_DISPLAY}"
echo ""
echo " Next steps:"
echo "  1) Gemma is a gated model, so log in to Hugging Face once:"
echo "       conda activate ${ENV_NAME}"
echo "       hf auth login"
echo "     Accept the licence at https://huggingface.co/google/gemma-4-31B-it"
echo "  2) Database connection: quickstart.ipynb builds a database and points the"
echo "     agent at it by itself, so nothing is needed for that. To run the agent"
echo "     outside the notebook, create config/postgresql_connect_config.json from"
echo "     config/postgresql_connect_config.example.json."
echo "  3) Serve the model, for example:"
echo "       vllm serve google/gemma-4-31B-it --port 8000"
echo "     The configuration files point at http://127.0.0.1:8000/v1 by default."
echo "============================================================"
