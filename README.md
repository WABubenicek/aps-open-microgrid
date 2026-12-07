# APS Open Microgrid

A free, public, **preliminary** microgrid design engine for any US address: hybrid inverter + LFP battery + generator (with optional solar).

## Modes
- **APS service area** — Massachusetts: Cape Cod, the Islands (incl. Nantucket), and SouthCoast. Designs can be handed off for an APS turnkey quote at **hello@antifragilepower.com** (with explicit opt-in consent only).
- **Nationwide DIY** — anywhere in the US: system design, bill of materials, incentives, and financials so you can procure and install independently with licensed local professionals.

## Contents
- `spec-v0.1.md` — engine specification
- `aps-config.v0.1.json` — public configuration (equipment catalog, prices, assumptions, sources)
- `conflicts.md` — resolved/open data conflicts log
- `engine/` — `aps_engine` Python package and tests

## Quick start
```bash
cd engine
python -m venv .venv && .venv/bin/pip install pytest
.venv/bin/python -m pytest -q tests
```
Solar uses NREL/NLR PVWatts v8 when `NLR_API_KEY` is set in your environment; otherwise a synthetic, low-confidence profile. Never commit keys.

## Important disclaimer
All outputs are **preliminary estimates** and require review by licensed professionals (electrician, engineer, AHJ) before purchase or installation. No warranty; see LICENSE.

## Roadmap
Planned hosted API + MCP server exposing: `design_system`, `get_incentives`, `model_financing`, `explore_tradeoffs`.

## Licenses & trademarks
- Code: Apache-2.0 (`LICENSE`)
- Data/config: CC-BY-4.0 (`DATA-LICENSE`)
- "APS", "Antifragile Power Systems" and "WABD" names and marks are **not** licensed under either license.

## Hosted API + MCP server

A public instance runs on Google Cloud Run: `https://aps-engine-453566584239.us-east1.run.app`

- REST: `POST /v1/design_system`, `/v1/get_incentives`, `/v1/model_financing`, `/v1/explore_tradeoffs`; `GET /health`
- MCP (streamable HTTP): `https://aps-engine-453566584239.us-east1.run.app/mcp` (same four tools)

Every response carries a preliminary / licensed-review disclaimer and a `mode`: `aps_service` inside the APS
service area (handoff hello@antifragilepower.com) or `diy_nationwide` (procure the BOM independently).
Solar uses PVWatts v8 when `NLR_API_KEY` is set (source labelled in `result.solar`), else a synthetic profile.
No requests or personal data are stored. Source: `service/`, `Dockerfile`.

## National baseline (non-MA financials)

Outside the curated MA pack, results use a bundled, free-source national baseline (`engine/aps_engine/baseline.py`):

| Input | Source | Basis |
|---|---|---|
| Utility by ZIP | NREL/OpenEI "U.S. Electric Utility Companies and Rates: Look-up by Zipcode (2023)"; multiple utilities -> largest residential customer count (EIA-861 2024), others listed as alternatives | auto_sourced |
| Residential $/kWh | EIA-861 2024 Sales to Ultimate Customers (revenue/sales); fallback 2023 ZIP table, then state average | auto_sourced |
| Escalation | EIA-861 state CAGR 2019-2024, clamped 1-4%; else 3% | auto_sourced |
| Export policy | `data/state_policy.json` (state table + utility overrides, each with source/date/confidence) | per entry |
| Incentives / DR programs | `data/state_policy.json`; only entitlement-like, unexpired (180 days) items count | per entry |
| Federal | §25D = $0 (ended 2025-12-31); §48E TPO unverified, not counted | verified / unverified |
| URDB default tariff | OpenEI URDB (online, reference only) | auto_sourced |

Every financial result carries `finance.labels` (verified vs auto_sourced). Sol-Ark: the Limitless 12K-2P-LL is preferred when peak <= 10 kW, the goal is met and the generator fits its 14 kW GEN port (15K stays default otherwise; 12K-2P-N is legacy, `prefer_12k`). The announced Sol-Ark S16 battery is opt-in only (`battery_brand: "sol-ark-s16"` or `include_announced: true`) and returns a `battery_comparison` ($/kWh vs the EG4 default, preliminary-spec and UL 9540 April 2027 flags).

Pass `"national_baseline": false` for the legacy resilience-only behaviour. Rebuild data with `tools/build_eia861.py` and `tools/build_zip_utilities.py`.

## Site-constraints screen (optional, engine 0.2.1 / config 0.8.1)

`design_system` accepts optional, **customer-reported** site inputs: `tenure`, `building_type`, `install_location`
(`indoor_basement`/`utility`, `garage`, `outdoor`, `enclosure`, `unknown`), `location_heated`, `available_area`
(`wall_width_in`, `wall_height_in`, `depth_in_front_in`), `door_window_clearance_in`, `budget_usd`, `max_battery_units`,
`spacing_mode`. When any is present the engine caps battery units at
`max_battery_units = min(code cap, fit cap, budget cap, override)`:

- **Code cap** (MA DFS/DPL ESS guidance for 1-2 family dwellings, mirroring NFPA 855 ch.15 and IRC R328): <=20 kWh per unit;
  aggregate <=40 kWh indoors (basement/utility/storage), <=80 kWh in garages, enclosures/accessory structures and outdoors.
- **Fit cap**: inverter plus batteries in one row on the measured wall, using manufacturer footprints and side clearances,
  36 in between battery units by default (`spacing_mode: "manufacturer"` uses the manufacturer gaps), and NEC 110.26
  36 in working depth.
- **Budget cap**: most units whose engine total is within `budget_usd`.

The default battery is the EG4 WallMount All-Weather 14.3 kWh (IP65, self-heating). The indoor PowerPro remains available when a design requests it. The result adds
`constraint` (caps, binding limit, runtime/coverage given up vs the unconstrained design) and `site_screen` (every field
labelled "customer-reported, verify before close", flags, `consent_required` + `next_steps` for renters/condos/HOAs, and
the items to verify at close). Without these inputs the output is unchanged.
