"""Загрузка конфигурации через Hydra/OmegaConf."""
from __future__ import annotations

import os
from pathlib import Path

from omegaconf import OmegaConf

CONF_DIR = Path(os.environ.get("CONF_DIR", "conf"))


def load_config(name: str | None = None) -> OmegaConf:
    name = name or os.environ.get("CONFIG", "baseline")
    base = OmegaConf.load(CONF_DIR / "config.yaml")
    preset_path = CONF_DIR / "preset" / f"{name}.yaml"
    if preset_path.exists():
        preset = OmegaConf.load(preset_path)
        base = OmegaConf.merge(base, preset)
    return base