# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Amateur band edges for the three ITU regions, and the chosen region (saved).

Region 1: Europe, Africa, Middle East, northern Asia
Region 2: the Americas
Region 3: Asia-Pacific, including New Zealand and Australia

The edges are the usual ITU / national allocations for HF, 6 m, 2 m, 70 cm and 23 cm. Some countries differ
(60 m especially), so check your own licence conditions. The default frequency for each
band is where the app first tunes it; after that, each band remembers the last frequency used.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QSettings, Signal

from . import models

# The bands (HF + 6 m for the IC-7760, 2 m / 70 cm / 23 cm for the IC-9700) come from the
# radio model: band -> (low Hz, high Hz, default Hz) for each region.
PLANS = {1: None, 2: None, 3: None}


def band_names() -> tuple:
    return models.current().band_names


def lsb_band(name: str) -> bool:
    """SSB convention: LSB below 10 MHz (except 60 m), USB above."""
    return name in models.current().lsb_bands
REGION_NAMES = {1: "Region 1 - Europe, Africa, Middle East",
                2: "Region 2 - the Americas",
                3: "Region 3 - Asia-Pacific (NZ, Australia)"}


class _Region(QObject):
    changed = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self._value = None

    @property
    def value(self) -> int:
        if self._value is None:
            try:
                self._value = int(QSettings().value("bands/region", 3))
            except (TypeError, ValueError):
                self._value = 3
            if self._value not in PLANS:
                self._value = 3
        return self._value

    def set(self, region: int) -> None:
        if region in PLANS and region != self.value:
            self._value = region
            QSettings().setValue("bands/region", region)
            self.changed.emit(region)

    @property
    def plan(self) -> dict:
        return models.current().band_plans[self.value]


_region: _Region | None = None


def region() -> _Region:
    global _region
    if _region is None:
        _region = _Region()
    return _region


def band_of(hz: int) -> str | None:
    """Which band (in the selected region) a frequency is in."""
    for name, (lo, hi, _d) in region().plan.items():
        if lo <= hz <= hi:
            return name
    return None


def default_freq(band: str) -> int:
    return region().plan[band][2]
