"""Public functions: design_system, get_incentives, model_financing, explore_tradeoffs."""
import math
from .config import Config, ConflictBlocked
from .region import resolve_region
from .load import build_load
from .equipment import inverter, battery, generator
from .solar import solar_info
from .simulate import simulate, battery_only_hours
from .costs import cost_design
from . import finance as _fin
from . import siting as _site

ENGINE_VERSION = "0.2.0"
SOLARK = ["solark-12k-2p-ll", "solark-12k-2p-n", "solark-15k-2p-n", "solark-18k-2p-n"]
DEFAULT_BATTERY = "eg4-wallmount-powerpro-14.3"
S16 = "solark-s16"
RESEARCH_PLATFORMS = ["eg4", "enphase", "franklinwh"]


def _cfg(cfg):
    return cfg if cfg is not None else Config()


def _floor_units(cfg, sku, load, target_h):
    b = battery(cfg, sku)
    rte = cfg.val("design_rules/battery/round_trip_eff")
    per = b["kwh"] * b["usable_fraction"] * rte ** 0.5
    return max(cfg.val("design_rules/battery/min_units_serious"), math.ceil(target_h * load["avg_kw"] / per))


def _meets(sim, req):
    if not sim["feasible"]:
        return False
    if not req.get("gen_allowed", True) and sim["gen_kwh"] > 0:
        return False
    lim = req.get("fuel_limit_gal")
    return lim is None or sim["total_gal"] <= lim


def explore_tradeoffs(base_design, vary=None, req=None, cfg=None, weather_case="storm", outage_days=None,
                      load=None, region=None):
    cfg = _cfg(cfg); req = req or {}
    region = region or resolve_region(cfg, req.get("address"), req.get("zip"), req.get("online", False),
                                      req.get("national_baseline", True), req.get("utility_eiaid"))
    outage_days = outage_days or req.get("outage_days", 7)
    vary = vary or {}
    tiers = vary.get("load_tier", [req.get("tier", "bare_minimum")])
    grid = []
    min_u = min_cfg = cfg.val("design_rules/battery/min_units_serious")
    if req.get("_min_units_cap") is not None:  # site-screen cap below the usual floor: allow, flag via below_min_units
        min_u = min(min_u, req["_min_units_cap"])
    base_bat = base_design.get("battery") or DEFAULT_BATTERY
    batteries = list(vary.get("battery", [base_bat]))
    if _wants_s16(req) and S16 not in batteries and _compatible(cfg, S16, base_design.get("inverter")):
        batteries.append(S16)
    batteries = [b for b in batteries if _compatible(cfg, b, base_design.get("inverter"))] or [base_bat]
    for tier in tiers:
        ld = load if (load and tier == load["tier"]) else build_load(cfg, tier, req.get("kwh_day"), req.get("peak_w"),
                                                                      req.get("appliances"), req.get("adders"))
        for u in vary.get("battery_units", [base_design.get("battery_units", 2)]):
          for bat in batteries:
            for pv in vary.get("pv_kw", [base_design.get("pv_kw_new", 0)]):
                for g in vary.get("generator", [base_design.get("generator")]):
                    d = {**base_design, "battery_units": u, "pv_kw_new": pv, "generator": g, "battery": bat,
                         "gen_allowed": g is not None and base_design.get("gen_allowed", True)}
                    s = simulate(cfg, d, ld, region, weather_case, outage_days)
                    c = cost_design(cfg, d)
                    row = {"inverter": d["inverter"], "battery": bat, "battery_status": _battery_status(cfg, bat), "battery_units": u, "usable_kwh": s["usable_kwh"], "pv_kw_new": pv,
                           "generator": g, "gen_kw_effective": s["gen_effective_kw"], "load_tier": tier,
                           "kwh_day": ld["kwh_day"], "cost_at_cost": c["total_at_cost"],
                           "gen_hrs_per_day": s["avg_gen_hrs_per_day"], "total_gal": s["total_gal"],
                           "gen_free_hours": s["gen_free_hours"], "unserved_kwh": s["unserved_kwh"],
                           "resilience_hours": s["resilience_hours"],
                           "below_min_units": u < min_cfg,
                           "meets_goal": _meets(s, {**req, "gen_allowed": d["gen_allowed"]}) and u >= min_u}
                    if c["total_at_cost"] is not None:
                        f = _fin.model_financing(cfg, region, d, c, s["usable_kwh"])
                        row.update(annual_value=f.get("annual_value_yr1"), simple_payback=f.get("payback_years"),
                                   npv=f.get("npv"))
                    grid.append(row)
    ok = [r for r in grid if r["meets_goal"] and r["cost_at_cost"] is not None]
    rec = min(ok, key=lambda r: (r["cost_at_cost"], r["total_gal"])) if ok else None
    res = {"weather_case": weather_case, "outage_days": outage_days, "grid": grid, "recommendation": rec}
    if S16 in batteries:
        res["battery_comparison"] = battery_comparison(cfg)
    return res


