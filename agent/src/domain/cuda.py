"""Which GPUs to use (model.cuda_devices in config/agent_config.yaml).

CUDA_VISIBLE_DEVICES is read from the configuration rather than hard-coded at model load.
load_model(cuda_devices=...) overrides it per call.
"""

from __future__ import annotations

from . import appconfig


def cuda_devices():
    """The configured model.cuda_devices, or None (all GPUs) if unset or unreadable.

    load_model normalises the shape, so the raw value (list|str|int|None) is returned as is.
    """
    return appconfig.get("model", "cuda_devices", None)
