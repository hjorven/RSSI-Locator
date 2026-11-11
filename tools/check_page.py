"""Check the web UI in a real browser (headless Chrome over CDP).

Starts Chrome with remote debugging, loads the page, waits for WebSocket data
and reads the device list and the canvas.

    python3 tools/check_page.py http://127.0.0.1:8099

Set CHROME=/path/to/chrome if no chromium or google-chrome is on the PATH.
Needs the `websockets` package.
"""

from __future__ import annotations

import asyncio
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

def find_chrome() -> str:
    candidates = [os.environ.get("CHROME", ""), "chromium", "chromium-browser", "google-chrome", "chrome"]
    # Browsers downloaded by Playwright, newest first.
    candidates += sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome")), reverse=True)
    for candidate in candidates:
        if candidate and (shutil.which(candidate) or Path(candidate).is_file()):
            return candidate
    raise SystemExit("no Chrome/Chromium found, set CHROME=/path/to/chrome")


async def evaluate(cdp_url: str, expression: str, timeout: float = 15.0):
    """Evaluate JavaScript in the page and return the result."""
    async with websockets.connect(cdp_url, max_size=8 * 1024 * 1024) as ws:
        await ws.send(
            json.dumps(
                {
                    "id": 1,
                    "method": "Runtime.evaluate",
                    "params": {
                        "expression": expression,
                        "awaitPromise": True,
                        "returnByValue": True,
                    },
                }
            )
        )
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = await asyncio.wait_for(ws.recv(), timeout=max(1.0, deadline - time.time()))
            msg = json.loads(raw)
            if msg.get("id") == 1:
                return msg["result"]["result"].get("value")
    raise TimeoutError("no result from the browser")


WAIT_SCRIPT = """
(async () => {
  const wait = (ms) => new Promise(r => setTimeout(r, ms));
  for (let i = 0; i < 100; i++) {
    if (window.state && window.state.devices.length && document.querySelector('.dev')) break;
    await wait(200);
  }
  const rows = [...document.querySelectorAll('#devlist .dev')].map(el =>
    [el.querySelector('.name').textContent, el.querySelector('.sub').textContent]);
  const canvas = document.getElementById('canvas');
  const ctx = canvas.getContext('2d');
  const px = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
  const colours = new Set();
  for (let i = 0; i < px.length; i += 4 * 97) colours.add(px[i] + ',' + px[i+1] + ',' + px[i+2]);
  return JSON.stringify({
    ws: document.querySelector('#conn .txt').textContent,
    nodes: document.getElementById('nodecount').textContent,
    devices: window.state ? window.state.devices.length : 0,
    rows: rows,
    canvas: [canvas.width, canvas.height],
    colours: colours.size
  });
})()
"""


def main() -> int:
    base = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099").rstrip("/")
    chrome = find_chrome()
    profile = tempfile.mkdtemp(prefix="chrome-rssi-")
    proc = subprocess.Popen(
        [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--hide-scrollbars",
            "--window-size=1500,900",
            "--remote-debugging-port=9222",
            f"--user-data-dir={profile}",
            base + "/",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        cdp_url = None
        for _ in range(40):
            time.sleep(0.5)
            try:
                with urllib.request.urlopen("http://127.0.0.1:9222/json", timeout=2) as r:
                    targets = json.loads(r.read().decode())
            except Exception:
                continue
            pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
            if pages:
                cdp_url = pages[0]["webSocketDebuggerUrl"]
                break
        if not cdp_url:
            print("FAIL: Chrome DevTools not reachable")
            return 1
        raw = asyncio.run(evaluate(cdp_url, WAIT_SCRIPT))
        if not raw:
            print("FAIL: page returned nothing (JavaScript error?)")
            return 1
        data = json.loads(raw)
        print("websocket:", data["ws"])
        print("nodes:    ", data["nodes"])
        print("devices:  ", data["devices"])
        print("canvas:   ", "x".join(map(str, data["canvas"])), f"({data['colours']} colours sampled)")
        for name, sub in data["rows"][:12]:
            print("   ", name, "|", sub)
        if data["ws"] != "live":
            print("FAIL: WebSocket not connected")
            return 1
        if not data["devices"] or not data["rows"]:
            print("FAIL: no devices in the list")
            return 1
        if data["colours"] < 3:
            print("FAIL: canvas looks empty")
            return 1
        print("OK: the page shows live data and draws the map.")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())