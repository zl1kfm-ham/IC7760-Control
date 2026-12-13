# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""The radios the program can control, and how they differ.

One program window controls one radio model. To run two radios, open a second window
(Radio > Open another radio window); each window keeps its own settings and layout.

IC-9700 facts come from wfview's rig file (rigs/IC-9700.rig, wfview 2.10, GPL-3.0):
no command 29 (per-receiver set/read: commands act on the selected band), no dual scope
(27 13), no SUB on/off (07 C0-C2; MAIN and SUB are always both on), no delta-TX (21 02),
no ATU (1C 01), scope 475 points with amplitudes 0-160, DATA OFF MOD = 1A 05 01 15,
DATA1 MOD = 1A 05 01 16 with MIC 00 / USB 03 / LAN 05.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field


@dataclass(frozen=True)
class RadioModel:
    key: str                     # "IC-7760" - shown to the user, used on the command line
    civ_addr: int                # factory CI-V address (also the model ID 19 00 returns)
    coverage: tuple              # ((low Hz, high Hz), ...) the radio tunes
    band_names: tuple
    band_plans: dict             # ITU region -> {band: (low, high, default Hz)}
    lsb_bands: frozenset         # bands where SSB means LSB
    modes: tuple                 # mode buttons
    preamp: dict
    att: dict
    power: tuple                 # ((up to Hz, max watts), ...)
    po_meter: tuple              # ((raw, watts), ...) power meter calibration
    cmd29: bool                  # per-receiver commands (29 <rx> ...)
    dual_scope: bool             # 27 13: both receivers' scopes stream at once
    sub_onoff: bool              # 07 C0/C1/C2 SUB receiver on/off
    has_dtx: bool                # 21 02 delta-TX
    has_atu: bool                # 1C 01 antenna tuner
    scope_amp_max: int
    scope_points: int
    scope_modes: dict
    menu_data_off_mod: bytes     # 1A 05 <these two bytes>
    menu_data_mod: bytes
    mod_values: dict             # "MIC" / "USB" / "LAN" -> value for those menu items
    mod_inputs: dict             # every transmit input offered, in menu order
    rit_max: int = 9999          # RIT offset limit, Hz
    # 25/26 frequency and mode: False = 00 MAIN / 01 SUB (IC-7760);
    # True = 00 the selected band / 01 the other band (IC-9700)
    sel_unsel: bool = False
    sim_freqs: tuple = field(default=(14_074_000, 7_074_000))

    @property
    def app_name(self) -> str:
        """Window title and the name the settings are stored under (one set per model)."""
        return f"{self.key} Control"

    def clamp_freq(self, hz: int) -> int:
        """Nearest frequency the radio can tune."""
        best = None
        for lo, hi in self.coverage:
            if lo <= hz <= hi:
                return int(hz)
            edge = lo if hz < lo else hi
            if best is None or abs(edge - hz) < abs(best - hz):
                best = edge
        return int(best)

    def max_watts(self, hz: int = 0) -> float:
        for upto, w in self.power:
            if hz <= upto:
                return w
        return self.power[-1][1]


_HF_COMMON = {
    "30": (10_100_000, 10_150_000, 10_136_000),
    "20": (14_000_000, 14_350_000, 14_074_000),
    "17": (18_068_000, 18_168_000, 18_100_000),
    "15": (21_000_000, 21_450_000, 21_074_000),
    "12": (24_890_000, 24_990_000, 24_915_000),
    "10": (28_000_000, 29_700_000, 28_074_000),
}
_HF_PLANS = {
    1: {"160": (1_810_000, 2_000_000, 1_840_000), "80": (3_500_000, 3_800_000, 3_573_000),
        "60": (5_351_500, 5_366_500, 5_357_000), "40": (7_000_000, 7_200_000, 7_074_000),
        **_HF_COMMON, "6": (50_000_000, 52_000_000, 50_313_000)},
    2: {"160": (1_800_000, 2_000_000, 1_840_000), "80": (3_500_000, 4_000_000, 3_573_000),
        "60": (5_330_500, 5_406_400, 5_357_000), "40": (7_000_000, 7_300_000, 7_074_000),
        **_HF_COMMON, "6": (50_000_000, 54_000_000, 50_313_000)},
    3: {"160": (1_800_000, 2_000_000, 1_840_000), "80": (3_500_000, 3_900_000, 3_573_000),
        "60": (5_351_500, 5_366_500, 5_357_000), "40": (7_000_000, 7_300_000, 7_074_000),
        **_HF_COMMON, "6": (50_000_000, 54_000_000, 50_313_000)},
}
_VUHF_23 = (1_240_000_000, 1_300_000_000, 1_296_174_000)
_VUHF_PLANS = {
    1: {"2m": (144_000_000, 146_000_000, 144_174_000), "70cm": (430_000_000, 440_000_000, 432_174_000),
        "23cm": _VUHF_23},
    2: {"2m": (144_000_000, 148_000_000, 144_174_000), "70cm": (420_000_000, 450_000_000, 432_174_000),
        "23cm": _VUHF_23},
    3: {"2m": (144_000_000, 148_000_000, 144_174_000), "70cm": (430_000_000, 440_000_000, 432_174_000),
        "23cm": _VUHF_23},
}