def _wants_s16(req):
    req = req or {}
    return req.get("battery_brand") == "sol-ark-s16" or req.get("battery") == S16 or bool(req.get("include_announced"))


def _compatible(cfg, bid, iid):
    comp = cfg.raw(f"catalog/batteries/{bid}/compatible_inverters")
    return comp is None or iid is None or iid in cfg.val(f"catalog/batteries/{bid}/compatible_inverters")


def _battery_status(cfg, bid):
    r = cfg.raw(f"catalog/batteries/{bid}") or {}
    return r.get("availability", "shipping")


def battery_comparison(cfg, designs=None):
    """$/kWh: EG4 default vs announced Sol-Ark S16 (preliminary)."""
    out = {}
    for bid in (DEFAULT_BATTERY, S16):
        b = battery(cfg, bid); usable = b["kwh"] * b["usable_fraction"]
        out[bid] = {"price_per_unit": b["price"], "price_status": b["price_status"], "usable_kwh_per_unit": round(usable, 2),
                    "per_usable_kwh": round(b["price"] / usable, 0), "availability": _battery_status(cfg, bid)}
        if designs and bid in designs:
            out[bid].update(designs[bid])
    out["delta_per_usable_kwh"] = out[S16]["per_usable_kwh"] - out[DEFAULT_BATTERY]["per_usable_kwh"]
    out["flags"] = ["Sol-Ark S16 is ANNOUNCED, not shipping: preliminary specifications, subject to change (RE+ 2026); confidence low",
                    "S16 price is target MSRP $4,350; street price unknown",
                    "UL 1973 units ship Jan 2027; UL 9540 (required for grid-interconnected systems) ships Apr 2027",
                    "EG4 WallMount PowerPro 14.3 remains the default"]
    return out


