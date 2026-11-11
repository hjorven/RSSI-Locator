"""RSSI-Locator node for Linux, tested on the Raspberry Pi 4 B.

Speaks the same /ingest format as the Pico firmware. BLE comes from `bleak`
(scanner kept open, every advertisement in a window is averaged), Wi-Fi from
`iw dev <iface> scan`, which reports real dBm values and needs CAP_NET_ADMIN.

One cycle: BLE window -> post BLE; every --wifi-every cycles also scan Wi-Fi
and post it on its own. Lists that were not scanned are left out, so the
server never counts a reading twice. Beacons of Pico nodes (manufacturer data
starting with "LS") are reported as `node_link`, which lets the server measure
the node spacing.

The Pi is on Ethernet and only uses wlan0 for measuring, so no Wi-Fi
credentials are needed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Dict, List, Optional, Tuple

FW_VERSION = "pi-2.0.0"
RSSI_FLOOR = -95
#: Company ID of the node beacon as bleak reports it: bytes "LS", little-endian.
BEACON_COMPANY = 0x534C

_BSS_RE = re.compile(r"^BSS ([0-9a-fA-F:]{17})")
_SIGNAL_RE = re.compile(r"^\s*signal:\s*(-?\d+(?:\.\d+)?)\s*dBm")
_SSID_RE = re.compile(r"^\s*SSID:\s*(.*)$")
_FLAGS_RE = re.compile(r"<([^>]*)>")


def log(msg: str) -> None:
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


# ---------------------------------------------------------------------------
# Wi-Fi
# ---------------------------------------------------------------------------


def parse_iw_scan(text: str) -> List[dict]:
    """Turn `iw dev wlan0 scan` output into Wi-Fi entries.

    A block starts with `BSS <mac>(on wlan0)`, followed by lines such as
    `signal: -45.00 dBm` and `SSID: Name`. Hidden networks have an empty SSID
    and are kept, the server keys them by BSSID.
    """
    out: List[dict] = []
    bssid: Optional[str] = None
    rssi: Optional[float] = None
    ssid = ""

    def flush() -> None:
        if bssid and rssi is not None and rssi >= RSSI_FLOOR:
            out.append({"ssid": ssid, "bssid": bssid.upper(), "rssi": int(round(rssi))})

    for line in text.splitlines():
        match = _BSS_RE.match(line)
        if match:
            flush()
            bssid, rssi, ssid = match.group(1), None, ""
            continue
        if bssid is None:
            continue
        match = _SIGNAL_RE.match(line)
        if match and rssi is None:
            rssi = float(match.group(1))
            continue
        match = _SSID_RE.match(line)
        if match and not ssid:
            ssid = match.group(1).strip()
    flush()
    return out


def run(cmd: List[str], timeout: float) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return 127, "", "%s not found" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "timed out after %.0f s" % timeout
    return proc.returncode, proc.stdout, proc.stderr


def iface_is_up(iface: str) -> bool:
    code, out, _ = run(["ip", "-o", "link", "show", iface], 5.0)
    match = _FLAGS_RE.search(out) if code == 0 else None
    return bool(match and "UP" in match.group(1).split(","))


def set_iface(iface: str, up: bool) -> bool:
    code, _, err = run(["ip", "link", "set", iface, "up" if up else "down"], 10.0)
    if code != 0:
        log("cannot set %s %s: %s" % (iface, "up" if up else "down", err.strip()))
    return code == 0


def scan_wifi(iface: str) -> Optional[List[dict]]:
    code, out, err = run(["iw", "dev", iface, "scan"], 20.0)
    if code != 0:
        log("Wi-Fi scan failed: %s" % (err.strip() or "unknown error"))
        return None
    return parse_iw_scan(out)


# ---------------------------------------------------------------------------
# BLE
# ---------------------------------------------------------------------------


class BleWindow:
    """Collects advertisements between two `take()` calls."""

    def __init__(self) -> None:
        self.seen: Dict[str, list] = {}

    def add(self, mac: str, rssi: Optional[float], name: Optional[str], manufacturer: Optional[dict]) -> None:
        if rssi is None or rssi < RSSI_FLOOR:
            return
        link = None
        data = (manufacturer or {}).get(BEACON_COMPANY)
        if data:
            link = bytes(data).decode("utf-8", "replace").strip() or None
        entry = self.seen.get(mac)
        if entry is None:
            self.seen[mac] = [float(rssi), 1, name or "", link]
        else:
            entry[0] += rssi
            entry[1] += 1
            if name and not entry[2]:
                entry[2] = name
            if link and not entry[3]:
                entry[3] = link

    def take(self) -> List[dict]:
        out = []
        for mac, (total, count, name, link) in self.seen.items():
            entry = {"mac": mac.upper(), "rssi": int(round(total / count))}
            if name:
                entry["name"] = name.strip()
            if link:
                entry["node_link"] = link
            out.append(entry)
        self.seen = {}
        return out


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


def build_payload(node: str, ble: Optional[list] = None, wifi: Optional[list] = None) -> dict:
    payload = {"node": node, "fw": FW_VERSION}
    if ble is not None:
        payload["ble"] = ble
    if wifi is not None:
        payload["wifi"] = wifi
    return payload


def post_json(url: str, payload: dict, token: str = "", timeout: float = 4.0) -> bool:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Token"] = token
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except urllib.error.HTTPError as exc:
        log("server refused: HTTP %d" % exc.code)
    except (urllib.error.URLError, OSError) as exc:
        log("send failed: %s" % exc)
    return False


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------


async def main_loop(args: argparse.Namespace, stop: asyncio.Event) -> int:
    window = BleWindow()
    scanner = None
    if args.ble_window > 0:
        try:
            from bleak import BleakScanner

            def on_adv(device, adv) -> None:
                window.add(device.address, adv.rssi, adv.local_name, adv.manufacturer_data)

            scanner = BleakScanner(detection_callback=on_adv)
            await scanner.start()
        except ImportError:
            log("BLE off: bleak missing (pi-node/install.sh installs it)")
        except Exception as exc:  # adapter missing, busy, no permission
            log("BLE off: %s" % exc)
            scanner = None

    post = lambda payload: asyncio.to_thread(post_json, args.url, payload, args.token)  # noqa: E731
    cycle = fails = 0
    try:
        while not stop.is_set():
            cycle += 1
            if scanner is not None:
                with_timeout = asyncio.wait_for(stop.wait(), timeout=args.ble_window)
                try:
                    await with_timeout
                except asyncio.TimeoutError:
                    pass
                found = window.take()
                ok = await post(build_payload(args.node, ble=found))
            else:
                found = []
                ok = await post(build_payload(args.node))
            if cycle % max(1, args.wifi_every) == 0:
                aps = await asyncio.to_thread(scan_wifi, args.iface)
                if aps is not None:
                    ok = await post(build_payload(args.node, wifi=aps)) and ok
            if cycle == 1 or cycle % args.log_every == 0:
                log("cycle %d: %d BLE, sent %s" % (cycle, len(found), "ok" if ok else "no"))
            if args.once:
                return 0 if ok else 1
            fails = 0 if ok else fails + 1
            if fails or scanner is None:
                # No BLE or no server: do not spin; back off on repeated errors.
                try:
                    await asyncio.wait_for(stop.wait(), timeout=min(10.0, 2.0 * max(1, fails)))
                except asyncio.TimeoutError:
                    pass
    finally:
        if scanner is not None:
            try:
                await scanner.stop()
            except Exception:
                pass
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="RSSI-Locator node for Linux")
    parser.add_argument("--node", default=os.environ.get("NODE_ID", "B"), help="node ID, e.g. B")
    parser.add_argument("--iface", default=os.environ.get("IFACE", "wlan0"), help="Wi-Fi interface")
    parser.add_argument("--url", default=os.environ.get("NODE_URL", "http://127.0.0.1:8099/ingest"))
    parser.add_argument("--token", default=os.environ.get("RSSI_TOKEN", ""), help="X-Token for the server")
    parser.add_argument("--ble-window", type=float, default=3.0, help="seconds per BLE window, 0 = no BLE")
    parser.add_argument("--wifi-every", type=int, default=3, help="Wi-Fi scan every n cycles")
    parser.add_argument("--log-every", type=int, default=20)
    parser.add_argument("--once", action="store_true", help="run a single cycle")
    args = parser.parse_args()

    log("node %s, %s, target %s" % (args.node, FW_VERSION, args.url))
    raised = False
    if not iface_is_up(args.iface):
        if not set_iface(args.iface, True):
            log("ERROR: cannot bring %s up. Needs CAP_NET_ADMIN, see rssi-node.service." % args.iface)
            return 1
        raised = True
        log("%s was down and has been brought up" % args.iface)

    async def runner() -> int:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        return await main_loop(args, stop)

    try:
        return asyncio.run(runner())
    finally:
        if raised:
            set_iface(args.iface, False)


if __name__ == "__main__":
    sys.exit(main())
