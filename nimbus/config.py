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
        base = OmegaConf.merge(base, OmegaConf.load(preset_path))
        
    eval_path = CONF_DIR / "evaluation" / "default.yaml"
    if eval_path.exists():
        base = OmegaConf.merge(base, OmegaConf.load(eval_path))
    return base