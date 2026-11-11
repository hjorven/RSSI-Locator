"""Live state: series, status, positions, links, calibration, snapshot."""

from __future__ import annotations

import json
import math
import random

from rssi.geometry import distance_to_rssi
from rssi.locator import CONFLICT, OK, SINGLE, STALE, TOO_FAR, UNCERTAIN, Locator, device_key
from rssi.settings import Settings


def feed(loc, target, nodes=None, kind="ble", key="AA:00", t0=1000.0, steps=15, noise=0.0, seed=1):
    """Simulate `steps` seconds of readings of one device at every node."""
    rng = random.Random(seed)
    positions = nodes or loc.node_positions()
    rssi_1m, n = loc.settings.model(kind)
    t = t0
    for _ in range(steps):
        for node, pos in positions.items():
            rssi = distance_to_rssi(math.dist(target, pos), rssi_1m, n) + rng.gauss(0, noise)
            entry = {"mac": key, "rssi": rssi} if kind == "ble" else {"bssid": key, "rssi": rssi}
            loc.ingest(node, **{kind: [entry]}, now=t)
        t += 1.0
        loc.recompute(t)
    return t


def two_nodes(d=2.0):
    s = Settings()
    s.update({"nodes": {"A": [0, 0], "B": [d, 0]}})
    return Locator(s)


def device(loc, t, key="ble:AA:00"):
    return next(d for d in loc.snapshot(t)["devices"] if d["key"] == key)


def test_device_key():
    assert device_key("ble", {"mac": "aa:bb"}) == "ble:AA:BB"
    assert device_key("wifi", {"bssid": "11:22", "ssid": "x"}) == "wifi:11:22"
    assert device_key("wifi", {"ssid": "Guest"}) == "wifi:Guest"
    assert device_key("ble", {}) == ""


def test_ingest_none_means_not_scanned():
    loc = two_nodes()
    loc.ingest("A", ble=[{"mac": "AA", "rssi": -60}], now=0)
    loc.ingest("A", ble=None, wifi=[], now=1)
    assert loc.nodes["A"].ble == 1 and loc.nodes["A"].wifi == 0
    assert loc.devices["ble:AA"].sources["A"].filter.count == 1
    loc.ingest("A", ble=[], now=2)
    assert loc.nodes["A"].ble == 0


def test_ingest_rejects_garbage():
    loc = two_nodes()
    n = loc.ingest("A", ble=[{"mac": "AA", "rssi": 5}, {"mac": "BB", "rssi": "x"}, {"mac": "", "rssi": -50}], now=0)
    assert n == 0 and not loc.devices


def test_two_node_position():
    loc = two_nodes()
    t = feed(loc, (1.3, 1.5))
    d = device(loc, t)
    assert d["status"] == OK, d
    assert abs(d["x"] - 1.3) < 0.05 and abs(d["y"] - 1.5) < 0.05
    assert d["mirrored"]
    assert d["a"] >= d["b"] > 0


def test_room_side_mirrors():
    loc = two_nodes()
    loc.settings.update({"room_side": -1})
    t = feed(loc, (1.3, 1.5))
    assert device(loc, t)["y"] < -1.4


def test_three_nodes_without_mirror():
    s = Settings()
    s.update({"nodes": {"A": [0, 0], "B": [4, 0], "C": [2, 3.5]}})
    loc = Locator(s)
    t = feed(loc, (2.5, -1.0), noise=1.0)
    d = device(loc, t)
    assert d["status"] == OK and not d["mirrored"]
    assert math.dist((d["x"], d["y"]), (2.5, -1.0)) < 0.6


def test_single_node_gives_no_position():
    loc = two_nodes()
    loc.ingest("A", ble=[{"mac": "AA:00", "rssi": -60}], now=0)
    loc.recompute(0.5)
    d = device(loc, 0.5)
    assert d["status"] == SINGLE and d["x"] is None and not d["ok"]


