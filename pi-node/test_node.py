"""Tests of the Linux node (scan parser, BLE window, payload).

    pytest pi-node
    python3 pi-node/test_node.py      # without pytest
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from node import BEACON_COMPANY, BleWindow, build_payload, parse_iw_scan  # noqa: E402

SCAN = """BSS aa:bb:cc:dd:ee:01(on wlan0)
\tlast seen: 120 ms ago
\tfreq: 2412
\tsignal: -45.00 dBm
\tSSID: HOME
BSS AA:BB:CC:DD:EE:02(on wlan0)
\tfreq: 5180
\tsignal: -72.40 dBm
\tSSID: GUEST
BSS aa:bb:cc:dd:ee:03(on wlan0)
\tfreq: 2437
\tsignal: -60.00 dBm
BSS aa:bb:cc:dd:ee:04(on wlan0)
\tsignal: -96.00 dBm
\tSSID: Too far
BSS aa:bb:cc:dd:ee:05(on wlan0)
\tSSID: No signal line
"""


def test_parse_iw_scan():
    assert parse_iw_scan(SCAN) == [
        {"ssid": "HOME", "bssid": "AA:BB:CC:DD:EE:01", "rssi": -45},
        {"ssid": "GUEST", "bssid": "AA:BB:CC:DD:EE:02", "rssi": -72},
        {"ssid": "", "bssid": "AA:BB:CC:DD:EE:03", "rssi": -60},
    ]


def test_parse_iw_scan_ignores_lines_before_first_bss():
    assert parse_iw_scan("\tsignal: -10.00 dBm\n\tSSID: x\n") == []


def test_parse_iw_scan_takes_first_ssid_only():
    text = "BSS 00:11:22:33:44:55(on wlan0)\n\tsignal: -50.00 dBm\n\tSSID: first\n\t\tSSID: mesh\n"
    assert parse_iw_scan(text)[0]["ssid"] == "first"


def test_ble_window_averages_and_resets():
    w = BleWindow()
    w.add("aa:bb", -60, None, {})
    w.add("aa:bb", -70, "tag", {})
    w.add("cc:dd", -99, "far", {})
    w.add("ee:ff", None, None, None)
    assert w.take() == [{"mac": "AA:BB", "rssi": -65, "name": "tag"}]
    assert w.take() == []


def test_ble_window_detects_node_beacon():
    w = BleWindow()
    w.add("11:22", -55, "RSSI-Node-A", {BEACON_COMPANY: b"A"})
    w.add("33:44", -55, None, {0x004C: b"\x02\x15"})
    out = {e["mac"]: e for e in w.take()}
    assert out["11:22"]["node_link"] == "A"
    assert "node_link" not in out["33:44"]


def test_beacon_company_matches_firmware_bytes():
    assert BEACON_COMPANY.to_bytes(2, "little") == b"LS"


def test_build_payload_leaves_out_unscanned():
    assert build_payload("B") == {"node": "B", "fw": build_payload("B")["fw"]}
    p = build_payload("B", ble=[], wifi=None)
    assert p["ble"] == [] and "wifi" not in p
    p = build_payload("B", wifi=[{"bssid": "X", "rssi": -1}])
    assert "ble" not in p and p["wifi"][0]["bssid"] == "X"


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for test in tests:
        try:
            test()
            print("ok   ", test.__name__)
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print("FAIL ", test.__name__, repr(exc))
    print("%d tests, %d failed" % (len(tests), failed))
    sys.exit(1 if failed else 0)
