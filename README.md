# RSSI-Locator

Find your own devices at home from their radio signal strength. Two or more
nodes (Raspberry Pi Pico 2 W, or any Linux box with Wi-Fi and Bluetooth) scan
BLE devices and Wi-Fi access points and report the RSSI to a small server.
The server turns signal strength into distances, distances into positions,
and shows everything live in the browser.

```
Node A (Pico 2 W) ---\
Node B (Pi 4 B)   ----+-- HTTP POST /ingest --> server (FastAPI) --WebSocket--> browser
Node C (optional) ---/                            no database
```

This is an RSSI **estimate**, not precise positioning. Expect 1 to 3 m indoors.

## Features

- Weighted least-squares trilateration over any number of nodes, with a
  rotated 95 % confidence ellipse per device.
- Kalman filter for positions: sharp fixes move a device, vague ones barely do.
- Clear status per device: located, seen by one node, out of range, readings
  disagree, too uncertain, not seen recently.
- Free node layout: enter node coordinates in the UI. A third node that is
  not on the line through the other two removes the mirror ambiguity.
- Nodes hear each other's BLE beacons, so the UI shows the measured node
  spacing and can take it over or calibrate the BLE model from it.
- One-click calibration: place a device at a known distance from a node and
  set "RSSI at 1 m" from the live reading.
- Rename and hide devices, filter and search, trail of the selected device.
- Raw readings in a ring buffer, downloadable as CSV.
- Optional shared token for `/ingest`.
- Responsive UI with dark and light theme.

## Layout of the repository

| Path | What |
|------|------|
| `server/app.py` | FastAPI app: `/ingest`, `/ws`, `/api/*`, static UI |
| `server/rssi/` | Core: filters, geometry, settings, live state (standard library only) |
| `server/static/` | Web UI (plain HTML, CSS, JavaScript, canvas) |
| `server/tests/` | Unit and API tests, `smoke.py` end-to-end test |
| `firmware/` | MicroPython node for the Pico 2 W |
| `pi-node/` | Linux node (`bleak` + `iw`) with systemd unit |
| `tools/` | Simulator, flash helper, headless browser check |
| `deploy/` | Deployment to a Raspberry Pi with venv and systemd |
| `docs/` | [Architecture](docs/architecture.md), [hardware](docs/hardware.md), [calibration](docs/calibration.md) |

## Quick start (no hardware)

```bash
cd server
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8099
```

In a second terminal:

```bash
server/.venv/bin/python tools/simulate_nodes.py --nodes A,B,C --devices 8
```

Open <http://127.0.0.1:8099/>.

## Tests

```bash
server/.venv/bin/python -m pytest server/tests firmware/tests pi-node   # everything
python3 server/tests/run.py                                             # without pytest
server/.venv/bin/python server/tests/smoke.py http://127.0.0.1:8099     # running server
server/.venv/bin/python tools/check_page.py http://127.0.0.1:8099       # UI in headless Chrome
```

GitHub Actions runs the unit tests, the smoke test and a MicroPython compile
check on every push.

## Running it on a Raspberry Pi

```bash
cp deploy/deploy.local.sh.example deploy/deploy.local.sh   # enter the Pi's address
bash deploy/deploy.sh                                       # copy, install, test, restart
bash deploy/deploy.sh status
```

The server then runs as the systemd service `rssi-locator` on port 8099 and
starts on boot. If the Pi has Wi-Fi and Bluetooth, it can measure as a node
too:

```bash
ssh pi@<pi> 'bash ~/rssi-locator/pi-node/install.sh'
```

Pico nodes: see [docs/hardware.md](docs/hardware.md).

## Node protocol

```json
POST /ingest
{"node": "A", "fw": "2.0.0",
 "ble":  [{"mac": "AA:BB:CC:DD:EE:FF", "rssi": -63, "name": "tag", "node_link": "B"}],
 "wifi": [{"bssid": "11:22:33:44:55:66", "rssi": -48, "ssid": "Home"}]}
```

- Lists hold only what was scanned in this cycle. A missing list means "not
  scanned", an empty one means "scanned, nothing found". A report without
  lists is a heartbeat.
- `node_link` marks the beacon of another node; it feeds the measured node
  spacing and never shows up as a device.
- The server stamps the time itself; node clocks are not trusted.
- With `RSSI_TOKEN` set on the server, nodes must send the header `X-Token`.

## Limits

- Wi-Fi scans only see access points, not Wi-Fi clients. Moving targets must
  send BLE (tags, beacons, phones, watches).
- RSSI varies by 5 to 10 dB from reflections, furniture and bodies. Most of
  that error is systematic, which is why the ellipse is not shrunk by
  averaging over time.
- With two nodes every fix has a mirror image. The UI shows the room side
  set in the settings and draws such ellipses dashed. A third node fixes it.
- Devices that randomise their BLE address show up as new devices regularly.
- Spacing matters most: nodes 45 cm apart give about 1.9 m mean error, 2 m
  apart about 1.1 m. See [calibration](docs/calibration.md).

## Security

The server is meant for a home network. Measurements stay in memory; only the
settings are written to `server/settings.json`. `/ingest` can require a token,
the UI and settings API have no login. Put a reverse proxy with TLS and
authentication in front of it before exposing it anywhere else.

## License

MIT, see [LICENSE](LICENSE).