IC7760 = RadioModel(
    key="IC-7760", civ_addr=0xB2,
    coverage=((30_000, 60_000_000),),
    band_names=("160", "80", "60", "40", "30", "20", "17", "15", "12", "10", "6"),
    band_plans=_HF_PLANS, lsb_bands=frozenset({"160", "80", "40"}),
    modes=("LSB", "USB", "CW", "CW-R", "RTTY", "AM", "FM"),
    preamp={0: "Off", 1: "P.AMP 1", 2: "P.AMP 2"},
    att={0: "Off", 6: "6 dB", 12: "12 dB", 18: "18 dB"},
    power=((60_000_000, 200),),
    po_meter=((0, 0), (143, 100), (213, 200), (255, 240)),
    cmd29=True, dual_scope=True, sub_onoff=True, has_dtx=True, has_atu=True,
    scope_amp_max=200, scope_points=689,
    scope_modes={0: "Center", 1: "Fixed", 2: "Scroll-C"},
    menu_data_off_mod=b"\x01\x29", menu_data_mod=b"\x01\x30",
    mod_values={"MIC": 0x00, "USB": 0x01, "LAN": 0x09},
    # ACC and the mixed inputs: values not known for the IC-7760, so not offered
    mod_inputs={"MIC": 0x00, "USB": 0x01, "LAN": 0x09},
)

IC9700 = RadioModel(
    key="IC-9700", civ_addr=0xA2,
    coverage=((144_000_000, 148_000_000), (420_000_000, 450_000_000), (1_240_000_000, 1_300_000_000)),
    band_names=("2m", "70cm", "23cm"),
    band_plans=_VUHF_PLANS, lsb_bands=frozenset(),
    modes=("LSB", "USB", "CW", "CW-R", "RTTY", "AM", "FM", "DV", "DD"),
    preamp={0: "Off", 1: "P.AMP", 2: "Ext P.AMP", 3: "Both"},
    att={0: "Off", 10: "10 dB"},
    power=((200_000_000, 100), (1_000_000_000, 75), (2_000_000_000, 10)),
    po_meter=((0, 0), (43, 10), (83, 20), (143, 50), (183, 75), (213, 100), (255, 120)),
    cmd29=False, dual_scope=False, sub_onoff=False, has_dtx=False, has_atu=False,
    scope_amp_max=160, scope_points=475,
    scope_modes={0: "Center", 1: "Fixed", 2: "Scroll-C", 3: "Scroll-F"},
    menu_data_off_mod=b"\x01\x15", menu_data_mod=b"\x01\x16",
    mod_values={"MIC": 0x00, "USB": 0x03, "LAN": 0x05},
    # the radio menu order: MIC, ACC, MIC,ACC, USB, MIC,USB, LAN
    mod_inputs={"MIC": 0x00, "ACC": 0x01, "MIC+ACC": 0x02, "USB": 0x03, "MIC+USB": 0x04, "LAN": 0x05},
    rit_max=999,
    sel_unsel=True,
    sim_freqs=(144_174_000, 432_174_000),
)

MODELS = {m.key: m for m in (IC7760, IC9700)}
BY_ADDR = {m.civ_addr: m for m in MODELS.values()}

_current: RadioModel = IC9700   # IC-9700 Control


def current() -> RadioModel:
    return _current


def set_current(model: RadioModel | str) -> RadioModel:
    global _current
    _current = MODELS[model] if isinstance(model, str) else model
    return _current


def find(name: str | None) -> RadioModel | None:
    """'9700', 'ic9700', 'IC-9700' ... -> the model, or None."""
    if not name:
        return None
    digits = "".join(ch for ch in name if ch.isdigit())
    for m in MODELS.values():
        if digits and digits == "".join(ch for ch in m.key if ch.isdigit()):
            return m
    return None


def from_argv(argv: list[str]) -> RadioModel | None:
    """--radio 9700  or  --radio=IC-9700"""
    for i, a in enumerate(argv):
        if a == "--radio" and i + 1 < len(argv):
            return find(argv[i + 1])
        if a.startswith("--radio="):
            return find(a.split("=", 1)[1])
    return None


def launch_command(model: RadioModel, demo: bool = False) -> tuple[str, list[str]]:
    """Program + arguments that open a new window for this model."""
    args = ["--radio", model.key]
    if demo:
        args.append("--demo")
    if getattr(sys, "frozen", False):
        return sys.executable, args
    return sys.executable, ["-m", "ic9700ctl", *args]