def _size_platform(cfg, iid, req, load, region, scr=None):
    """Return best design for one inverter model (or rejection). `scr` (normalized site screen) caps battery units."""
    inv = inverter(cfg, iid)
    peak = load["peak_w"]
    pv_total = (req.get("pv_kw_new", 0) + req.get("pv_kw_existing", 0)) * 1000
    reasons = []
    if inv["battery_side_w"] < peak:
        reasons.append(f"peak {peak:.0f} W exceeds battery-side continuous {inv['battery_side_w']} W")
    if inv["pv_max_w"] and pv_total > inv["pv_max_w"] * (inv["max_units"] if inv["platform"] == "tesla" else 1):
        reasons.append(f"PV {pv_total/1000:.1f} kW exceeds usable PV max {inv['pv_max_w']/1000:.1f} kW")
    bat = req.get("battery", DEFAULT_BATTERY)
    if inv["platform"] != "tesla" and not _compatible(cfg, bat, iid):
        reasons.append(f"battery {bat} not listed as compatible with {iid}")
    if reasons:
        return {"status": "rejected", "reasons": reasons}
    gen_id = req.get("generator", cfg.val("catalog/default_portable_generator")) if req.get("gen_allowed", True) else None
    base = {"inverter": iid, "n_inverters": 1, "pv_kw_new": req.get("pv_kw_new", 0),
            "pv_kw_existing": req.get("pv_kw_existing", 0), "generator": gen_id,
            "gen_allowed": req.get("gen_allowed", True), "battery": bat}
    if inv["platform"] == "tesla":
        units_opts = list(range(1, inv["max_units"] + 1))
    else:
        f = _floor_units(cfg, base["battery"], load, req.get("target_hours", 24))
        units_opts = list(range(f, f + 4))
    site = None
    if scr is not None:
        tesla = inv["platform"] == "tesla"
        site = _site.caps(cfg, scr, None if tesla else bat, iid, inv["integrated_kwh"] if tesla else battery(cfg, bat)["kwh"])
        hard = site["cap_before_budget"]
        if hard == 0:
            return {"status": "rejected", "reasons": [f"site screen: no battery unit fits or is allowed ({site['fit_basis'] if site['fit_cap'] == 0 else site['code_basis']})"],
                    "siting": site}
        if hard is not None:
            req = {**req, "_min_units_cap": hard}
            opts = [u for u in units_opts if u <= hard]
            units_opts = opts if opts else [hard]
            if scr["budget_usd"] and units_opts[0] > 1:  # let the budget cap search below the goal floor too
                units_opts = list(range(1, units_opts[0])) + units_opts
        elif scr["budget_usd"]:
            units_opts = list(range(1, units_opts[0])) + units_opts
    ex = explore_tradeoffs(base, {"battery_units": units_opts, "battery": [bat]}, req, cfg, "storm", req.get("outage_days", 7), load, region)
    if site is not None:
        bc = _site.budget_cap(ex["grid"], scr["budget_usd"])
        site["budget_cap"] = bc
        caps_known = [v for v in (site["cap_before_budget"], bc if bc else None) if v is not None]
        site["max_battery_units"] = min(caps_known) if caps_known else None
        site["binding"] = ([k for k, v in (("code", site["code_cap"]), ("fit", site["fit_cap"]), ("override", site["override_cap"]),
                                            ("budget", bc if bc else None)) if v is not None and v == site["max_battery_units"]]
                           if site["max_battery_units"] is not None else [])
        if bc == 0:
            site.setdefault("notes", []).append(f"budget ${scr['budget_usd']:,.0f} is below the smallest design; budget cap not applied")
        if site["max_battery_units"] is not None:
            ex = {**ex, "grid": [r for r in ex["grid"] if r["battery_units"] <= site["max_battery_units"]]}
    feas = [r for r in ex["grid"] if r["meets_goal"]]
    notes = []
    gen = generator(cfg, gen_id)
    if gen and inv["platform"] != "tesla" and gen["rated_kw"] * 1000 > inv["gen_port_max_w"]:
        notes.append(f"generator {gen['rated_kw']} kW limited to {inv['gen_port_max_w']/1000:.1f} kW at GEN port")
    pt = cfg.val(f"catalog/inverters/{iid}/grid_passthrough_a") if "grid_passthrough_a" in cfg.raw(f"catalog/inverters/{iid}") else None
    if iid == "solark-12k-2p-ll" and pt:
        notes.append(f"{pt:.0f} A grid passthrough: can serve a 100 A service/backup panel without a panel upgrade")
    if not feas and site is not None and site.get("max_battery_units") is not None and ex["grid"]:
        priced = [r for r in ex["grid"] if r["cost_at_cost"] is not None]
        if priced:  # capped: best effort at the cap, goal shortfall reported by design_system
            best = min(priced, key=lambda r: (r["unserved_kwh"], -r["battery_units"], r["cost_at_cost"]))
            design = {**base, "battery_units": best["battery_units"]}
            notes.append(f"site cap {site['max_battery_units']} unit(s) ({'/'.join(site['binding'])}): outage goal not fully met")
            return {"status": "candidate", "design": design, "row": best, "tradeoffs": ex, "notes": notes,
                    "siting": site, "goal_met": False}
    if not feas:
        worst = min(ex["grid"], key=lambda r: r["unserved_kwh"])
        return {"status": "rejected", "reasons": [f"goal not met at storm sun: {worst['unserved_kwh']} kWh unserved"
                                                  if worst["unserved_kwh"] > 0 else "goal not met (fuel/gen limit)"], "tradeoffs": ex}
    priced = [r for r in feas if r["cost_at_cost"] is not None]
    if not priced:
        return {"status": "needs_research", "reasons": ["price unknown (NEEDS RESEARCH)"], "tradeoffs": ex, "notes": notes}
    best = min(priced, key=lambda r: (r["cost_at_cost"], r["total_gal"]))
    design = {**base, "battery_units": best["battery_units"]}
    out = {"status": "candidate", "design": design, "row": best, "tradeoffs": ex, "notes": notes}
    if site is not None:
        out.update(siting=site, goal_met=True)
    return out


