"""Live state: nodes, devices, RSSI series, positions.

`ingest` takes raw readings from the nodes, `recompute` runs on a fixed tick
and updates every position, `snapshot` returns the state for the browser and
the API. Everything lives in memory.
"""

from __future__ import annotations

import csv
import io
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, Iterable, List, Optional, Tuple

from .filters import PositionKalman, RssiFilter
from .geometry import (
    auto_layout,
    distance_sigma,
    ellipse,
    rssi_1m_from,
    rssi_to_distance,
    solve_position,
)
from .settings import Settings

#: Weighted squared residual above which readings count as contradictory.
#: 9 is three standard deviations for a single reading.
CHI2_CONFLICT = 9.0

#: Raw readings kept for the CSV export. Two nodes with 30 devices each per
#: second fill this in a bit over ten minutes, at roughly 2 MB.
RAW_BUFFER = 20000

# Why a device has (or has no) position on the map.
OK = "ok"
SINGLE = "single"          # only one node sees it
TOO_FAR = "too_far"        # beyond max_distance at all but one node
CONFLICT = "conflict"      # distances contradict the node geometry
UNCERTAIN = "uncertain"    # ellipse larger than max_uncertainty
STALE = "stale"            # no recent readings


@dataclass
class Source:
    """RSSI series of one device at one node."""

    node: str
    filter: RssiFilter
    last_seen: float
    distance: float = 0.0
    sigma_rssi: float = 0.0

    @property
    def rssi(self) -> float:
        return self.filter.smoothed


@dataclass
class Device:
    key: str
    kind: str
    name: str
    first_seen: float
    last_seen: float
    sources: Dict[str, Source] = field(default_factory=dict)
    kalman: PositionKalman = field(default_factory=PositionKalman)
    dirty: bool = False
    status: str = SINGLE
    x: float = 0.0
    y: float = 0.0
    major: float = math.inf
    minor: float = math.inf
    angle: float = 0.0
    mirrored: bool = True


@dataclass
class Node:
    id: str
    first_seen: float
    last_seen: float
    fw: str = ""
    posts: int = 0
    ble: int = 0
    wifi: int = 0


@dataclass
class Link:
    """One node receiving the BLE beacon of another node."""

    observer: str
    target: str
    filter: RssiFilter
    last_seen: float