def test_contradicting_readings():
    loc = two_nodes(1.0)
    # A says 4 m, B says 0.5 m, nodes only 1 m apart.
    t = 0.0
    for _ in range(10):
        loc.ingest("A", ble=[{"mac": "AA:00", "rssi": distance_to_rssi(4.0, -59, 2.5)}], now=t)
        loc.ingest("B", ble=[{"mac": "AA:00", "rssi": distance_to_rssi(0.5, -59, 2.5)}], now=t)
        t += 1
        loc.recompute(t)
    assert device(loc, t)["status"] == CONFLICT


def test_too_far_is_left_out():
    loc = two_nodes()
    loc.settings.update({"max_distance": 5})
    t = feed(loc, (1.0, 9.0))
    assert device(loc, t)["status"] == TOO_FAR


def test_near_the_node_line_is_uncertain():
    # Just off the line between two nodes the cross direction is barely known.
    loc = two_nodes()
    t = feed(loc, (1.0, 0.05))
    d = device(loc, t)
    assert d["status"] == UNCERTAIN and not d["ok"]
    assert abs(d["angle"]) > 1.4  # long axis across the node line


def test_stale_then_dropped():
    loc = two_nodes()
    t = feed(loc, (1.0, 1.0))
    later = t + loc.settings.stale_after + 1
    loc.recompute(later)
    assert device(loc, later)["status"] == STALE
    loc.recompute(t + loc.settings.drop_after + 1)
    assert not loc.devices and loc.dropped == 1


def test_stale_source_is_ignored():
    s = Settings()
    s.update({"nodes": {"A": [0, 0], "B": [2, 0], "C": [1, 2]}})
    loc = Locator(s)
    t = feed(loc, (1.0, 1.0))
    assert not device(loc, t)["mirrored"]
    # C goes quiet, A and B keep sending.
    t = feed(loc, (1.0, 1.0), nodes={"A": (0, 0), "B": (2, 0)}, t0=t, steps=int(s.stale_after) + 2)
    assert device(loc, t)["mirrored"]


def test_uncertainty_grows_with_noise():
    calm, noisy = two_nodes(), two_nodes()
    t1 = feed(calm, (1.0, 1.5), noise=0.5, steps=20)
    t2 = feed(noisy, (1.0, 1.5), noise=6.0, steps=20)
    assert device(noisy, t2)["a"] > device(calm, t1)["a"]


def test_auto_layout_for_unconfigured_nodes():
    loc = Locator(Settings(node_distance=3.0))
    for node in ("B", "A", "C"):
        loc.ingest(node, wifi=[], now=0)
    pos = loc.node_positions()
    assert pos["A"] == (0.0, 0.0) and pos["B"] == (3.0, 0.0)
    assert pos["C"][1] > 2.0


def test_configured_position_wins_and_shows_offline():
    s = Settings()
    s.update({"nodes": {"A": [1, 1], "Z": [5, 5]}})
    loc = Locator(s)
    loc.ingest("A", wifi=[], now=100)
    nodes = {n["id"]: n for n in loc.snapshot(101)["nodes"]}
    assert (nodes["A"]["x"], nodes["A"]["y"]) == (1, 1) and nodes["A"]["online"]
    assert nodes["Z"]["configured"] and not nodes["Z"]["online"] and nodes["Z"]["age"] is None


def test_silent_unconfigured_node_leaves_layout():
    loc = two_nodes()
    loc.ingest("A", wifi=[], now=0)
    loc.ingest("SIM", wifi=[], now=0)
    loc.expire(loc.settings.drop_after + 1)
    assert "SIM" not in loc.nodes and "A" in loc.nodes
    assert set(loc.node_positions()) == {"A", "B"}


def test_node_link_is_not_a_device():
    loc = two_nodes(2.0)
    rssi = distance_to_rssi(2.0, -59, 2.5)
    for t in range(5):
        loc.ingest("B", ble=[{"mac": "PICO", "rssi": rssi, "node_link": "A"}], now=t)
    assert not loc.devices
    links = loc.link_estimates(5)
    assert len(links) == 1
    link = links[0]
    assert link["observer"] == "B" and link["target"] == "A"
    assert abs(link["measured"] - 2.0) < 0.01 and link["configured"] == 2.0


