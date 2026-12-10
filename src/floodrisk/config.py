"""Load config.yaml and resolve project paths."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

# Repo root = two levels up from src/floodrisk/
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = REPO_ROOT / "config.yaml"


@dataclass
class Config:
    raw: dict[str, Any]

    # --- study area -------------------------------------------------
    @property
    def county(self) -> str:
        return self.raw["study_area"]["county"]

    @property
    def county_slug(self) -> str:
        """Lowercase, filesystem-safe county name (e.g. 'breathitt')."""
        return self.county.lower().replace(" ", "_")

    @property
    def boundary(self) -> Path | None:
        """Path to the study-area boundary file, or None if not set."""
        b = self.raw["study_area"].get("boundary")
        return (REPO_ROOT / b) if b else None

    @property
    def bbox(self) -> tuple[float, float, float, float] | None:
        """Study-area bounding box (west, south, east, north) in lon/lat, or None."""
        b = self.raw["study_area"].get("bbox")
        return tuple(float(v) for v in b) if b else None

    @property
    def crs(self) -> str:
        return self.raw["crs"]

    # --- dem ----------------------------------------------------------
    @property
    def dem_product(self) -> str:
        return self.raw["dem"]["product"]

    @property
    def max_download_mb(self) -> float:
        return float(self.raw["dem"].get("max_download_mb", 3000))

    # --- paths --------------------------------------------------------
    def _path(self, key: str) -> Path:
        p = REPO_ROOT / self.raw["paths"][key]
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def raw_dir(self) -> Path:
        return self._path("raw")

    @property
    def processed_dir(self) -> Path:
        return self._path("processed")

    @property
    def outputs_dir(self) -> Path:
        return self._path("outputs")


def load_config(path: str | Path | None = None) -> Config:
    path = Path(path) if path else DEFAULT_CONFIG
    with open(path, encoding="utf-8") as f:
        return Config(yaml.safe_load(f))
