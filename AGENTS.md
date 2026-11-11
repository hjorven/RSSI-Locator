# AGENTS.md - RSSI-Locator

Nodes (Pico 2 W with MicroPython, or Linux with bleak + iw) post RSSI readings
to a FastAPI server, which estimates positions and pushes them to a browser
UI over a WebSocket. See `docs/architecture.md` for the data flow.

## Rules

- Language: English and ASCII for code, comments, UI, docs and commit messages.
- Server: Python 3.11+, FastAPI + uvicorn, no database. Measurements stay in
  memory; only `server/settings.json` is written (gitignored, excluded from
  rsync). No heavy dependencies (no numpy, no scipy).
- Every calculation in `server/rssi/` has unit tests in `server/tests/`, and
  the tests run without a server.
- Firmware: MicroPython, no extra libraries on the board, configuration only
  in `firmware/common/config.py` (gitignored). New config keys need a default
  via `getattr` so old configs keep working. Never commit Wi-Fi passwords.
- Linux node: standard library plus `bleak`. Configuration via arguments and
  `Environment=` in the unit.
- No Docker on the Pi; venv + systemd via `deploy/`.
- Units: metres, dBm, Unix seconds.
- Comments explain why, not what.

## Commands

| Command | Checks |
|---------|--------|
| `server/.venv/bin/python -m pytest server/tests firmware/tests pi-node` | all unit and API tests |
| `python3 server/tests/run.py` | server tests without pytest |
| `server/.venv/bin/python server/tests/smoke.py <URL>` | ingest, WebSocket, positioning against a running server |
| `server/.venv/bin/python tools/check_page.py <URL>` | UI in headless Chrome |
| `mpy-cross firmware/node/main.py` | firmware compiles for MicroPython |

After changes to `server/app.py` or `server/static/` run all of the above
against a local server fed by `tools/simulate_nodes.py`.

## Local run

```bash
cd server && python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8099
server/.venv/bin/python tools/simulate_nodes.py --nodes A,B,C
```

## Deployment

```bash
bash deploy/deploy.sh            # tests, rsync, venv, systemd restart
bash deploy/deploy.sh status
ssh pi@<pi> 'bash ~/rssi-locator/pi-node/install.sh'   # Pi as node B
```

## Protocol

`POST /ingest` with `{"node", "fw", "ble"?, "wifi"?}`. Lists hold only the
current scan; a missing list means "not scanned". `node_link` on a BLE entry
marks another node's beacon. See the README for the full format.
