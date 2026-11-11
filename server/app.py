"""RSSI-Locator server.

Nodes post readings to /ingest, a fixed tick recomputes every position and
pushes the state to all browsers over a WebSocket. No database: only the
settings are written to settings.json.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from rssi.locator import Locator
from rssi.settings import Settings

log = logging.getLogger("rssi")
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
SETTINGS_PATH = Path(os.environ.get("SETTINGS_FILE", BASE_DIR / "settings.json"))
TICK_HZ = max(0.2, float(os.environ.get("PUSH_HZ", "2")))
#: Shared secret for /ingest. Empty means open, which is fine on a home LAN.
TOKEN = os.environ.get("RSSI_TOKEN", "")

locator = Locator(Settings.load(SETTINGS_PATH))


class Hub:
    """Connected browsers. All get the same snapshot per tick."""

    def __init__(self) -> None:
        self.clients: set = set()

    async def broadcast(self, text: str) -> None:
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


hub = Hub()


async def ticker() -> None:
    """Recompute on a fixed tick and push the result.

    Runs even when no node is sending, otherwise online state and device
    list would freeze as soon as the nodes go quiet.
    """
    interval = 1.0 / TICK_HZ
    while True:
        try:
            locator.recompute()
            if hub.clients:
                await hub.broadcast(json.dumps(locator.snapshot(), allow_nan=False))
        except Exception:  # must never stop the service
            log.exception("tick failed")
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(ticker())
    log.info("RSSI-Locator started, %.1f Hz, settings in %s", TICK_HZ, SETTINGS_PATH)
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="RSSI-Locator", docs_url=None, redoc_url=None, lifespan=lifespan)
if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------


class _Entry(BaseModel):
    model_config = ConfigDict(extra="ignore")
    rssi: float
    name: Optional[str] = Field(default=None, max_length=64)


class BleEntry(_Entry):
    mac: str = Field(max_length=64)
    #: Set when this entry is the beacon of another node.
    node_link: Optional[str] = Field(default=None, max_length=16)


class WifiEntry(_Entry):
    bssid: str = Field(default="", max_length=64)
    ssid: Optional[str] = Field(default=None, max_length=64)


class Ingest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    node: str = Field(min_length=1, max_length=16)
    fw: str = Field(default="", max_length=32)
    #: None = not scanned this cycle, [] = scanned and found nothing.
    ble: Optional[List[BleEntry]] = Field(default=None, max_length=500)
    wifi: Optional[List[WifiEntry]] = Field(default=None, max_length=500)


@app.post("/ingest")
async def ingest(payload: Ingest, x_token: str = Header(default="")) -> dict:
    if TOKEN and not hmac.compare_digest(x_token, TOKEN):
        raise HTTPException(status_code=401, detail="invalid token")
    count = locator.ingest(
        payload.node,
        None if payload.ble is None else [e.model_dump() for e in payload.ble],
        None if payload.wifi is None else [e.model_dump() for e in payload.wifi],
        fw=payload.fw,
    )
    return {"ok": True, "n": count}


# ---------------------------------------------------------------------------
# Browser and API
# ---------------------------------------------------------------------------


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/healthz")
async def healthz() -> dict:
    snap_nodes = locator.snapshot()["nodes"]
    return {
        "ok": True,
        "nodes": len(snap_nodes),
        "online": sum(1 for n in snap_nodes if n["online"]),
        "devices": len(locator.devices),
        "dropped": locator.dropped,
    }


@app.get("/api/state")
async def state() -> dict:
    return locator.snapshot()


def _save() -> None:
    try:
        locator.settings.save(SETTINGS_PATH)
    except OSError as exc:
        # Without write access the server keeps running; the values are just
        # lost on the next restart.
        log.warning("cannot save settings to %s: %s", SETTINGS_PATH, exc)


@app.post("/api/settings")
async def update_settings(values: dict) -> dict:
    """Change any subset of the settings; takes effect on the next tick."""
    changed = locator.settings.update(values)
    if changed:
        if "rssi_window" in changed:
            locator.apply_window()
        log.info("settings changed: %s", ", ".join(changed))
        _save()
    return {"ok": True, "changed": changed, "settings": locator.settings.to_dict()}


class Calibration(BaseModel):
    key: str
    node: str
    distance: float = Field(gt=0.05, le=50.0)


@app.post("/api/calibrate")
async def calibrate(body: Calibration) -> dict:
    """A device sits at a known distance from a node: derive RSSI_1m from it."""
    try:
        changed = locator.calibrate(body.key, body.node, body.distance)
    except KeyError:
        raise HTTPException(status_code=404, detail="no readings for this device at this node")
    _save()
    return {"ok": True, "settings": changed}


@app.post("/api/reset")
async def reset() -> dict:
    """Drop all measurements. Settings and node positions stay."""
    locator.reset()
    return {"ok": True}


@app.get("/api/raw.csv")
async def raw_csv() -> PlainTextResponse:
    return PlainTextResponse(
        locator.raw_csv(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="rssi-raw.csv"'},
    )


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    hub.clients.add(ws)
    try:
        # Send a state right away instead of making the browser wait a tick.
        await ws.send_text(json.dumps(locator.snapshot(), allow_nan=False))
        while True:
            await ws.receive_text()  # only to notice closed connections
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(ws)
