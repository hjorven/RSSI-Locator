"""Firmware logic under CPython, with stubs for the MicroPython modules.

Covers parsing, aggregation and the request format; the radio itself can
only be tested on the board.

    pytest firmware/tests
"""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_firmware():
    stubs = {
        "network": types.SimpleNamespace(STA_IF=0, WLAN=None, hostname=lambda name: None),
        "micropython": types.SimpleNamespace(const=lambda v: v),
        "config": types.SimpleNamespace(
            NODE_ID="A", WLAN_SSID="x", WLAN_PASSWORD="y", SERVER_HOST="10.0.0.2", API_TOKEN="tok"),
    }
    for name, mod in stubs.items():
        sys.modules[name] = mod
    spec = importlib.util.spec_from_file_location("rssi_firmware", ROOT / "node" / "main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fw = load_firmware()


def adv(*records):
    out = b""
    for typ, data in records:
        out += bytes([len(data) + 1, typ]) + data
    return out


def test_parse_adv_name_and_link():
    payload = adv((0x01, b"\x06"), (0xFF, b"LSB"), (0x09, b"RSSI-Node-B"))
    assert fw.parse_adv(payload) == ("RSSI-Node-B", "B")


def test_parse_adv_foreign_manufacturer_is_no_link():
    payload = adv((0xFF, b"\x4c\x00\x02\x15"), (0x08, b"tag"))
    assert fw.parse_adv(payload) == ("tag", None)


def test_parse_adv_truncated_does_not_crash():
    assert fw.parse_adv(b"\x05\x09ab") == ("ab", None)
    assert fw.parse_adv(b"\x00\x09") == (None, None)
    assert fw.parse_adv(b"") == (None, None)


def test_own_beacon_round_trip():
    name, link = fw.parse_adv(fw.beacon_payload())
    assert name == "RSSI-Node-A" and link == "A"
    assert len(fw.beacon_payload()) <= 31  # legacy advertising limit


def test_record_averages_and_keeps_name():
    fw.ble_seen.clear()
    fw.record("AA", -60, adv((0x09, b"tag")))
    fw.record("AA", -70, b"")
    fw.record("BB", -99, b"")  # below the floor
    assert fw.ble_results() == [{"mac": "AA", "rssi": -65, "name": "tag"}]


def test_record_marks_node_link():
    fw.ble_seen.clear()
    fw.record("CC", -50, fw.beacon_payload())
    assert fw.ble_results() == [{"mac": "CC", "rssi": -50, "name": "RSSI-Node-A", "node_link": "A"}]


def test_ap_entry_tuple_and_dict():
    assert fw.ap_entry((b"Home", b"\xaa\xbb\xcc\xdd\xee\xff", 3, -43, 7, 4)) == ("Home", "AA:BB:CC:DD:EE:FF", -43)
    assert fw.ap_entry({"ssid": "Guest", "bssid": "aa:bb", "signal": -70}) == ("Guest", "AA:BB", -70)


def test_http_request_format():
    raw = fw.http_request(b'{"node": "A"}')
    head, body = raw.split(b"\r\n\r\n", 1)
    lines = head.decode().split("\r\n")
    assert lines[0] == "POST /ingest HTTP/1.1"
    assert "Host: 10.0.0.2:8099" in lines
    assert "X-Token: tok" in lines
    assert "Content-Length: 13" in lines
    assert json.loads(body) == {"node": "A"}


def test_report_leaves_out_unscanned_lists():
    sent = []
    fw.post, original = sent.append, fw.post
    try:
        fw.report(ble_list=[])
        fw.report(wifi_list=[{"bssid": "X", "rssi": -50}])
        fw.report()
    finally:
        fw.post = original
    assert sent[0] == {"node": "A", "fw": fw.FW_VERSION, "ble": []}
    assert "ble" not in sent[1] and sent[1]["wifi"][0]["bssid"] == "X"
    assert set(sent[2]) == {"node", "fw"}
