"""RSSI-Locator node firmware for the Raspberry Pi Pico 2 W (MicroPython 1.22+).

One cycle: BLE scan window -> post the fresh results. Every WIFI_SCAN_EVERY
cycles a Wi-Fi scan follows and is posted on its own. The two scans never run
at the same time: the CYW43 driver sends unreliably during an active BLE scan
and the scan results suffer as well.

A report only carries what was scanned in that cycle. A list that is left out
means "not scanned", so the server never counts the same reading twice.

HTTP goes over a raw socket, so no extra library has to be copied to the board.
"""

import gc
import json
import socket
import sys
import time

import network
from micropython import const

try:
    from bluetooth import BLE
except ImportError:  # board without radio (Pico 2 without "W")
    BLE = None

try:
    from machine import WDT, Pin
except ImportError:
    WDT = Pin = None

import config

FW_VERSION = "2.0.0"

NODE_ID = config.NODE_ID
WLAN_SSID = config.WLAN_SSID
WLAN_PASSWORD = config.WLAN_PASSWORD
SERVER_HOST = config.SERVER_HOST
SERVER_PORT = getattr(config, "SERVER_PORT", 8099)
SERVER_PATH = getattr(config, "SERVER_PATH", "/ingest")
API_TOKEN = getattr(config, "API_TOKEN", "")
BLE_SCAN_MS = getattr(config, "BLE_SCAN_MS", 3000)
WIFI_SCAN_EVERY = max(1, getattr(config, "WIFI_SCAN_EVERY", 3))
WLAN_CONNECT_S = getattr(config, "WLAN_CONNECT_S", 20)
BEACON_ADVERTISE = getattr(config, "BEACON_ADVERTISE", True)
BEACON_NAME = getattr(config, "BEACON_NAME", "RSSI-Node-" + NODE_ID)
WATCHDOG = getattr(config, "WATCHDOG", False)
LOG_EVERY = getattr(config, "LOG_EVERY", 20)

_IRQ_SCAN_RESULT = const(5)
_IRQ_SCAN_DONE = const(6)

_AD_FLAGS = const(0x01)
_AD_SHORT_NAME = const(0x08)
_AD_COMPLETE_NAME = const(0x09)
_AD_MANUFACTURER = const(0xFF)

#: First two bytes of the manufacturer data in a node beacon. Read as a
#: little-endian company ID (how bleak reports it) this is 0x534C.
BEACON_MAGIC = b"LS"
#: Weaker readings are noise and only disturb the server's filters.
RSSI_FLOOR = -95


def log(msg):
    print("[%s] %s" % (NODE_ID, msg))


# ---------------------------------------------------------------------------
# Watchdog and LED
# ---------------------------------------------------------------------------


class _NoWdt:
    def feed(self):
        pass


wdt = _NoWdt()
led = None


def blink():
    if led is not None:
        led.toggle()


# ---------------------------------------------------------------------------
# Wi-Fi
# ---------------------------------------------------------------------------


def connect_wlan(wlan):
    """Connect (again) and wait for an address. Raises on timeout."""
    if wlan.isconnected():
        return
    wlan.active(True)
    try:
        wlan.disconnect()
    except OSError:
        pass
    wlan.connect(WLAN_SSID, WLAN_PASSWORD)
    for _ in range(WLAN_CONNECT_S * 2):
        wdt.feed()
        if wlan.isconnected():
            log("Wi-Fi up: %s, IP %s" % (WLAN_SSID, wlan.ifconfig()[0]))
            return
        time.sleep_ms(500)
    raise RuntimeError("no Wi-Fi connection to %s" % WLAN_SSID)


def bssid_str(raw):
    if isinstance(raw, str):
        return raw.upper()
    return ":".join("%02X" % b for b in bytes(raw))


