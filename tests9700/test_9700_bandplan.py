# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
from ic9700ctl import models


def test_plans_complete_and_defaults_inside():
    for m in models.MODELS.values():
        assert set(m.band_plans) == {1, 2, 3}
        for r, plan in m.band_plans.items():
            assert set(plan) == set(m.band_names), (m.key, r)
            for name, (lo, hi, d) in plan.items():
                assert lo <= d <= hi, (m.key, r, name)
                assert m.clamp_freq(d) == d, (m.key, name)   # radio can tune every band


def test_region_edges_differ():
    # 80 m: 3.85 MHz is in band in Regions 2 and 3, not in Region 1; 3.95 MHz only in Region 2
    p = models.IC7760.band_plans
    inside = lambda r, hz: p[r]["80"][0] <= hz <= p[r]["80"][1]
    assert not inside(1, 3_850_000) and inside(2, 3_850_000) and inside(3, 3_850_000)
    assert inside(2, 3_950_000) and not inside(3, 3_950_000)
    assert p[1]["40"][1] == 7_200_000 and p[3]["40"][1] == 7_300_000
    # 70 cm: 420-450 MHz in Region 2, 430-440 MHz elsewhere
    v = models.IC9700.band_plans
    assert v[2]["70cm"][0] == 420_000_000 and v[3]["70cm"] [:2] == (430_000_000, 440_000_000)