class Locator:
    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or Settings()
        self.devices: Dict[str, Device] = {}
        self.nodes: Dict[str, Node] = {}
        self.links: Dict[Tuple[str, str], Link] = {}
        self.raw: Deque[Tuple[float, str, str, str, float]] = deque(maxlen=RAW_BUFFER)
        self.started = time.time()
        self.dropped = 0

    # -- Input ---------------------------------------------------------------

    def ingest(
        self,
        node: str,
        ble: Optional[Iterable[dict]] = None,
        wifi: Optional[Iterable[dict]] = None,
        fw: str = "",
        now: Optional[float] = None,
    ) -> int:
        """Take one report from a node and return the number of readings used.

        `None` means "not scanned this cycle" and changes nothing, an empty
        list means "scanned, found nothing". A report without lists is a
        heartbeat.
        """
        ts = time.time() if now is None else now
        state = self.nodes.get(node)
        if state is None:
            state = self.nodes[node] = Node(node, ts, ts)
        state.last_seen = ts
        state.posts += 1
        if fw:
            state.fw = str(fw)[:32]
        count = 0
        if ble is not None:
            state.ble = 0
            for entry in ble:
                link = entry.get("node_link")
                if link:
                    self._add_link(node, str(link), entry, ts)
                    continue
                if self._add_reading(node, "ble", entry, ts):
                    state.ble += 1
                    count += 1
        if wifi is not None:
            state.wifi = 0
            for entry in wifi:
                if self._add_reading(node, "wifi", entry, ts):
                    state.wifi += 1
                    count += 1
        return count

    def _add_reading(self, node: str, kind: str, entry: dict, ts: float) -> bool:
        key = device_key(kind, entry)
        rssi = _rssi(entry)
        if not key or rssi is None:
            return False
        name = str(entry.get("name") or entry.get("ssid") or "").strip()[:40]
        device = self.devices.get(key)
        if device is None:
            device = self.devices[key] = Device(key, kind, name, ts, ts)
        elif name and not device.name:
            device.name = name
        device.last_seen = max(device.last_seen, ts)
        device.dirty = True
        source = device.sources.get(node)
        if source is None:
            source = device.sources[node] = Source(node, RssiFilter(self.settings.rssi_window), ts)
        elif source.filter.window != self.settings.rssi_window:
            source.filter.set_window(self.settings.rssi_window)
        source.filter.add(rssi)
        source.last_seen = ts
        self.raw.append((ts, node, kind, key, rssi))
        return True

    def _add_link(self, observer: str, target: str, entry: dict, ts: float) -> None:
        rssi = _rssi(entry)
        target = target[:16]
        if rssi is None or target == observer:
            return
        link = self.links.get((observer, target))
        if link is None:
            link = self.links[(observer, target)] = Link(observer, target, RssiFilter(15), ts)
        link.filter.add(rssi)
        link.last_seen = ts
        self.raw.append((ts, observer, "node", "node:" + target, rssi))

    # -- Geometry ------------------------------------------------------------

    def node_positions(self) -> Dict[str, Tuple[float, float]]:
        """Configured positions, the default layout for every other node."""
        configured = self.settings.nodes
        out = {}
        for index, node in enumerate(sorted(set(self.nodes) | set(configured))):
            if node in configured:
                x, y = configured[node]
                out[node] = (float(x), float(y))
            else:
                out[node] = auto_layout(index, self.settings.node_distance)
        return out

    def recompute(self, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        positions = self.node_positions()
        for device in self.devices.values():
            self._recompute_device(device, positions, now)
        self.expire(now)

    def _recompute_device(self, device: Device, positions: Dict[str, Tuple[float, float]], now: float) -> None:
        s = self.settings
        rssi_1m, n = s.model(device.kind)
        used: List[Source] = []
        too_far = False
        any_recent = False
        for src in device.sources.values():
            src.sigma_rssi = max(s.min_sigma_rssi, src.filter.sigma)
            src.distance = rssi_to_distance(src.rssi, rssi_1m, n)
            if now - src.last_seen > s.stale_after:
                continue
            any_recent = True
            if src.node not in positions:
                continue
            # A signal beyond max_distance only says "far away". Taken at face
            # value it would drag the fix arbitrarily far out, so it is left out.
            if src.distance > s.max_distance:
                too_far = True
                continue
            used.append(src)

        was_dirty, device.dirty = device.dirty, False
        if not any_recent:
            return self._no_fix(device, STALE)
        if len(used) < 2:
            return self._no_fix(device, TOO_FAR if too_far else SINGLE)

        used.sort(key=lambda src: src.node)
        fix = solve_position(
            [positions[src.node] for src in used],
            [src.distance for src in used],
            [distance_sigma(src.distance, src.sigma_rssi, n) for src in used],
            side=s.room_side,
        )
        if fix is None:
            return self._no_fix(device, SINGLE)
        device.mirrored = fix.mirrored
        if fix.chi2 > CHI2_CONFLICT or not math.isfinite(fix.cov[0][0]):
            # With two nodes: |d_A - d_B| exceeds their spacing, the circles do
            # not meet, and the best-fit point on the node line is a guess.
            return self._no_fix(device, CONFLICT)

        # Only new readings may update the filter. Feeding it the same medians
        # on every tick would pull harder without new information.
        if was_dirty or not device.kalman.ready:
            device.kalman.speed = s.motion_speed
            device.kalman.update(fix.x, fix.y, fix.cov, now)
        device.x, device.y = device.kalman.x, device.kalman.y
        # The ellipse comes from the single fix, not from the filter. Indoors
        # most RSSI error is systematic (reflections, furniture) and does not
        # average out over time, so the shrinking filter covariance would
        # promise a precision the room does not deliver.
        major, minor, angle = ellipse(fix.cov)
        device.major, device.minor, device.angle = major, minor, angle
        device.status = OK if major <= s.max_uncertainty else UNCERTAIN

    def _no_fix(self, device: Device, status: str) -> None:
        device.status = status
        device.kalman.reset()

    def expire(self, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        limit = self.settings.drop_after
        stale = [k for k, d in self.devices.items() if now - d.last_seen > limit]
        for key in stale:
            del self.devices[key]
        self.dropped += len(stale)
        for key in [k for k, link in self.links.items() if now - link.last_seen > limit]:
            del self.links[key]
        # Nodes without a saved position (simulators, test runs) leave the
        # layout once they have been silent for as long as a device would.
        for node in [n for n, st in self.nodes.items() if now - st.last_seen > limit and n not in self.settings.nodes]:
            del self.nodes[node]

    def reset(self) -> None:
        """Drop all measurements. Settings and node positions stay."""
        self.devices.clear()
        self.links.clear()
        self.raw.clear()
        self.nodes.clear()

    def apply_window(self) -> None:
        for device in self.devices.values():
            for src in device.sources.values():
                src.filter.set_window(self.settings.rssi_window)

    # -- Calibration ---------------------------------------------------------

    def calibrate(self, key: str, node: str, distance: float) -> Dict[str, float]:
        """Set RSSI_1m so that device `key` is exactly `distance` metres from `node`.

        Returns the changed settings. Raises KeyError for an unknown series.
        """
        device = self.devices[key]
        src = device.sources[node]
        _, n = self.settings.model(device.kind)
        field_name = "rssi_1m_" + device.kind
        self.settings.update({field_name: round(rssi_1m_from(src.rssi, distance, n), 1)})
        return {field_name: getattr(self.settings, field_name)}

    def link_estimates(self, now: Optional[float] = None) -> List[dict]:
        """Node spacing as measured through the nodes' own BLE beacons."""
        now = time.time() if now is None else now
        positions = self.node_positions()
        rssi_1m, n = self.settings.model("ble")
        out = []
        for (observer, target), link in sorted(self.links.items()):
            rssi = link.filter.smoothed
            entry = {
                "observer": observer,
                "target": target,
                "rssi": round(rssi, 1),
                "samples": link.filter.count,
                "age": round(now - link.last_seen, 1),
                "measured": round(rssi_to_distance(rssi, rssi_1m, n), 2),
                "configured": None,
            }
            if observer in positions and target in positions:
                (ax, ay), (bx, by) = positions[observer], positions[target]
                entry["configured"] = round(math.hypot(bx - ax, by - ay), 2)
            out.append(entry)
        return out

    # -- Output --------------------------------------------------------------

    def label(self, device: Device) -> str:
        return self.settings.aliases.get(device.key) or device.name or device.key.split(":", 1)[1]

    def snapshot(self, now: Optional[float] = None) -> dict:
        now = time.time() if now is None else now
        s = self.settings
        nodes = []
        for node_id, (x, y) in self.node_positions().items():
            state = self.nodes.get(node_id)
            nodes.append(
                {
                    "id": node_id,
                    "x": round(x, 3),
                    "y": round(y, 3),
                    "configured": node_id in s.nodes,
                    "online": bool(state and now - state.last_seen <= s.node_offline_after),
                    "age": round(now - state.last_seen, 1) if state else None,
                    "fw": state.fw if state else "",
                    "ble": state.ble if state else 0,
                    "wifi": state.wifi if state else 0,
                    "posts": state.posts if state else 0,
                }
            )
        hidden = set(s.hidden)
        devices = []
        for device in self.devices.values():
            sources = [
                {
                    "node": src.node,
                    "rssi": round(src.rssi, 1),
                    "sigma": round(src.sigma_rssi, 1),
                    "dist": round(src.distance, 2),
                    "n": src.filter.count,
                    "age": round(now - src.last_seen, 1),
                }
                for src in sorted(device.sources.values(), key=lambda src: src.node)
            ]
            placed = device.status in (OK, UNCERTAIN)
            devices.append(
                {
                    "key": device.key,
                    "kind": device.kind,
                    "label": self.label(device),
                    "name": device.name,
                    "status": device.status,
                    "ok": device.status == OK,
                    "x": round(device.x, 2) if placed else None,
                    "y": round(device.y, 2) if placed else None,
                    "a": _finite(device.major) if placed else None,
                    "b": _finite(device.minor) if placed else None,
                    "angle": round(device.angle, 3) if placed else None,
                    "mirrored": device.mirrored,
                    "hidden": device.key in hidden,
                    "age": round(now - device.last_seen, 1),
                    "first_seen": round(device.first_seen, 1),
                    "sources": sources,
                }
            )
        devices.sort(key=lambda d: (d["status"] != OK, d["age"] > s.stale_after, -_best_rssi(d)))
        return {
            "ts": round(now, 2),
            "uptime": round(now - self.started, 1),
            "dropped": self.dropped,
            "settings": s.to_dict(),
            "nodes": nodes,
            "links": self.link_estimates(now),
            "devices": devices,
        }

    def raw_csv(self) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(["ts", "node", "kind", "key", "rssi"])
        for ts, node, kind, key, rssi in self.raw:
            writer.writerow([f"{ts:.2f}", node, kind, key, f"{rssi:.0f}"])
        return buf.getvalue()


def device_key(kind: str, entry: dict) -> str:
    """Device key: MAC for BLE, BSSID (or SSID as a fallback) for Wi-Fi."""
    if kind == "ble":
        mac = str(entry.get("mac") or "").strip().upper()
        return f"ble:{mac}" if mac else ""
    bssid = str(entry.get("bssid") or "").strip().upper()
    if bssid:
        return f"wifi:{bssid}"
    ssid = str(entry.get("ssid") or "").strip()
    return f"wifi:{ssid}" if ssid else ""


def _rssi(entry: dict) -> Optional[float]:
    try:
        value = float(entry.get("rssi"))
    except (TypeError, ValueError):
        return None
    # Anything outside this range is a bug in the node, not a radio signal.
    return value if -120.0 <= value < 0.0 else None


def _finite(value: float) -> Optional[float]:
    return round(value, 2) if math.isfinite(value) else None


def _best_rssi(device: dict) -> float:
    return max((s["rssi"] for s in device["sources"]), default=-200.0)
