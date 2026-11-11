"""Settings: limits, node positions, saving and loading."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from rssi.settings import Settings


def test_update_clamps_and_reports_changes():
    s = Settings()
    changed = s.update({"node_distance": 500, "path_loss_ble": 0.2, "rssi_window": 6.6, "unknown": 1})
    assert s.node_distance == 100.0
    assert s.path_loss_ble == 1.0
    assert s.rssi_window == 7 and isinstance(s.rssi_window, int)
    assert "node_distance" in changed and "path_loss_ble" in changed
    assert "rssi_window" not in changed  # was 7 already


def test_update_skips_broken_values():
    s = Settings()
    s.update({"node_distance": "abc", "rssi_1m_ble": None, "max_distance": float("nan")})
    assert s.node_distance == Settings().node_distance
    assert s.max_distance == Settings().max_distance


def test_drop_after_stays_above_stale_after():
    s = Settings()
    s.update({"stale_after": 60, "drop_after": 30})
    assert s.drop_after > s.stale_after


def test_room_side():
    s = Settings()
    s.update({"room_side": -3})
    assert s.room_side == -1
    s.update({"room_side": 1})
    assert s.room_side == 1


def test_nodes_aliases_hidden():
    s = Settings()
    s.update(
        {
            "nodes": {"A": [0, 0], "B": [1.23456, "2"], "": [1, 1], "C": None, "D": [1e9, 0]},
            "aliases": {"ble:AA": "  Keys ", "ble:BB": ""},
            "hidden": ["wifi:X", "wifi:X", " "],
        }
    )
    assert s.nodes == {"A": [0.0, 0.0], "B": [1.235, 2.0]}
    assert s.aliases == {"ble:AA": "Keys"}
    assert s.hidden == ["wifi:X"]


def test_model():
    s = Settings()
    assert s.model("ble") == (s.rssi_1m_ble, s.path_loss_ble)
    assert s.model("wifi") == (s.rssi_1m_wifi, s.path_loss_wifi)


def test_save_and_load():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "settings.json"
        s = Settings()
        s.update({"node_distance": 1.8, "nodes": {"A": [0, 0], "B": [1.8, 0]}, "aliases": {"ble:AA": "Tag"}})
        s.save(path)
        loaded = Settings.load(path)
        assert loaded.to_dict() == s.to_dict()
        assert not (Path(tmp) / "settings.json.tmp").exists()


def test_load_old_file_with_removed_fields():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "settings.json"
        path.write_text(json.dumps({"node_distance": 1.5, "position_alpha": 0.35, "rssi_1m_ble": -61}))
        s = Settings.load(path)
        assert s.node_distance == 1.5 and s.rssi_1m_ble == -61


def test_load_missing_or_broken():
    with tempfile.TemporaryDirectory() as tmp:
        assert Settings.load(Path(tmp) / "missing.json") == Settings()
        broken = Path(tmp) / "broken.json"
        broken.write_text("{not json")
        assert Settings.load(broken) == Settings()
        broken.write_text("[1, 2]")
        assert Settings.load(broken) == Settings()
        assert broken.read_text() == "[1, 2]"
