"""Site-constraints screen: optional, customer-reported inputs that cap the battery count.

max_battery_units = min(code cap for the install location, fit cap from the measured wall, budget cap,
explicit max_battery_units override). Code caps follow the MA DFS/DPL ESS guidance for one- and two-family
dwellings (mirrors 2020 NFPA 855 ch.15 and IRC R328): <=20 kWh per unit; aggregate <=40 kWh indoors
(basement/utility/storage), <=80 kWh in garages, accessory structures/enclosures, exterior walls or outdoors.

Every screen value is customer-reported and must be verified before close. Nothing here changes a design
unless at least one screen field is present (see `active`).
"""
import math

SCREEN_FIELDS = ("tenure", "building_type", "install_location", "location_heated", "available_area",
                 "wall_dimensions", "door_window_clearance_in", "budget_usd", "max_battery_units", "spacing_mode")
DEFAULT_INDOOR = "eg4-wallmount-powerpro-14.3"
ALL_WEATHER = "eg4-wallmount-allweather-14.3"

_LOC = {"indoor_basement": "indoor", "indoor_basement/utility": "indoor", "indoor": "indoor", "basement": "indoor",
        "utility": "indoor", "indoor_utility": "indoor", "indoor_basement_utility": "indoor",
        "garage": "garage", "attached_garage": "garage", "detached_garage": "garage",
        "outdoor": "outdoor", "exterior_wall": "outdoor", "outdoor_pad": "outdoor", "outside": "outdoor",
        "enclosure": "enclosure", "shed": "enclosure", "accessory_structure": "enclosure",
        "unknown": "unknown", "": "unknown", None: "unknown"}
_TENURE = {"own": "owner", "owner": "owner", "rent": "renter", "renter": "renter", "tenant": "renter",
           "condo": "condo", "hoa": "condo", "condo_hoa": "condo", "own_condo": "condo", "own_hoa": "condo",
           "trust": "trust_llc", "llc": "trust_llc", "trust_llc": "trust_llc", "own_trust_llc": "trust_llc",
           "unknown": "unknown", "": "unknown", None: "unknown"}
_BUILDING = {"single_family", "two_family", "condo_townhouse", "multi_unit", "other", "unknown"}


def active(req):
    return any(req.get(k) not in (None, "", {}) for k in SCREEN_FIELDS)


def _num(x):
    try:
        v = float(x)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def normalize(req):
    """Normalized screen inputs plus the label every field carries."""
    area = dict(req.get("available_area") or req.get("wall_dimensions") or {})
    loc_raw = req.get("install_location")
    loc = _LOC.get(str(loc_raw).strip().lower() if loc_raw is not None else None, "unknown")
    ten_raw = req.get("tenure")
    ten = _TENURE.get(str(ten_raw).strip().lower() if ten_raw is not None else None, "unknown")
    bt = str(req.get("building_type") or "unknown").strip().lower()
    if bt in ("condo", "townhouse"):
        bt = "condo_townhouse"
    bt = bt if bt in _BUILDING else "other"
    heated = req.get("location_heated")
    if heated is None:
        heated = {"indoor": True, "outdoor": False, "enclosure": False}.get(loc)  # garage/unknown: not assumed
    mbu = req.get("max_battery_units")
    return {
        "tenure": ten, "building_type": bt, "install_location": loc, "location_heated": heated,
        "available_area": {"wall_width_in": _num(area.get("wall_width_in")), "wall_height_in": _num(area.get("wall_height_in")),
                           "depth_in_front_in": _num(area.get("depth_in_front_in") or area.get("depth_in"))},
        "door_window_clearance_in": _num(req.get("door_window_clearance_in")),
        "budget_usd": _num(req.get("budget_usd")),
        "max_battery_units": int(mbu) if isinstance(mbu, (int, float)) and mbu >= 0 else None,
        "spacing_mode": "manufacturer" if req.get("spacing_mode") == "manufacturer" else "conservative",
    }


