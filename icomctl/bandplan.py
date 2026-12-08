# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Amateur band edges for the three ITU regions, and the chosen region (saved).

Region 1: Europe, Africa, Middle East, northern Asia
Region 2: the Americas
Region 3: Asia-Pacific, including New Zealand and Australia

The edges are the usual ITU / national allocations for HF and 6 m. Some countries differ
(60 m especially), so check your own licence conditions. The default frequency for each
band is where the app first tunes it; after that, each band remembers the last frequency used.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QSettings, Signal

BAND_NAMES = ("160", "80", "60", "40", "30", "20", "17", "15", "12", "10", "6")

# band -> (low Hz, high Hz, default Hz)
_COMMON = {
    "30": (10_100_000, 10_150_000, 10_136_000),
    "20": (14_000_000, 14_350_000, 14_074_000),
    "17": (18_068_000, 18_168_000, 18_100_000),
    "15": (21_000_000, 21_450_000, 21_074_000),
    "12": (24_890_000, 24_990_000, 24_915_000),
    "10": (28_000_000, 29_700_000, 28_074_000),
}
PLANS = {
    1: {"160": (1_810_000, 2_000_000, 1_840_000), "80": (3_500_000, 3_800_000, 3_573_000),
        "60": (5_351_500, 5_366_500, 5_357_000), "40": (7_000_000, 7_200_000, 7_074_000),
        **_COMMON, "6": (50_000_000, 52_000_000, 50_313_000)},
    2: {"160": (1_800_000, 2_000_000, 1_840_000), "80": (3_500_000, 4_000_000, 3_573_000),
        "60": (5_330_500, 5_406_400, 5_357_000), "40": (7_000_000, 7_300_000, 7_074_000),
        **_COMMON, "6": (50_000_000, 54_000_000, 50_313_000)},
    3: {"160": (1_800_000, 2_000_000, 1_840_000), "80": (3_500_000, 3_900_000, 3_573_000),
        "60": (5_351_500, 5_366_500, 5_357_000), "40": (7_000_000, 7_300_000, 7_074_000),
        **_COMMON, "6": (50_000_000, 54_000_000, 50_313_000)},
}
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
        return PLANS[self.value]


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
