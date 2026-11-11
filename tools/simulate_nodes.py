#!/usr/bin/env python3
"""Fake nodes: post invented readings to /ingest.

Tests the whole server without hardware. Devices walk on smooth random paths
with RSSI noise, occasional outliers and dropouts, so filters, status and
"last seen" are visible. Each node also reports the beacons of the other nodes
like the Pico firmware does.

    python3 tools/simulate_nodes.py --url http://127.0.0.1:8099/ingest
    python3 tools/simulate_nodes.py --nodes A,B,C --devices 8 --speed 2

Node positions come from the server (GET /api/state) after a first heartbeat,
so the simulation uses exactly the layout the server computes with.
`--node-position ID:X,Y` overrides that for single nodes.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import time
import urllib.error
import urllib.request

BLE_NAMES = ["tag1", "keys", "headphones", "beacon-01", "sensor-kitchen", "watch"]
WIFI_NAMES = ["Home-AP", "Guest", "Neighbour-2.4"]
MODEL = {"ble": (-59.0, 2.5), "wifi": (-45.0, 3.0)}


def post_json(url: str, payload: dict, token: str = "", timeout: float = 3.0) -> bool:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Token"] = token
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError) as exc:
        print(f"send failed: {exc}", flush=True)
        return False


def fetch_positions(ingest_url: str) -> dict:
    base = ingest_url.rsplit("/ingest", 1)[0]
    try:
        with urllib.request.urlopen(base + "/api/state", timeout=3) as resp:
            data = json.loads(resp.read().decode())
    except (urllib.error.URLError, OSError, ValueError):
        return {}
    return {n["id"]: (float(n["x"]), float(n["y"])) for n in data.get("nodes", [])}


def rssi_at(dist: float, kind: str) -> float:
    rssi_1m, n = MODEL[kind]
    return rssi_1m - 10.0 * n * math.log10(max(dist, 0.2))


def mac_for(name: str) -> str:
    # Stable across runs (hash() is salted per process).
    raw = 0x02_1A_2B_00_00_00 | (sum(ord(c) * 131 ** i for i, c in enumerate(name)) & 0xFFFFFF)
    return ":".join(f"{(raw >> (8 * i)) & 0xFF:02X}" for i in range(5, -1, -1))


class Target:
    """A device walking on a smooth random path inside the box."""

    def __init__(self, name: str, kind: str, box: tuple, rng: random.Random) -> None:
        self.name, self.kind, self.box, self.rng = name, kind, box, rng
        x0, y0, x1, y1 = box
        self.x, self.y = rng.uniform(x0, x1), rng.uniform(y0, y1)
        self.tx, self.ty = self.x, self.y
        # Access points do not move.
        self.speed = 0.0 if kind == "wifi" else rng.uniform(0.15, 0.45)
        self.visible = True

    def step(self, dt: float) -> None:
        if self.speed and math.hypot(self.tx - self.x, self.ty - self.y) < 0.2:
            x0, y0, x1, y1 = self.box
            self.tx, self.ty = self.rng.uniform(x0, x1), self.rng.uniform(y0, y1)
        ang = math.atan2(self.ty - self.y, self.tx - self.x) + self.rng.uniform(-0.4, 0.4)
        self.x += math.cos(ang) * self.speed * dt
        self.y += math.sin(ang) * self.speed * dt
        if self.rng.random() < 0.003:
            self.visible = not self.visible


def main() -> int:
    ap = argparse.ArgumentParser(description="Fake nodes for RSSI-Locator")
    ap.add_argument("--url", default="http://127.0.0.1:8099/ingest")
    ap.add_argument("--token", default="", help="X-Token, if the server has RSSI_TOKEN set")
    ap.add_argument("--nodes", default="A,B", help="comma-separated node IDs")
    ap.add_argument("--node-position", action="append", default=[], metavar="ID:X,Y")
    ap.add_argument("--devices", type=int, default=6)
    ap.add_argument("--hz", type=float, default=1.0, help="reports per node and second")
    ap.add_argument("--speed", type=float, default=1.0, help="time lapse factor for movement")
    ap.add_argument("--noise", type=float, default=3.0, help="RSSI noise in dB")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--duration", type=float, default=0.0, help="stop after N seconds (0 = run forever)")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    node_ids = [n.strip() for n in args.nodes.split(",") if n.strip()]
    fixed = {}
    for spec in args.node_position:
        nid, _, xy = spec.partition(":")
        try:
            x, y = (float(v) for v in xy.split(","))
        except ValueError:
            ap.error(f"--node-position needs ID:X,Y, got {spec!r}")
        fixed[nid.strip()] = (x, y)

    for nid in node_ids:
        post_json(args.url, {"node": nid, "fw": "sim"}, args.token)
    positions = fetch_positions(args.url)
    positions.update(fixed)
    missing = [n for n in node_ids if n not in positions]
    if missing:
        print(f"no position for {missing} from the server, is it running?", flush=True)
        return 1
    xs = [positions[n][0] for n in node_ids]
    ys = [positions[n][1] for n in node_ids]
    box = (min(xs) - 0.5, min(ys) + 0.4, max(xs) + 1.0, max(ys) + 3.5)

    targets = []
    counts = {"ble": 0, "wifi": 0}
    for i in range(args.devices):
        kind = "ble" if i % 3 != 2 else "wifi"
        pool = BLE_NAMES if kind == "ble" else WIFI_NAMES
        k = counts[kind]
        counts[kind] += 1
        # Names (and so MACs) must be unique, or two devices merge into one.
        name = pool[k] if k < len(pool) else f"{pool[k % len(pool)]}-{k // len(pool) + 1}"
        targets.append(Target(name, kind, box, rng))

    print(f"sending {len(node_ids)} nodes to {args.url} at {args.hz:.1f} Hz", flush=True)
    print("  layout: " + ", ".join(f"{n}=({positions[n][0]:.2f},{positions[n][1]:.2f})" for n in node_ids), flush=True)
    interval = 1.0 / max(0.1, args.hz)
    start = last = time.time()
    while not args.duration or time.time() - start < args.duration:
        now = time.time()
        dt, last = min(1.0, now - last) * args.speed, now
        for t in targets:
            t.step(dt)
        for nid in node_ids:
            nx, ny = positions[nid]
            ble, wifi = [], []
            for t in targets:
                if not t.visible:
                    continue
                rssi = rssi_at(math.hypot(t.x - nx, t.y - ny), t.kind) + rng.gauss(0, args.noise)
                if rng.random() < 0.02:
                    rssi -= rng.uniform(5, 15)  # occasional outlier
                if t.kind == "ble":
                    ble.append({"mac": mac_for(t.name), "name": t.name, "rssi": round(rssi)})
                else:
                    wifi.append({"bssid": mac_for(t.name), "ssid": t.name, "rssi": round(rssi)})
            for other in node_ids:
                if other == nid:
                    continue
                ox, oy = positions[other]
                rssi = rssi_at(math.hypot(ox - nx, oy - ny), "ble") + rng.gauss(0, args.noise)
                ble.append({"mac": mac_for("node" + other), "name": f"RSSI-Node-{other}", "rssi": round(rssi), "node_link": other})
            post_json(args.url, {"node": nid, "fw": "sim", "ble": ble, "wifi": wifi}, args.token)
        time.sleep(interval)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("stopped")