def choose_battery(req, scr):
    """Default to the all-weather battery for outdoor, enclosure or unheated installs, unless the caller chose one."""
    if req.get("battery") or req.get("battery_brand"):
        return None, None
    if scr["install_location"] in ("outdoor", "enclosure") or scr["location_heated"] is False:
        return ALL_WEATHER, f"{scr['install_location']} / unheated location: all-weather (IP65, self-heating) battery by default"
    if scr["install_location"] == "garage" and scr["location_heated"] is None:
        return ALL_WEATHER, "garage, heat not confirmed: all-weather (self-heating) battery by default; indoor unit won't charge below 32F"
    return None, None


def _s(cfg, base, k):
    n = cfg.raw(f"{base}/siting/{k}")
    return n.get("value") if isinstance(n, dict) else None


def code_cap(cfg, scr, unit_kwh):
    loc = scr["install_location"]
    if loc == "unknown" or not unit_kwh:
        return None, "install location unknown: code cap not applied"
    per = cfg.val("policy/siting/max_kwh_per_unit")
    if unit_kwh > per:
        return 0, f"unit {unit_kwh} kWh exceeds {per} kWh per-unit limit"
    agg = cfg.val(f"policy/siting/aggregate_kwh/{loc}")
    n = int(math.floor(agg / unit_kwh + 1e-9))
    return n, f"{loc}: aggregate <= {agg:g} kWh -> {n} x {unit_kwh:g} kWh = {n * unit_kwh:g} kWh"


def wall_width_needed(n, bat_w, bat_gap, inv_w, inv_gap, between):
    """One row on one wall: inverter (with its side gaps) then n batteries (gap at the outer end)."""
    if n <= 0:
        return 0.0
    return inv_gap + inv_w + max(inv_gap, bat_gap) + n * bat_w + (n - 1) * between + bat_gap


def fit_cap(cfg, scr, battery_id, inverter_id):
    a = scr["available_area"]
    if not a["wall_width_in"]:
        return None, "wall width not given: fit cap not applied", None
    assumed = []
    bb = f"catalog/batteries/{battery_id}" if battery_id else None
    if not bb or not _s(cfg, bb, "w_in"):
        assumed.append(f"{battery_id or 'integrated battery'} footprint not in catalog/published: fit uses the EG4 All-Weather footprint as a placeholder (verify)")
        bb = f"catalog/batteries/{ALL_WEATHER}"
    ib = f"catalog/inverters/{inverter_id}"
    if not _s(cfg, ib, "w_in"):
        assumed.append(f"{inverter_id} footprint not in catalog: fit uses the Sol-Ark 15K-2P-N footprint (verify)")
        ib = "catalog/inverters/solark-15k-2p-n"
    bw, bh = _s(cfg, bb, "w_in"), _s(cfg, bb, "h_in")
    outdoor = scr["install_location"] in ("outdoor", "enclosure")
    gap = (_s(cfg, bb, "side_clearance_outdoor_in") if outdoor else None) or _s(cfg, bb, "side_clearance_in")
    iw, ih = _s(cfg, ib, "w_in"), _s(cfg, ib, "h_in")
    igap, ivert = _s(cfg, ib, "side_clearance_in") or 2, _s(cfg, ib, "vertical_clearance_in") or 6
    sep = cfg.val("policy/siting/unit_separation_in")
    between = gap if scr["spacing_mode"] == "manufacturer" else max(sep, gap)
    reasons = []
    if a["depth_in_front_in"] is not None and a["depth_in_front_in"] < cfg.val("policy/siting/working_space_depth_in"):
        reasons.append(f"clear depth in front {a['depth_in_front_in']:g} in < 36 in NEC 110.26 working space")
    if a["wall_height_in"] is not None and a["wall_height_in"] < max(bh or 0, (ih or 0) + 2 * ivert):
        reasons.append(f"wall height {a['wall_height_in']:g} in < {max(bh or 0, (ih or 0) + 2 * ivert):g} in needed")
    table = {}
    n = 0
    while n < 12:
        need = wall_width_needed(n + 1, bw, gap, iw, igap, between)
        table[n + 1] = round(need, 1)
        if need > a["wall_width_in"]:
            break
        n += 1
    if reasons:
        return 0, "; ".join(reasons + assumed), table
    basis = (f"wall {a['wall_width_in']:g} in fits inverter + {n} battery unit(s) "
             f"({'manufacturer gaps' if between == gap else f'{between:g} in between units (conservative)'})"
             + ("; " + "; ".join(assumed) if assumed else ""))
    return n, basis, table


