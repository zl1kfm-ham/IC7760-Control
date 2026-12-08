# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
from icomctl import bandplan


def test_plans_complete_and_defaults_inside():
    for r, plan in bandplan.PLANS.items():
        assert set(plan) == set(bandplan.BAND_NAMES)
        for name, (lo, hi, d) in plan.items():
            assert lo <= d <= hi, (r, name)


def test_region_edges_differ():
    # 80 m: 3.85 MHz is in band in Regions 2 and 3, not in Region 1; 3.95 MHz only in Region 2
    p = bandplan.PLANS
    inside = lambda r, hz: p[r]["80"][0] <= hz <= p[r]["80"][1]
    assert not inside(1, 3_850_000) and inside(2, 3_850_000) and inside(3, 3_850_000)
    assert inside(2, 3_950_000) and not inside(3, 3_950_000)
    assert p[1]["40"][1] == 7_200_000 and p[3]["40"][1] == 7_300_000
