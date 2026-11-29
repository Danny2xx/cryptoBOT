"""Load the TOML config (config/default.toml) and build components from it."""

import tomllib
from pathlib import Path
from typing import Any

from engine.portfolio import Book, Portfolio
from execution.paper import PaperConfig
from risk.manager import RiskLimits
from strategies import registry
from strategies.base import Strategy

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "default.toml"


def load(path: Path = DEFAULT_CONFIG) -> dict[str, Any]:
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    names = [s["name"] for s in cfg.get("strategies", [])]
    if len(names) != len(set(names)):
        raise ValueError("strategy names must be unique")
    return cfg


def state_dir(cfg: dict[str, Any]) -> Path:
    p = Path(cfg.get("state_dir", "runtime"))
    return p if p.is_absolute() else ROOT / p


def strategies(cfg: dict[str, Any]) -> list[Strategy]:
    return [registry.build(s) for s in cfg.get("strategies", [])]


def portfolio(cfg: dict[str, Any]) -> Portfolio:
    return Portfolio(
        {
            s["name"]: Book(s["name"], float(s.get("allocation", 0.0)))
            for s in cfg.get("strategies", [])
        }
    )


def risk_limits(cfg: dict[str, Any]) -> RiskLimits:
    return RiskLimits.from_dict(cfg.get("risk", {}))


def paper_config(cfg: dict[str, Any]) -> PaperConfig:
    return PaperConfig.from_dict(cfg.get("paper", {}))
