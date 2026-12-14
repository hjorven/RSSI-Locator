<p align="center">
  <img src="docs/banner.svg" alt="RSSI-Locator: Finds devices at home from their radio signal, using two or more Pico boards." width="100%">
</p>

<p align="center">
  <a href="https://jorven.de">jorven.de</a> ·
  <a href="#run-locally">Run locally</a>
</p>

Finds devices at home from their radio signal, using two or more Pico boards.
Each node (a Raspberry Pi Pico 2 W, or any Linux box with Wi-Fi and
Bluetooth) scans for BLE devices and Wi-Fi access points and sends the
signal strength (RSSI) to a small Python server. The server turns signal
strength into distances, distances into a position with an error ellipse, and
draws the result on a floor map in the browser.

```text
Node A (Pico 2 W) ---\
Node B (Pi 4 B)   ----+-- HTTP POST /ingest --> server (FastAPI) --WebSocket--> browser
Node C (optional) ---/                            no database
```

It is an estimate, not precise positioning: expect 1 to 3 m indoors.

## Features

- Works with any number of nodes from two upwards. A third node off the line
  of the first two removes the mirror image that two nodes always leave.
- Every position comes with a 95 % confidence ellipse. Fixes whose ellipse
  reaches more than 6 m from the dot (default) are hidden unless "uncertain"
  is ticked.
- Six states per device, so a missing dot always has a reason: located, seen
  by one node, out of range, readings disagree, too uncertain, not seen
  recently.
- Pico nodes send a BLE beacon. The other nodes hear it, and the UI shows the
  measured node spacing next to the one you entered.
- Calibration from the UI: put a device at a known distance from a node and
  press "Set RSSI at 1 m".
- Rename, hide and search devices, filter by BLE or Wi-Fi, follow the trail
  of one device, download the last raw readings as CSV. Dark and light theme.
- A simulator for nodes and moving devices, so the whole system runs without
  hardware.

## The hard part

A single RSSI reading jumps by 5 to 10 dB when someone walks past, so the
hard part was giving every position an honest error estimate. The server
keeps the last 7 readings per device and node and uses their median, with
the spread (MAD) as the noise. `solve_position` in
[`server/rssi/geometry.py`](server/rssi/geometry.py) starts from both circle
intersections of the widest node pair and from a linear solution, refines
each with Gauss-Newton, keeps the best one and returns its covariance as the
ellipse on the map; [`server/tests/test_geometry.py`](server/tests/test_geometry.py)
checks that covariance against 600 simulated fixes. A Kalman filter smooths
the dot but does not shrink the ellipse, because I found that errors from
walls and furniture are systematic and do not average out over time.

## Tech stack

- Python 3.11+, FastAPI and uvicorn for the server. The maths in
  `server/rssi/` uses only the standard library (no numpy).
- Plain HTML, CSS and JavaScript with a canvas for the UI, live over a
  WebSocket.
- MicroPython on the Pico 2 W, with no extra libraries on the board.
- Linux node: Python with `bleak` for BLE and `iw` for Wi-Fi scans.
- No database: readings stay in memory, only settings are saved to
  `server/settings.json`.
- Runs on a Raspberry Pi with a venv and systemd. GitHub Actions runs the
  tests on every push.

## Run locally

Requirements: Python 3.11 or newer. No hardware needed: the simulator plays
three nodes and eight devices.

```bash
git clone https://github.com/hjorven/RSSI-Locator.git
cd RSSI-Locator/server
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8099
```

In a second terminal, from the repository root:

```bash
server/.venv/bin/python tools/simulate_nodes.py --nodes A,B,C --devices 8
```

Then open <http://127.0.0.1:8099/>.

### With real hardware

1. Run the server on a machine in your home network, for example a
   Raspberry Pi:

   ```bash
   cp deploy/deploy.local.sh.example deploy/deploy.local.sh   # enter the Pi's address
   bash deploy/deploy.sh                                       # copy, install, test, restart
   bash deploy/deploy.sh status
   ```

   The server then runs as the systemd service `rssi-locator` on port 8099
   and starts on boot. A Pi with Wi-Fi and Bluetooth can measure as a node
   too: `ssh pi@<pi> 'bash ~/rssi-locator/pi-node/install.sh'`.

2. Flash MicroPython onto each Pico 2 W, write its `config.py` and copy the
   firmware with `bash tools/flash_node.sh`.
3. Place the nodes, enter their positions on the Nodes tab and calibrate.

Parts list, flashing, node placement and troubleshooting:
[`docs/hardware.md`](docs/hardware.md). Calibration:
[`docs/calibration.md`](docs/calibration.md).

## Tests

```bash
server/.venv/bin/python -m pytest server/tests firmware/tests pi-node   # unit and API tests
python3 server/tests/run.py                                             # server tests without pytest
server/.venv/bin/python server/tests/smoke.py http://127.0.0.1:8099     # against a running server
server/.venv/bin/python tools/check_page.py http://127.0.0.1:8099       # UI in headless Chrome
```

GitHub Actions runs the unit tests, the smoke test and a MicroPython compile
check on every push.

## Project structure

```text
RSSI-Locator/
├── server/
│   ├── app.py         FastAPI app: /ingest, /ws, /api/*, serves the UI
│   ├── rssi/          filters, geometry, settings, live state (standard library only)
│   ├── static/        web UI (HTML, CSS, JavaScript, canvas)
│   └── tests/         unit and API tests, smoke.py end-to-end test
├── firmware/          MicroPython node for the Pico 2 W, config.example.py
├── pi-node/           Linux node (bleak + iw) with its systemd unit
├── tools/             node simulator, flash helper, headless UI check
├── deploy/            deployment to a Raspberry Pi (rsync, venv, systemd)
└── docs/              architecture and node protocol, hardware, calibration
```

The node protocol (`POST /ingest`) and the security notes are in
[`docs/architecture.md`](docs/architecture.md). The server is meant for a
home network: the UI has no login.

## License

Released under the [MIT License](LICENSE).

---

<p align="center"><sub>Made in Berlin by <a href="https://jorven.de">Jorven</a></sub></p>