def test_own_beacon_is_ignored():
    loc = two_nodes()
    loc.ingest("A", ble=[{"mac": "X", "rssi": -40, "node_link": "A"}], now=0)
    assert not loc.links and not loc.devices


def test_calibration():
    loc = two_nodes()
    loc.ingest("A", ble=[{"mac": "AA:00", "rssi": -66}], now=0)
    assert loc.calibrate("ble:AA:00", "A", 1.0) == {"rssi_1m_ble": -66.0}
    loc.ingest("A", wifi=[{"bssid": "W", "rssi": -60}], now=0)
    loc.calibrate("wifi:W", "A", 10.0)
    assert loc.settings.rssi_1m_wifi == -30.0


def test_calibration_unknown_device():
    loc = two_nodes()
    try:
        loc.calibrate("ble:NOPE", "A", 1.0)
    except KeyError:
        return
    raise AssertionError("expected KeyError")


def test_rssi_window_is_applied():
    loc = two_nodes()
    for t in range(10):
        loc.ingest("A", ble=[{"mac": "AA", "rssi": -60 - t}], now=t)
    loc.settings.update({"rssi_window": 3})
    loc.apply_window()
    assert loc.devices["ble:AA"].sources["A"].filter.values == [-67.0, -68.0, -69.0]


def test_aliases_and_hidden_in_snapshot():
    loc = two_nodes()
    loc.ingest("A", ble=[{"mac": "AA:00", "rssi": -60, "name": "Tag"}], now=0)
    loc.ingest("A", ble=[{"mac": "BB:00", "rssi": -60}], now=0)
    assert {d["label"] for d in loc.snapshot(0)["devices"]} == {"Tag", "BB:00"}
    loc.settings.update({"aliases": {"ble:AA:00": "Keys"}, "hidden": ["ble:BB:00"]})
    devs = {d["key"]: d for d in loc.snapshot(0)["devices"]}
    assert devs["ble:AA:00"]["label"] == "Keys" and devs["ble:AA:00"]["name"] == "Tag"
    assert devs["ble:BB:00"]["hidden"] and not devs["ble:AA:00"]["hidden"]


def test_snapshot_is_json_without_nan():
    loc = two_nodes()
    feed(loc, (1.0, 0.0), noise=4.0)
    loc.ingest("A", ble=[{"mac": "SINGLE", "rssi": -70}], now=1014)
    json.dumps(loc.snapshot(1015), allow_nan=False)


def test_snapshot_lists_placed_devices_first():
    loc = two_nodes()
    t = feed(loc, (1.0, 1.0))
    loc.ingest("A", ble=[{"mac": "SINGLE", "rssi": -40}], now=t)
    loc.recompute(t)
    assert loc.snapshot(t)["devices"][0]["key"] == "ble:AA:00"


def test_reset_keeps_settings():
    loc = two_nodes()
    feed(loc, (1.0, 1.0))
    loc.reset()
    assert not loc.devices and not loc.raw and not loc.nodes
    assert loc.settings.nodes == {"A": [0.0, 0.0], "B": [2.0, 0.0]}


def test_raw_csv():
    loc = two_nodes()
    loc.ingest("A", ble=[{"mac": "AA", "rssi": -61}], wifi=[{"bssid": "W", "rssi": -70}], now=12.5)
    lines = loc.raw_csv().strip().splitlines()
    assert lines == ["ts,node,kind,key,rssi", "12.50,A,ble,ble:AA,-61", "12.50,A,wifi,wifi:W,-70"]


def test_kalman_smooths_noise():
    loc = two_nodes(3.0)
    t = feed(loc, (1.5, 2.0), noise=4.0, steps=60, seed=9)
    d = device(loc, t)
    assert d["status"] == OK
    assert math.dist((d["x"], d["y"]), (1.5, 2.0)) < 0.8