def pick_with_tie_band(cands, band, preferred_platform="sol-ark"):
    """cands: [{id, platform, net_cost}]. Lowest net cost wins unless a preferred-platform candidate is
    within `band` of the best."""
    if not cands:
        return None
    best = min(cands, key=lambda c: c["net_cost"])
    pref = [c for c in cands if c["platform"] == preferred_platform and c["net_cost"] <= best["net_cost"] * (1 + band)]
    return min(pref, key=lambda c: c["net_cost"]) if pref else best


def _goal_needs_gen_recharge(cfg, req, load, region, scr=None):
    """True if the outage goal cannot be met at storm sun by battery+PV alone (largest practical bank)."""
    if not req.get("gen_allowed", True):
        return False
    units = _floor_units(cfg, "eg4-wallmount-powerpro-14.3", load, req.get("target_hours", 24)) + 3
    if scr is not None:
        cap = _site.caps(cfg, scr, "eg4-wallmount-powerpro-14.3", "solark-15k-2p-n", 14.3)["cap_before_budget"]
        if cap:
            units = min(units, cap)
    d = {"inverter": "solark-15k-2p-n", "battery": "eg4-wallmount-powerpro-14.3", "battery_units": units,
         "pv_kw_new": req.get("pv_kw_new", 0), "pv_kw_existing": req.get("pv_kw_existing", 0),
         "generator": None, "gen_allowed": False}
    return not simulate(cfg, d, load, region, "storm", req.get("outage_days", 7))["feasible"]


def _fuel_plan(cfg, design, region):
    ld = build_load(cfg, "bare_minimum")
    d = {**design, "gen_allowed": True}
    days = cfg.val("design_rules/fuel/autonomy_days_default")
    s = simulate(cfg, d, ld, region, "storm", days)
    can = cfg.val("design_rules/fuel/can_gal"); mn = cfg.val("design_rules/fuel/min_gal")
    plan = max(mn, math.ceil(s["total_gal"] * 1.1 / can) * can) if d.get("generator") else 0
    return {"basis": f"bare_minimum ({ld['kwh_day']} kWh/day) x {days} days at STORM sun (PSH {s['psh']})",
            "energy_kwh": round(ld["kwh_day"] * days, 1), "sim_gal": s["total_gal"],
            "plan_gal": plan, "cans": f"{plan // can} x {can}-gal cans" if plan else None,
            "propane_alt_lb": s.get("propane_lb"),
            "storage": "stabilizer; rotate fuel every 6-12 months"}


