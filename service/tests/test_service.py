import os, sys
sys.path[:0] = [os.path.join(os.path.dirname(__file__), ".."), os.path.join(os.path.dirname(__file__), "..", "..", "engine")]
os.environ["APS_ONLINE"] = "0"
from fastapi.testclient import TestClient
import app as svc

import pytest
from contextlib import nullcontext
_C = None

def client():
    # MCP session manager can only start once per process: share one started client
    global _C
    if _C is None:
        _C = TestClient(svc.app); _C.__enter__()
    return nullcontext(_C)

def test_health():
    with client() as c:
        assert c.get("/health").json()["ok"]

def test_design_modes():
    with client() as c:
        a = c.post("/v1/design_system", json={"address": "10234 Main St, Brewster, MA 02631"}).json()
        assert a["mode"] == "aps_service" and a["handoff_email"] == "hello@antifragilepower.com" and "PRELIMINARY" in a["disclaimer"]
        b = c.post("/v1/design_system", json={"address": "1 Congress Ave, Austin, TX 78701"}).json()
        assert b["mode"] == "diy_nationwide" and b["handoff_email"] is None
        assert a["result"]["solar"]["confidence"] == "low"  # offline -> synthetic labelled

def test_mcp_lists_tools():
    with client() as c:
        h = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
        r = c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
        names = {t["name"] for t in r.json()["result"]["tools"]}
        assert names == {"design_system", "get_incentives", "model_financing", "explore_tradeoffs"}

def test_private_config_not_loaded():
    assert svc.CFG.private == {}

def test_rate_limit(monkeypatch):
    monkeypatch.setattr(svc, "RATE_PER_MIN", 2)
    with client() as c:
        codes = [c.post("/v1/get_incentives", json={}, headers={"x-forwarded-for": "2001:db8::%d" % i}).status_code for i in range(4)]
    assert codes[-1] == 429  # same /64 shares a bucket

def test_design_without_screen_fields_unchanged_shape():
    with client() as c:
        a = c.post("/v1/design_system", json={"zip": "02631"}).json()["result"]
        assert "site_screen" not in a and "constraint" not in a

def test_design_with_screen_fields_rest():
    with client() as c:
        body = {"zip": "02657", "kwh_day": 15, "tenure": "rent", "install_location": "indoor_basement",
                "available_area": {"wall_width_in": 84, "wall_height_in": 96, "depth_in_front_in": 48}}
        r = c.post("/v1/design_system", json=body).json()["result"]
        assert r["site_screen"]["consent_required"] and r["constraint"]["max_battery_units"] == 1
        assert r["design"]["battery_units"] == 1

def test_mcp_design_with_screen_fields():
    with client() as c:
        h = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
        r = c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "design_system", "arguments": {"request": {"zip": "02631", "install_location": "outdoor", "tenure": "condo"}}}})
        res = r.json()["result"]
        assert not res.get("isError")
        import json as _j
        body = res.get("structuredContent") or _j.loads(res["content"][0]["text"])
        assert body["result"]["design"]["battery"] == "eg4-wallmount-allweather-14.3"
        assert body["result"]["site_screen"]["consent_required"] is True

def test_cors_allows_firebase_preview_channel():
    with client() as c:
        o = "https://antifragile-power--space-screen-ab12cd34.web.app"
        r = c.options("/v1/design_system", headers={"origin": o, "access-control-request-method": "POST"})
        assert r.headers.get("access-control-allow-origin") == o
        bad = c.options("/v1/design_system", headers={"origin": "https://evil.web.app", "access-control-request-method": "POST"})
        assert bad.headers.get("access-control-allow-origin") is None
