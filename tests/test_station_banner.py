"""Station details across the top of the window: shared by both programs, grid to lat/long,
and the banner drawing what was entered."""
import pytest
from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])


@pytest.fixture
def isolated(monkeypatch):
    """Test-only settings, so the user's real station details are never touched."""
    from icomctl.ui import digital_panels as d7760
    from ic9700ctl.ui import digital_panels as d9700
    shared = ("ic-test-station", "Shared")
    monkeypatch.setattr(d7760, "SHARED_STATION", shared)
    monkeypatch.setattr(d9700, "SHARED_STATION", shared)
    org, name = QCoreApplication.organizationName(), QCoreApplication.applicationName()
    QCoreApplication.setOrganizationName("ic-test-station")
    QCoreApplication.setApplicationName("IC-7760 test")
    for s in (QSettings(*shared), QSettings()):
        s.clear()
    yield d7760, d9700
    for s in (QSettings(*shared), QSettings("ic-test-station", "IC-7760 test"),
              QSettings("ic-test-station", "IC-9700 test")):
        s.clear()
    QCoreApplication.setOrganizationName(org)
    QCoreApplication.setApplicationName(name)


def test_details_entered_in_one_program_show_in_the_other(isolated):
    d7760, d9700 = isolated
    d7760.save_station("ZL1ABC", "RF72ab", "Pat", "Auckland")
    QCoreApplication.setApplicationName("IC-9700 test")     # the other program's own settings
    st = d9700.station()
    assert (st["call"], st["grid"], st["name"], st["qth"]) == ("ZL1ABC", "RF72ab", "Pat", "Auckland")
    assert st["ntp"] == "pool.ntp.org"                       # not shared


def test_own_details_still_used_when_nothing_shared(isolated):
    d7760, _ = isolated
    QSettings().setValue("station/call", "ZL2OLD")
    assert d7760.station()["call"] == "ZL2OLD"


def test_grid_to_latlon():
    from icomctl.ui.widgets import grid_to_latlon, latlon_text
    lat, lon = grid_to_latlon("RF72ab")
    assert latlon_text(lat, lon) == "37.94°S 174.04°E"
    lat, lon = grid_to_latlon("JO01")                        # London-ish
    assert (round(lat, 1), round(lon, 1)) == (51.5, 1.0)
    assert grid_to_latlon("ZZ99") is None and grid_to_latlon("RF7") is None


@pytest.mark.parametrize("pkg", ["icomctl", "ic9700ctl"])
def test_banner_shows_the_details(pkg):
    import importlib
    w = importlib.import_module(f"{pkg}.ui.widgets")
    st = {"call": "ZL1ABC", "name": "Pat", "grid": "RF72ab", "qth": "Auckland"}
    b = w.StationBanner(lambda: st)
    b.resize(900, 46)
    assert b.parts() == [("name", "Pat"), ("grid", "RF72ab"), ("qth", "Auckland")]
    assert "37.94°S 174.04°E" in b.toolTip()
    b.grab()                                                 # paints without error
    st.update(call="", name="", grid="", qth="")
    b.refresh()
    assert b.parts() == []
    b.grab()                                                 # the "click to enter" prompt
    hits = []
    b.clicked.connect(lambda: hits.append(1))
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    QTest.mouseClick(b, Qt.LeftButton)
    assert hits == [1]
