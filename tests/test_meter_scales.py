"""IC-7760 meter readings against the IC-7760 CI-V reference (command 15). Its power
amplifier runs on 48 V, so Vd/Id don't use the 13.8 V radios' scales."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from icomctl.ui.widgets import METER_SPECS  # noqa: E402

FMT = {name: fmt for name, _ticks, fmt, _red in METER_SPECS}


@pytest.mark.parametrize("name,raw,text", [
    ("Vd", 0, "0.0 V"), ("Vd", 151, "44.0 V"), ("Vd", 211, "52.0 V"),
    ("Vd", 181, "48.0 V"),                      # nominal: the manual's 48 V
    ("Id", 77, "5.0 A"), ("Id", 165, "10.0 A"), ("Id", 241, "15.0 A"),
    ("Po", 143, "100 W"), ("Po", 212, "200 W"),
    ("SWR", 48, "1.5"), ("SWR", 120, "3.0"),
    ("COMP", 241, "30 dB"),
])
def test_reference_points(name, raw, text):
    assert FMT[name](raw) == text


def test_reading_seen_on_the_radio():
    """The radio's value that the 13.8 V scale showed as 14.4 V is about 48 V."""
    raw = 180
    assert FMT["Vd"](raw).startswith("47.")