def design_system(req, cfg=None):
    cfg = _cfg(cfg)
    if req.get("battery_brand") == "sol-ark-s16":
        req = {**req, "battery": S16}
    scr = _site.normalize(req) if _site.active(req) else None
    bat_reason = None
    if scr is not None:
        auto_bat, bat_reason = _site.choose_battery(req, scr)
        if auto_bat:
            req = {**req, "battery": auto_bat}
    conflicts = cfg.scan_conflicts()
    if conflicts:
        raise ConflictBlocked(f"config has conflict values; refusing to publish: {conflicts}")
    region = resolve_region(cfg, req.get("address"), req.get("zip"), req.get("online", False),
                            req.get("national_baseline", True), req.get("utility_eiaid"))
    load = build_load(cfg, req.get("tier", "bare_minimum"), req.get("kwh_day"), req.get("peak_w"),
                      req.get("appliances"), req.get("adders"))
    band = cfg.val("policy/preferred_tie_band")
    needs_recharge = _goal_needs_gen_recharge(cfg, req, load, region, scr)
    report, cands = [], []
    default_model = cfg.val("design_rules/inverter_select/default_model")
    models = SOLARK + ["tesla-powerwall-3"]
    if req.get("inverter") and req["inverter"] != "auto":
        models = [req["inverter"]]
    sized = {}
    for iid in models:
        inv = inverter(cfg, iid)
        if inv["platform"] == "tesla" and needs_recharge:
            report.append({"candidate": iid, "status": "rejected", "reasons": [
                f"cannot recharge battery from generator; {req.get('outage_days', 7)}-day goal at storm sun needs generator recharge"]})
            continue
        r = _size_platform(cfg, iid, req, load, region, scr)
        sized[iid] = r
        entry = {"candidate": iid, "status": r["status"], "reasons": r.get("reasons", []) + r.get("notes", [])}
        if r["status"] == "candidate":
            c = cost_design(cfg, r["design"])
            f = _fin.model_financing(cfg, region, r["design"], c, r["row"]["usable_kwh"])
            verified_gs = sum(g["annual_income"] or 0 for g in f["grid_services"] if g["included_in_payback"]) * 5
            net = c["total_at_cost"] - f["incentives"]["total_incentives"] - verified_gs
            cands.append({"id": iid, "platform": inv["platform"], "net_cost": net})
            entry.update(net_cost_5yr=round(net, 0), cost_at_cost=c["total_at_cost"], battery_units=r["design"]["battery_units"])
            for g in f["grid_services"]:
                if g["status"] == "pending eligibility":
                    entry["reasons"].append(f"{g['program']}: pending eligibility, excluded from payback")
        report.append(entry)
    for p in RESEARCH_PLATFORMS:
        report.append({"candidate": p, "status": "needs_research", "reasons": ["required capability flags unknown"]})
    pick = None
    if cands:
        ids = [c["id"] for c in cands]
        ll = _ll_rule(cfg, req, load, ids)
        if ll and not req.get("prefer_12k") and req.get("inverter", "auto") == "auto":
            pick = ll["model"]; why = ll["why"]
            other = pick_with_tie_band([c for c in cands if c["platform"] != "sol-ark"] + [c for c in cands if c["id"] == pick], band)
            if other and other["platform"] != "sol-ark":
                pick = other["id"]; why = "lower net cost beyond Sol-Ark tie band"
        elif default_model in ids and not req.get("prefer_12k") and req.get("inverter", "auto") == "auto":
            pick = default_model; why = "owner default (15K: rapid recharge with oversized generator)"
            if "solark-12k-2p-ll" in ids:
                why += f"; 12K-LL not preferred: {_ll_rule(cfg, req, load, ids, explain=True)}"
            other = pick_with_tie_band([c for c in cands if c["platform"] != "sol-ark"] + [c for c in cands if c["id"] == pick], band)
            if other and other["platform"] != "sol-ark":
                pick = other["id"]; why = "lower net cost beyond Sol-Ark tie band"
        else:
            sol = [c for c in cands if c["id"] == "solark-12k-2p-n"] if req.get("prefer_12k") else []
            chosen = sol[0] if sol else pick_with_tie_band(cands, band)
            pick = chosen["id"]; why = "12K requested (<=9 kW / CLC eligibility)" if sol else "lowest net cost (Sol-Ark wins within tie band)"
        for e in report:
            if e["candidate"] == pick:
                e["status"] = "picked"; e["reasons"].insert(0, why)
            elif e["status"] == "candidate":
                e["status"] = "alternative"
    out = {"engine_version": ENGINE_VERSION, "config_version": cfg.version,
           "status": "preliminary", "region": {k: v for k, v in region.items() if k != "climate"},
           "climate": region["climate"],
           "load": {k: v for k, v in load.items() if k != "hourly_kw"},
           "goal": {"outage_days": req.get("outage_days", 7), "weather_case": "storm",
                    "gen_allowed": req.get("gen_allowed", True), "needs_generator_recharge": needs_recharge},
           "platform_report": report}
    if not pick:
        out["design"] = None
        out["message"] = "No feasible priced design; see platform_report"
    else:
        r = sized[pick]; d = r["design"]
        sim = simulate(cfg, d, load, region, "storm", req.get("outage_days", 7))
        avg = simulate(cfg, d, load, region, "average", req.get("outage_days", 7))
        c = cost_design(cfg, d)
        fin = _fin.model_financing(cfg, region, d, c, sim["usable_kwh"], req.get("finance_mode", "cash"))
        gen = generator(cfg, d.get("generator"))
        start = cfg.val("design_rules/battery/gen_start_soc")
        out.update(design=d, bom=c, simulation_storm=sim, simulation_average_info_only=avg,
                   battery_only_hours_avg_load=round(battery_only_hours(cfg, d, load), 1),
                   generator_operation=None if not gen else (
                       f"Automatic start at {int(start*100)}% battery." if gen["auto_start"] else
                       f"Manual-start portable: you start it when the battery reaches {int(start*100)}% "
                       f"(the inverter alerts you); it recharges to {int(cfg.val('design_rules/battery/gen_stop_soc')*100)}%."),
                   fuel_plan=_fuel_plan(cfg, d, region) if gen else None,
                   tradeoffs=r["tradeoffs"], finance=fin)
        if _wants_s16(req):
            out["battery_comparison"] = _s16_comparison(cfg, req, load, region, pick, d, c, scr)
        if scr is not None:
            out["constraint"] = _constraint_report(cfg, req, load, region, pick, r, sim, scr)
        if d["battery"] == S16:
            out.setdefault("warnings", []).append("Design uses ANNOUNCED Sol-Ark S16 (preliminary specs, not shipping). "
                                                  "UL 9540 for interconnected systems ships April 2027.")
    sol = solar_info(region.get("lat"), region.get("lon"), region.get("online", False))
    out["solar"] = sol
    out["confidence"] = {"region": "high" if region.get("pack_id") == "ma-clc" else
                         ("medium" if (region.get("utility_info") or {}).get("confidence") == "medium" else "low") if region.get("state") else "none",
                         "basis": "verified (curated MA pack)" if str(region.get("pack_id", "")).startswith("ma-") else "auto_sourced (national baseline)",
                         "tariff": region.get("tariff_confidence"), "climate": region["climate"]["confidence"],
                         "solar": "medium (PVWatts v8 annual; storm sizing still uses PSH-scaled hourly shape)" if sol["confidence"] == "medium" else "low (synthetic profile)", "prices": "street/owner values; see bom lines"}
    out["disclaimers"] = [cfg.val("policy/licensed_review_gate"),
                          "Preliminary estimate, not licensed engineering. Not a quote.",
                          "Solar output uses a SYNTHETIC hourly profile unless PVWatts is available.",
                          "Federal §25D credit expired after 2025-12-31; §48E for TPO is unverified."]
    if scr is not None:
        out["site_screen"] = _site.screen_block(cfg, req, scr, req.get("battery") or DEFAULT_BATTERY, bat_reason)
        if out.get("design") is None:
            out["site_screen"]["next_steps"].append("No design fits the reported space/location; see platform_report reasons.")
    out["attribution"] = "APS Open Microgrid Design Engine by Antifragile Power Systems (code Apache-2.0, data CC-BY-4.0)"
    out["handoff"] = {"label": "Get a firm quote / financing", "email": "hello@antifragilepower.com",
                      "consent_required": True, "consent_text": cfg.val("policy/consent_text"),
                      "consent_version": cfg.raw("policy/consent_text").get("version")}
    return out