def budget_cap(rows, budget):
    if not budget:
        return None
    ok = [r["battery_units"] for r in rows if r.get("cost_at_cost") is not None and r["cost_at_cost"] <= budget]
    return max(ok) if ok else 0


def caps(cfg, scr, battery_id, inverter_id, unit_kwh):
    cc, cb = code_cap(cfg, scr, unit_kwh)
    fc, fb, table = fit_cap(cfg, scr, battery_id, inverter_id)
    oc = scr["max_battery_units"]
    vals = {"code": cc, "fit": fc, "override": oc}
    known = {k: v for k, v in vals.items() if v is not None}
    cap = min(known.values()) if known else None
    return {"code_cap": cc, "code_basis": cb, "fit_cap": fc, "fit_basis": fb, "fit_width_needed_in": table,
            "override_cap": oc, "cap_before_budget": cap,
            "binding_before_budget": [k for k, v in known.items() if v == cap] if cap is not None else []}


def flags(cfg, scr, battery_id):
    out = []
    t = scr["tenure"]
    if t in ("renter", "condo") or scr["building_type"] in ("condo_townhouse", "multi_unit"):
        out.append({"id": "consent_required", "level": "flag",
                    "why": "Renter, condo, HOA or multi-unit: written owner/association approval is required before any quote or close"})
    if t == "trust_llc":
        out.append({"id": "signer_authority", "level": "flag", "why": "Trust/LLC: trustee or manager must sign"})
    if t == "unknown":
        out.append({"id": "tenure_unknown", "level": "flag", "why": "Ownership not stated"})
    if scr["install_location"] == "unknown":
        out.append({"id": "location_unknown", "level": "flag", "why": "Install location not stated; code cap not applied"})
    if scr["available_area"]["wall_width_in"] is None:
        out.append({"id": "space_unmeasured", "level": "flag", "why": "No measured wall space; fit cap not applied"})
    d = scr["door_window_clearance_in"]
    lim = cfg.val("policy/siting/door_window_min_in")
    if d is not None and d < lim:
        out.append({"id": "door_window_clearance", "level": "flag",
                    "why": f"{d:g} in to nearest door/window < {lim:g} in (3 ft) required for batteries; move or choose another wall"})
    if scr["install_location"] == "enclosure":
        out.append({"id": "enclosure_rules", "level": "flag",
                    "why": "Enclosure/shed: within 10 ft of the house the facing wall needs garage-level fire protection; sharing a house wall needs interconnected heat detection"})
    if scr["install_location"] == "garage":
        out.append({"id": "vehicle_impact", "level": "flag", "why": "Garage: approved impact barrier if a vehicle can reach the batteries; interconnected heat alarm"})
    if battery_id:
        indoor_only = _s(cfg, f"catalog/batteries/{battery_id}", "indoor_only")
        if indoor_only and (scr["install_location"] in ("outdoor", "enclosure") or scr["location_heated"] is False):
            out.append({"id": "indoor_battery_unheated", "level": "flag",
                        "why": f"{battery_id} is indoor-only and won't charge below 32F; use the all-weather unit"})
    return out


def screen_block(cfg, req, scr, battery_id, battery_reason):
    label = cfg.val("policy/siting/screen_label")
    fl = flags(cfg, scr, battery_id)
    consent = any(f["id"] == "consent_required" for f in fl)
    fields = {k: {"value": scr[k], "basis": label} for k in
              ("tenure", "building_type", "install_location", "location_heated", "available_area",
               "door_window_clearance_in", "budget_usd")}
    steps = []
    if consent:
        steps.append("Get written approval from the property owner (landlord) or condo/HOA association for the battery "
                     "system and its location. Required before any quote or close.")
    if any(f["id"] in ("space_unmeasured", "location_unknown") for f in fl):
        steps.append("Tape-measure the proposed spot (clear wall width and height, depth in front) and send photos with the tape in view.")
    return {"label": label, "fields": fields, "flags": fl, "consent_required": consent,
            "next_steps": steps, "verify_at_close": cfg.val("policy/siting/verify_at_close"),
            "battery_selection": battery_reason, "spacing_mode": scr["spacing_mode"],
            "code_basis": cfg.val("policy/siting/basis")}
