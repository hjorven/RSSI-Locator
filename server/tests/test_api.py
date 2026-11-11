"""HTTP API through the FastAPI TestClient (needs httpx)."""

from __future__ import annotations

import importlib
import os
import tempfile

from fastapi.testclient import TestClient


def make_client(token: str = ""):
    tmp = tempfile.mkdtemp()
    os.environ["SETTINGS_FILE"] = os.path.join(tmp, "settings.json")
    os.environ["RSSI_TOKEN"] = token
    import app as app_module

    app_module = importlib.reload(app_module)
    return TestClient(app_module.app), app_module


def test_ingest_and_state():
    client, mod = make_client()
    with client:
        r = client.post("/ingest", json={"node": "A", "fw": "test", "ble": [{"mac": "aa", "rssi": -60}]})
        assert r.status_code == 200 and r.json() == {"ok": True, "n": 1}
        state = client.get("/api/state").json()
        assert state["nodes"][0]["id"] == "A" and state["nodes"][0]["fw"] == "test"
        assert state["devices"][0]["key"] == "ble:AA"
        assert client.get("/healthz").json()["online"] == 1


def test_ingest_validates():
    client, _ = make_client()
    with client:
        assert client.post("/ingest", json={"node": ""}).status_code == 422
        assert client.post("/ingest", json={"node": "A", "ble": [{"rssi": -60}]}).status_code == 422


def test_ingest_token():
    client, _ = make_client(token="secret")
    with client:
        assert client.post("/ingest", json={"node": "A"}).status_code == 401
        assert client.post("/ingest", json={"node": "A"}, headers={"X-Token": "wrong"}).status_code == 401
        assert client.post("/ingest", json={"node": "A"}, headers={"X-Token": "secret"}).status_code == 200


def test_settings_are_saved():
    client, mod = make_client()
    with client:
        r = client.post("/api/settings", json={"node_distance": 1.7, "nodes": {"A": [0, 0]}})
        assert r.json()["changed"] == ["node_distance", "nodes"]
        with open(os.environ["SETTINGS_FILE"], encoding="utf-8") as fh:
            assert '"node_distance": 1.7' in fh.read()


def test_calibrate_and_reset():
    client, _ = make_client()
    with client:
        client.post("/ingest", json={"node": "A", "ble": [{"mac": "aa", "rssi": -64}]})
        r = client.post("/api/calibrate", json={"key": "ble:AA", "node": "A", "distance": 1.0})
        assert r.json()["settings"] == {"rssi_1m_ble": -64.0}
        assert client.post("/api/calibrate", json={"key": "ble:ZZ", "node": "A", "distance": 1}).status_code == 404
        assert client.post("/api/reset").json() == {"ok": True}
        assert client.get("/api/state").json()["devices"] == []


def test_raw_csv():
    client, _ = make_client()
    with client:
        client.post("/ingest", json={"node": "A", "wifi": [{"bssid": "w", "rssi": -70}]})
        r = client.get("/api/raw.csv")
        assert r.headers["content-type"].startswith("text/csv")
        assert r.text.splitlines()[1].endswith(",A,wifi,wifi:W,-70")


def test_websocket_sends_state_immediately():
    client, _ = make_client()
    with client:
        client.post("/ingest", json={"node": "A", "ble": [{"mac": "aa", "rssi": -60}]})
        with client.websocket_connect("/ws") as ws:
            data = ws.receive_json()
            assert {"nodes", "devices", "settings", "links"} <= set(data)
            assert ws.receive_json()["devices"][0]["key"] == "ble:AA"


def test_index_page():
    client, _ = make_client()
    with client:
        r = client.get("/")
        assert r.status_code == 200 and "RSSI-Locator" in r.text