def _ll_rule(cfg, req, load, ids, explain=False):
    """12K-LL preferred when peak <= 10 kW, its design meets the goal (incl. generator recharge), and the
    generator fits its 14 kW GEN port; otherwise 15K stays default (oversized-gen rapid recharge)."""
    rule = cfg.val("design_rules/inverter_select/ll_rule")
    gen_id = req.get("generator", cfg.val("catalog/default_portable_generator")) if req.get("gen_allowed", True) else None
    gen = generator(cfg, gen_id)
    why_not = None
    if rule["model"] not in ids:
        why_not = "no feasible priced 12K-LL design (peak, PV, or goal)"
    elif load["peak_w"] > rule["max_peak_w"]:
        why_not = f"peak {load['peak_w']:.0f} W > {rule['max_peak_w']} W"
    elif gen and gen["rated_kw"] > rule["max_generator_kw"]:
        why_not = f"generator {gen['rated_kw']} kW exceeds 12K-LL GEN port {rule['max_generator_kw']} kW (15K for rapid recharge)"
    if explain:
        return why_not
    if why_not:
        return None
    return {"model": rule["model"], "why": f"12K-LL rule: peak {load['peak_w']:.0f} W <= {rule['max_peak_w']} W, goal met, "
            f"generator {'none' if not gen else str(gen['rated_kw']) + ' kW'} within 14 kW GEN port; 100 A passthrough avoids panel upgrade on 100 A service"}