def ap_entry(ap):
    """Split one scan result into (ssid, bssid, rssi).

    The rp2 port returns tuples (ssid, bssid, security, rssi, ?, channel),
    other ports dictionaries, so both are accepted.
    """
    if isinstance(ap, dict):
        ssid = ap.get("ssid") or b""
        bssid = ap.get("bssid") or b""
        rssi = ap.get("signal", -100)
    else:
        ssid = ap[0] if len(ap) > 0 else b""
        bssid = ap[1] if len(ap) > 1 else b""
        rssi = ap[3] if len(ap) > 3 else -100
    if isinstance(ssid, bytes):
        ssid = ssid.decode("utf-8", "replace")
    return ssid, bssid_str(bssid), int(rssi)


def scan_wifi(wlan):
    """Full Wi-Fi scan. Only sees access points, never Wi-Fi clients."""
    try:
        aps = wlan.scan()  # the rp2 port takes no argument
    except Exception as exc:
        log("Wi-Fi scan failed: %s" % exc)
        return None
    out = []
    for ap in aps:
        ssid, bssid, rssi = ap_entry(ap)
        if rssi >= RSSI_FLOOR:
            out.append({"ssid": ssid, "bssid": bssid, "rssi": rssi})
    return out


# ---------------------------------------------------------------------------
# BLE
# ---------------------------------------------------------------------------

ble = None
#: mac -> [rssi_sum, count, name, node_link]; filled from the IRQ.
ble_seen = {}
scan_done = False


def parse_adv(adv):
    """Return (name, node_link) from an advertising payload."""
    name = None
    node_link = None
    i = 0
    while i + 1 < len(adv):
        length = adv[i]
        if length == 0:
            break
        typ = adv[i + 1]
        data = adv[i + 2 : i + 1 + length]
        if typ in (_AD_SHORT_NAME, _AD_COMPLETE_NAME) and data:
            name = bytes(data).decode("utf-8", "replace").strip()
        elif typ == _AD_MANUFACTURER and len(data) >= 3 and bytes(data[:2]) == BEACON_MAGIC:
            node_link = bytes(data[2:]).decode("utf-8", "replace").strip()
        i += 1 + length
    return name, node_link


def addr_str(addr):
    return ":".join("%02X" % b for b in addr)


def record(mac, rssi, adv):
    """Average all advertisements of one device within a scan window."""
    if rssi < RSSI_FLOOR:
        return
    name, link = parse_adv(adv)
    entry = ble_seen.get(mac)
    if entry is None:
        ble_seen[mac] = [rssi, 1, name, link]
    else:
        entry[0] += rssi
        entry[1] += 1
        if name and not entry[2]:
            entry[2] = name
        if link and not entry[3]:
            entry[3] = link


def ble_irq(event, data):
    global scan_done
    if event == _IRQ_SCAN_RESULT:
        _addr_type, addr, _adv_type, rssi, adv_data = data
        # addr and adv_data point into a driver buffer: copy right away.
        record(addr_str(bytes(addr)), int(rssi), bytes(adv_data))
    elif event == _IRQ_SCAN_DONE:
        scan_done = True


def ble_results():
    out = []
    for mac, (total, count, name, link) in ble_seen.items():
        entry = {"mac": mac, "rssi": round(total / count)}
        if name:
            entry["name"] = name
        if link:
            entry["node_link"] = link
        out.append(entry)
    return out


def scan_ble():
    global scan_done
    if ble is None:
        return None
    ble_seen.clear()
    scan_done = False
    try:
        # 100 % duty cycle (window == interval) catches the most adverts.
        ble.gap_scan(BLE_SCAN_MS, 30000, 30000, False)
    except Exception as exc:
        log("BLE scan failed to start: %s" % exc)
        return None
    waited = 0
    while not scan_done and waited < BLE_SCAN_MS + 2000:
        time.sleep_ms(100)
        waited += 100
        if waited % 1000 == 0:
            wdt.feed()
    try:
        ble.gap_scan(None)
    except Exception:
        pass
    return ble_results()


def start_ble():
    global ble
    if BLE is None:
        return False
    try:
        ble = BLE()
        ble.active(True)
        ble.irq(ble_irq)
    except Exception as exc:
        ble = None
        log("BLE not available: %s" % exc)
        return False
    if BEACON_ADVERTISE:
        start_beacon()
    return True


