"""Settings: model parameters, node positions, device names.

Stored as JSON next to the server so calibration and room layout survive
restarts and deployments. Measurements are never stored.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, List, Tuple

log = logging.getLogger("rssi")

#: Allowed ranges of the numeric fields. Values outside are clamped.
LIMITS: Dict[str, Tuple[float, float]] = {
    "node_distance": (0.1, 100.0),
    "rssi_1m_ble": (-100.0, 0.0),
    "rssi_1m_wifi": (-100.0, 0.0),
    "path_loss_ble": (1.0, 6.0),
    "path_loss_wifi": (1.0, 6.0),
    "rssi_window": (1, 51),
    "motion_speed": (0.01, 10.0),
    "min_sigma_rssi": (0.5, 30.0),
    "stale_after": (1.0, 300.0),
    "drop_after": (5.0, 3600.0),
    "node_offline_after": (1.0, 300.0),
    "max_distance": (1.0, 200.0),
    "max_uncertainty": (0.5, 100.0),
}

INT_FIELDS = {"rssi_window"}
MAX_NODE_ID = 16
MAX_LABEL = 40


@dataclass
class Settings:
    node_distance: float = 2.0
    room_side: int = 1
    rssi_1m_ble: float = -59.0
    rssi_1m_wifi: float = -45.0
    path_loss_ble: float = 2.5
    path_loss_wifi: float = 3.0
    rssi_window: int = 7
    motion_speed: float = 0.7
    min_sigma_rssi: float = 3.0
    stale_after: float = 10.0
    drop_after: float = 120.0
    node_offline_after: float = 12.0
    max_distance: float = 12.0
    max_uncertainty: float = 6.0
    #: Configured node positions. Nodes without an entry get a default spot
    #: from geometry.auto_layout.
    nodes: Dict[str, List[float]] = field(default_factory=dict)
    aliases: Dict[str, str] = field(default_factory=dict)
    hidden: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for f in fields(self):
            value = getattr(self, f.name)
            if isinstance(value, dict):
                value = {k: (list(v) if isinstance(v, (list, tuple)) else v) for k, v in value.items()}
            elif isinstance(value, list):
                value = list(value)
            out[f.name] = value
        return out

    def model(self, kind: str) -> Tuple[float, float]:
        """(RSSI_1m, n) for "ble" or "wifi"."""
        if kind == "ble":
            return self.rssi_1m_ble, self.path_loss_ble
        return self.rssi_1m_wifi, self.path_loss_wifi

    def update(self, values: Dict[str, Any]) -> List[str]:
        """Apply known fields with validation and return the changed names.

        Unknown fields and broken values are skipped silently, so an old
        settings.json with fields that no longer exist still loads.
        """
        before = self.to_dict()
        for key, value in values.items():
            try:
                if key in LIMITS:
                    lo, hi = LIMITS[key]
                    val = float(value)
                    if not math.isfinite(val):
                        continue
                    val = min(hi, max(lo, val))
                    setattr(self, key, int(round(val)) if key in INT_FIELDS else val)
                elif key == "room_side":
                    self.room_side = -1 if float(value) < 0 else 1
                elif key == "nodes":
                    self.nodes = _clean_nodes(value)
                elif key == "aliases":
                    self.aliases = _clean_aliases(value)
                elif key == "hidden":
                    self.hidden = sorted({str(k)[:64] for k in value if str(k).strip()})
            except (TypeError, ValueError, AttributeError):
                continue
        if self.drop_after <= self.stale_after:
            self.drop_after = self.stale_after + 1.0
        after = self.to_dict()
        return [k for k in after if after[k] != before[k]]

    @classmethod
    def load(cls, path: Path) -> "Settings":
        """Load stored values; a missing or broken file gives the defaults.

        A broken file is left alone until someone changes a setting: better to
        run on defaults with a log line than to lose calibrated values silently.
        """
        settings = cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return settings
        except (OSError, ValueError) as exc:
            log.warning("settings in %s unreadable (%s), using defaults", path, exc)
            return settings
        if not isinstance(raw, dict):
            log.warning("settings in %s are not an object, using defaults", path)
            return settings
        settings.update(raw)
        return settings

    def save(self, path: Path) -> None:
        """Write atomically: temp file first, then rename."""
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(path)


def _clean_nodes(value: Any) -> Dict[str, List[float]]:
    out: Dict[str, List[float]] = {}
    for node, pos in dict(value).items():
        node = str(node).strip()[:MAX_NODE_ID]
        if not node or pos is None:
            continue
        x, y = float(pos[0]), float(pos[1])
        if math.isfinite(x) and math.isfinite(y) and abs(x) <= 1000 and abs(y) <= 1000:
            out[node] = [round(x, 3), round(y, 3)]
    return out


def _clean_aliases(value: Any) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for key, label in dict(value).items():
        label = str(label or "").strip()[:MAX_LABEL]
        if label:
            out[str(key)[:64]] = label
    return out