def _s16_comparison(cfg, req, load, region, pick, d, c, scr=None):
    """Size the picked inverter with the other battery (EG4 default vs S16) and compare $/kWh."""
    def summary(design, cost):
        s = simulate(cfg, design, load, region, "storm", req.get("outage_days", 7))
        return {"battery_units": design["battery_units"], "usable_kwh": s["usable_kwh"], "cost_at_cost": cost["total_at_cost"],
                "total_gal": s["total_gal"]}
    designs = {d["battery"]: summary(d, c)}
    other = DEFAULT_BATTERY if d["battery"] == S16 else S16
    if _compatible(cfg, other, pick) and inverter(cfg, pick)["platform"] != "tesla":
        r = _size_platform(cfg, pick, {**req, "battery": other}, load, region, scr)
        if r["status"] == "candidate":
            designs[other] = summary(r["design"], cost_design(cfg, r["design"]))
        else:
            designs[other] = {"status": r["status"], "reasons": r.get("reasons")}
    else:
        designs[other] = {"status": "incompatible", "reasons": [f"{other} not listed as compatible with {pick}"]}
    out = battery_comparison(cfg, designs)
    if all("cost_at_cost" in designs.get(k, {}) for k in (DEFAULT_BATTERY, S16)):
        out["system_cost_delta_s16_minus_eg4"] = round(designs[S16]["cost_at_cost"] - designs[DEFAULT_BATTERY]["cost_at_cost"], 0)
    return out