def beacon_payload():
    name = BEACON_NAME.encode()[:20]
    node = NODE_ID.encode()[:8]
    flags = bytes([2, _AD_FLAGS, 0x06])
    manu = bytes([len(node) + 3, _AD_MANUFACTURER]) + BEACON_MAGIC + node
    named = bytes([len(name) + 1, _AD_COMPLETE_NAME]) + name
    return flags + manu + named


def start_beacon():
    """Advertise so that the other nodes can measure their distance to us."""
    try:
        ble.gap_advertise(250000, adv_data=beacon_payload(), connectable=False)
        log("beacon on: %s" % BEACON_NAME)
    except Exception as exc:
        log("beacon off: %s" % exc)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


def http_request(body):
    head = "POST %s HTTP/1.1\r\nHost: %s:%d\r\nContent-Type: application/json\r\n" % (
        SERVER_PATH, SERVER_HOST, SERVER_PORT)
    if API_TOKEN:
        head += "X-Token: %s\r\n" % API_TOKEN
    head += "Content-Length: %d\r\nConnection: close\r\n\r\n" % len(body)
    return head.encode() + body


def post(payload, attempts=2, timeout=4.0):
    """POST over a raw socket. Returns True on HTTP 2xx.

    Two attempts: right after DHCP the first connect sometimes times out on
    the CYW43 driver, the second one then goes through.
    """
    data = http_request(json.dumps(payload).encode())
    for _ in range(attempts):
        wdt.feed()
        sock = None
        try:
            addr = socket.getaddrinfo(SERVER_HOST, SERVER_PORT)[0][-1]
            sock = socket.socket()
            sock.settimeout(timeout)
            sock.connect(addr)
            sock.sendall(data)
            status = sock.recv(16)
            if status[9:10] == b"2":
                return True
            log("server says %s" % status[9:12].decode())
            return False
        except OSError as exc:
            log("send failed: %s" % exc)
            time.sleep_ms(500)
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    return False


def report(ble_list=None, wifi_list=None):
    payload = {"node": NODE_ID, "fw": FW_VERSION}
    if ble_list is not None:
        payload["ble"] = ble_list
    if wifi_list is not None:
        payload["wifi"] = wifi_list
    return post(payload)


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------


def run(wlan):
    cycle = 0
    fails = 0
    while True:
        wdt.feed()
        connect_wlan(wlan)
        cycle += 1

        found = scan_ble()
        ok = report(ble_list=found) if found is not None else report()
        if cycle % WIFI_SCAN_EVERY == 0:
            aps = scan_wifi(wlan)
            if aps is not None:
                ok = report(wifi_list=aps) and ok

        if ok:
            blink()
            fails = 0
        else:
            fails += 1
            # Server down or unreachable: back off instead of scanning flat out.
            time.sleep(min(10, 2 * fails))
        if cycle % LOG_EVERY == 0:
            log("cycle %d: %d BLE, sent %s, free %d" % (
                cycle, len(found or ()), "ok" if ok else "no", gc.mem_free()))
        gc.collect()
        if found is None:
            time.sleep_ms(1000)  # no BLE: keep the cycle from spinning


def main():
    global wdt, led
    log("firmware %s, %s" % (FW_VERSION, sys.version))
    if Pin is not None:
        try:
            led = Pin("LED", Pin.OUT)
        except Exception:
            led = None
    if not start_ble():
        log("WARNING: no bluetooth, Wi-Fi scan only")
    if WATCHDOG and WDT is not None:
        # The RP2350 allows at most about 8.3 s.
        wdt = WDT(timeout=8000)
    try:
        network.hostname("rssi-node-" + NODE_ID.lower())
    except Exception:
        pass
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    while True:
        try:
            run(wlan)
        except Exception as exc:
            # Never stop silently: log, wait, start over.
            log("error (%r), retrying in 10 s" % exc)
            for _ in range(10):
                wdt.feed()
                time.sleep(1)


if __name__ == "__main__":
    main()
