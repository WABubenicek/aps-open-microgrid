"""Site-constraints screen (config 0.8.0): optional inputs cap battery units; absent inputs change nothing."""
import pytest
from aps_engine import api
from aps_engine import siting
from aps_engine.config import Config

CFG = Config(private={})
BASE = {"zip": "02631", "kwh_day": 15, "peak_w": 6000}
LABEL = "customer-reported, verify before close"


def d(**kw):
    return api.design_system({**BASE, **kw}, CFG)


def strip(o):
    return {k: v for k, v in o.items() if k != "config_version"}


def test_no_screen_fields_identical_output():
    plain = d()
    assert "constraint" not in plain and "site_screen" not in plain
    assert strip(d(available_area={}, install_location=None, tenure="")) == strip(plain)


def test_renter_gets_design_with_consent_flag_and_next_step():
    r = d(tenure="rent", install_location="garage")
    assert r["design"] is not None
    ss = r["site_screen"]
    assert ss["consent_required"] is True
    assert any("written approval" in s and "before any quote or close" in s for s in ss["next_steps"])
    assert all(f["basis"] == LABEL for f in ss["fields"].values())
    assert ss["fields"]["tenure"]["value"] == "renter"
    assert len(ss["verify_at_close"]) == 5
    joined = " ".join(ss["verify_at_close"]).lower()
    for item in ("ownership", "measured space", "clearances", "permits", "hoa"):
        assert item in joined


def test_condo_building_type_sets_consent():
    assert d(tenure="own", building_type="condo")["site_screen"]["consent_required"] is True
    assert d(tenure="own", building_type="single_family")["site_screen"]["consent_required"] is False


@pytest.mark.parametrize("loc,cap", [("indoor_basement", 2), ("utility", 2), ("garage", 5), ("outdoor", 5), ("enclosure", 5)])
def test_code_cap_by_location(loc, cap):
    r = d(install_location=loc, kwh_day=60, peak_w=12000)
    c = r["constraint"]
    assert c["code_cap"] == cap
    if r["design"]:
        assert r["design"]["battery_units"] <= cap


def test_code_cap_math():
    scr = siting.normalize({"install_location": "indoor_basement"})
    assert siting.code_cap(CFG, scr, 14.3)[0] == 2      # 28.6 kWh <= 40
    assert siting.code_cap(CFG, scr, 16.0)[0] == 2
    scr = siting.normalize({"install_location": "garage"})
    assert siting.code_cap(CFG, scr, 14.3)[0] == 5      # 71.5 <= 80; 6 would be 85.8
    assert siting.code_cap(CFG, scr, 16.0)[0] == 5      # exactly 80
    assert siting.code_cap(CFG, scr, 21.0)[0] == 0      # > 20 kWh per unit


def test_wall_width_formula():
    # 15K (19.4 in, 2 in gaps) + 2 EG4 indoor (18.1 in, 6.69 in gaps), 36 in between batteries
    need = siting.wall_width_needed(2, 18.1, 6.69, 19.4, 2, 36)
    assert need == pytest.approx(2 + 19.4 + 6.69 + 36.2 + 36 + 6.69)


def test_fit_cap_limits_and_reports_given_up():
    r = d(install_location="indoor_basement", location_heated=True,
          available_area={"wall_width_in": 84, "wall_height_in": 96, "depth_in_front_in": 48})
    c = r["constraint"]
    assert c["fit_cap"] == 1 and "fit" in c["binding"]
    assert r["design"]["battery_units"] == 1
    assert c["capped"] is True and c["unconstrained"]["battery_units"] > 1
    g = c["given_up"]
    assert g["battery_units"] >= 1 and g["battery_only_hours_avg_load"] > 0 and g["usable_kwh"] > 0
    assert "battery unit" in c["summary"]
    assert any(e.get("below_min_units") for e in r["tradeoffs"]["grid"])


def test_manufacturer_spacing_fits_at_least_as_many():
    area = {"wall_width_in": 130}
    a = d(install_location="garage", available_area=area)["constraint"]["fit_cap"]
    b = d(install_location="garage", available_area=area, spacing_mode="manufacturer")["constraint"]["fit_cap"]
    assert b >= a


def test_no_space_no_design_with_reason():
    r = d(install_location="indoor_basement", available_area={"wall_width_in": 40})
    assert r["design"] is None
    assert any("no battery unit fits" in " ".join(e["reasons"]) for e in r["platform_report"])
    assert r["site_screen"]["next_steps"]


def test_shallow_depth_fails_working_space():
    r = d(install_location="garage", available_area={"wall_width_in": 200, "depth_in_front_in": 24})
    assert r["design"] is None
    assert any("110.26" in " ".join(e["reasons"]) for e in r["platform_report"])


def test_outdoor_and_unheated_default_all_weather():
    assert d(install_location="outdoor")["design"]["battery"] == "eg4-wallmount-allweather-14.3"
    assert d(install_location="indoor_basement", location_heated=False)["design"]["battery"] == "eg4-wallmount-allweather-14.3"
    assert d(install_location="garage")["design"]["battery"] == "eg4-wallmount-allweather-14.3"
    # All-Weather is the default everywhere (owner decision 2026-12-06); PowerPro stays available when requested.
    assert d(install_location="garage", location_heated=True)["design"]["battery"] == "eg4-wallmount-allweather-14.3"
    assert d(install_location="indoor_basement")["design"]["battery"] == "eg4-wallmount-allweather-14.3"
    assert d(install_location="indoor_basement", location_heated=True, battery="eg4-wallmount-powerpro-14.3")["design"]["battery"] == "eg4-wallmount-powerpro-14.3"


def test_explicit_indoor_battery_outdoors_is_flagged_not_overridden():
    r = d(install_location="outdoor", battery="eg4-wallmount-powerpro-14.3")
    assert r["design"]["battery"] == "eg4-wallmount-powerpro-14.3"
    assert any(f["id"] == "indoor_battery_unheated" for f in r["site_screen"]["flags"])


def test_budget_cap():
    r = d(tenure="own", budget_usd=15000, kwh_day=40, peak_w=9000)
    c = r["constraint"]
    assert c["budget_cap"] is not None
    if r["design"] and c["budget_cap"]:
        assert r["design"]["battery_units"] <= c["budget_cap"]
        assert c["design"]["cost_at_cost"] <= 15000


def test_override_cap():
    r = d(max_battery_units=1, kwh_day=30)
    assert r["design"]["battery_units"] == 1 and "override" in r["constraint"]["binding"]


def test_door_window_clearance_flag():
    r = d(install_location="outdoor", door_window_clearance_in=20)
    assert any(f["id"] == "door_window_clearance" for f in r["site_screen"]["flags"])
    assert not any(f["id"] == "door_window_clearance" for f in d(install_location="outdoor", door_window_clearance_in=48)["site_screen"]["flags"])


def test_s16_unpublished_footprint_uses_placeholder():
    scr = siting.normalize({"install_location": "garage", "available_area": {"wall_width_in": 150}})
    n, basis, _ = siting.fit_cap(CFG, scr, "solark-s16", "solark-15k-2p-n")
    assert n is not None and "placeholder" in basis


def test_wall_dimensions_alias():
    a = d(install_location="garage", available_area={"wall_width_in": 120})["constraint"]["fit_cap"]
    b = d(install_location="garage", wall_dimensions={"wall_width_in": 120})["constraint"]["fit_cap"]
    assert a == b