def _constraint_report(cfg, req, load, region, pick, r, sim, scr):
    """Compare the site-capped design with the unconstrained design for the same inverter and battery."""
    site = r.get("siting") or {}
    d = r["design"]; days = req.get("outage_days", 7)
    free = _size_platform(cfg, pick, {k: v for k, v in req.items() if k != "_min_units_cap"}, load, region, None)

    def summ(design, s, goal_met):
        need = load["kwh_day"] * days
        return {"battery": design["battery"], "battery_units": design["battery_units"], "usable_kwh": s["usable_kwh"],
                "battery_only_hours_avg_load": round(battery_only_hours(cfg, design, load), 1),
                "gen_hrs_per_day": s["avg_gen_hrs_per_day"], "total_gal": s["total_gal"],
                "unserved_kwh": s["unserved_kwh"], "goal_met": goal_met,
                "coverage_pct": round(100 * max(0.0, 1 - s["unserved_kwh"] / need), 1) if need else None,
                "cost_at_cost": cost_design(cfg, design)["total_at_cost"]}
    capped = summ(d, sim, r.get("goal_met", True))
    out = {"max_battery_units": site.get("max_battery_units"), "binding": site.get("binding", []),
           "code_cap": site.get("code_cap"), "code_basis": site.get("code_basis"),
           "fit_cap": site.get("fit_cap"), "fit_basis": site.get("fit_basis"), "fit_width_needed_in": site.get("fit_width_needed_in"),
           "budget_cap": site.get("budget_cap"), "override_cap": site.get("override_cap"), "notes": site.get("notes", []),
           "design": capped, "basis": cfg.val("policy/siting/screen_label")}
    if free.get("status") == "candidate":
        fs = simulate(cfg, free["design"], load, region, "storm", days)
        un = summ(free["design"], fs, True)
        out["unconstrained"] = un
        out["capped"] = un["battery_units"] > capped["battery_units"]
        out["given_up"] = {"battery_units": un["battery_units"] - capped["battery_units"],
                           "usable_kwh": round(un["usable_kwh"] - capped["usable_kwh"], 1),
                           "battery_only_hours_avg_load": round(un["battery_only_hours_avg_load"] - capped["battery_only_hours_avg_load"], 1),
                           "extra_gen_hrs_per_day": round(capped["gen_hrs_per_day"] - un["gen_hrs_per_day"], 2),
                           "extra_fuel_gal": round(capped["total_gal"] - un["total_gal"], 1),
                           "unserved_kwh": round(capped["unserved_kwh"] - un["unserved_kwh"], 1),
                           "coverage_pct_points": round((un["coverage_pct"] or 0) - (capped["coverage_pct"] or 0), 1)}
    else:
        out["unconstrained"] = None; out["capped"] = False
    if out["capped"]:
        g = out["given_up"]
        out["summary"] = (f"Space/code/budget allow {capped['battery_units']} battery unit(s) ({'/'.join(out['binding'])}); "
                          f"the unconstrained design uses {out['unconstrained']['battery_units']}. Battery-only runtime at average load drops "
                          f"{g['battery_only_hours_avg_load']:g} h (to {capped['battery_only_hours_avg_load']:g} h); generator runs "
                          f"{g['extra_gen_hrs_per_day']:g} h/day more ({g['extra_fuel_gal']:g} gal more over {days} days)"
                          + (f"; {capped['unserved_kwh']:g} kWh of the {days}-day goal unserved ({capped['coverage_pct']:g}% coverage)."
                             if capped["unserved_kwh"] > 0 else "; outage goal still met."))
    else:
        out["summary"] = "Site screen does not reduce the design." if out["max_battery_units"] is not None or out["binding"] else \
            "Site screen incomplete (location and/or wall space not given): no cap applied."
    return out


def get_incentives(req, cfg=None):
    cfg = _cfg(cfg)
    region = resolve_region(cfg, req.get("address"), req.get("zip"), req.get("online", False),
                            req.get("national_baseline", True), req.get("utility_eiaid"))
    return _fin.get_incentives(cfg, region)


def model_financing(design, req, cfg=None):
    cfg = _cfg(cfg)
    region = resolve_region(cfg, req.get("address"), req.get("zip"), req.get("online", False),
                            req.get("national_baseline", True), req.get("utility_eiaid"))
    c = cost_design(cfg, design)
    usable = simulate(cfg, design, build_load(cfg), region, "storm", 1)["usable_kwh"]
    return _fin.model_financing(cfg, region, design, c, usable, req.get("finance_mode", "cash"))
