# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
from datetime import datetime, timezone

from ic9700ctl.ui.background import night_mask, subsolar_point


def test_subsolar_point_noon_utc_on_greenwich():
    lon, lat = subsolar_point(datetime(2026, 6, 21, 12, 0, tzinfo=timezone.utc))
    assert abs(lon) < 0.01 and 23.0 < lat < 23.5          # June solstice


def test_night_mask_day_and_night_sides():
    m = night_mask(360, 180, datetime(2026, 3, 20, 12, 0, tzinfo=timezone.utc))
    assert m[90, 180] == 0.0      # lon 0, equator at noon UTC: daylight
    assert m[90, 0] == 1.0        # lon 180: midnight
