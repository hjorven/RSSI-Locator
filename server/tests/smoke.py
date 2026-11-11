"""End-to-end smoke test against a running server.

Runs the simulator for a few seconds and checks that devices get positions
through /api/state and that /ws pushes snapshots.

    python3 server/tests/smoke.py http://127.0.0.1:8099

The simulator uses its own node IDs (TEST-A, TEST-B) so it does not mix with
real nodes. Their devices disappear by themselves after drop_after. The test
needs the `websockets` package (installed with uvicorn[standard] or alone).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

SIMULATOR = Path(__file__).resolve().parents[2] / "tools" / "simulate_nodes.py"
TEST_NODES = ("TEST-A", "TEST-B")


def get_json(url: str):
    with urllib.request.urlopen(url, timeout=5) as resp:
        return json.loads(resp.read().decode())


async def check_websocket(base: str, messages: int = 3) -> None:
    import websockets

    uri = base.replace("http://", "ws://").replace("https://", "wss://") + "/ws"
    async with websockets.connect(uri, open_timeout=5) as ws:
        for _ in range(messages):
            payload = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
            assert {"devices", "nodes", "settings", "links"} <= set(payload), payload.keys()
    print(f"websocket ok: {messages} snapshots, {len(payload['devices'])} devices in the last one")


def main() -> int:
    base = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099").rstrip("/")
    print("healthz:", get_json(base + "/healthz"))
    proc = subprocess.Popen(
        [sys.executable, str(SIMULATOR), "--url", base + "/ingest", "--speed", "3", "--seed", "1",
         "--nodes", ",".join(TEST_NODES), "--duration", "30"]
    )
    try:
        asyncio.run(check_websocket(base))
        deadline = time.time() + 15
        while time.time() < deadline:
            time.sleep(1.0)
            state = get_json(base + "/api/state")
            # Only count simulator devices; real nodes may be sending too.
            ours = [d for d in state["devices"] if {s["node"] for s in d["sources"]} >= set(TEST_NODES)]
            placed = [d for d in ours if d["ok"]]
            links = [l for l in state["links"] if l["observer"] in TEST_NODES]
            print(f"nodes={len(state['nodes'])} devices={len(state['devices'])} test={len(ours)} "
                  f"located={len(placed)} links={len(links)}")
            if placed and links:
                for d in placed[:3]:
                    print(f"  {d['label']}: ({d['x']}, {d['y']}) m, ellipse {d['a']} x {d['b']} m")
                print("OK: devices are located and node beacons are seen.")
                return 0
        print("FAIL: no located test devices or no node links")
        return 1
    finally:
        proc.terminate()
        with contextlib.suppress(Exception):
            proc.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
