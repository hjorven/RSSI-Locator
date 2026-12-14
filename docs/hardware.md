# Hardware and flashing

No soldering: every node is a board on a USB cable.

## What you need

| Part | How many | Notes |
|------|----------|-------|
| Raspberry Pi Pico 2 W | 1 per node, at least 2 | Must be the W version (radio module with antenna). The version with pre-soldered headers works the same. |
| Micro-USB cable | 1 per Pico | A data cable for flashing; any cable for power later. |
| USB power supply, 5 V | 1 per Pico | A phone charger is enough. A power bank works for tests but may switch off at the Pico's low draw. |
| Server | 1 | Any machine with Python 3.11+ on the same network. `deploy/` targets a Raspberry Pi. |
| Raspberry Pi 4 B | optional | Can run the server and act as a node at the same time (built-in Wi-Fi and Bluetooth). |
| Tape measure | 1 | Node positions are entered in metres. |
| BLE beacon or tag | optional | Fixed transmit power makes calibration easier than with a phone. |

The Pico 2 W only speaks 2.4 GHz Wi-Fi, so the network it joins needs a
2.4 GHz band, and its Wi-Fi scans see 2.4 GHz access points only.

## Setup order

1. Start the server and check that it answers:
   `curl http://<server>:8099/healthz` answers with JSON that starts with
   `{"ok":true`.
2. Flash MicroPython onto each Pico ([below](#flash-micropython)).
3. Write one `config.py` per Pico and copy it with `tools/flash_node.sh`
   ([below](#configure-and-copy)).
4. Place the nodes ([below](#placing-the-nodes)), measure antenna to antenna
   and enter the positions on the Nodes tab.
5. Calibrate ([calibration.md](calibration.md)).

Steps 2 and 3 run on a computer with USB; the nodes then only need power.

## Nodes

| Node | Hardware | Code | Config |
|------|----------|------|--------|
| Pico | Raspberry Pi Pico 2 W, MicroPython 1.25 or newer (first release with an `RPI_PICO2_W` build) | `firmware/node/main.py` | `firmware/common/config.py` |
| Linux | Raspberry Pi 4 B (or any Linux with Wi-Fi and BlueZ) | `pi-node/node.py` | `Environment=` in `rssi-node.service` |

The node IDs decide the default layout: sorted by ID, the first node sits at
the origin, the second on the x axis. Saved positions on the **Nodes** tab
override that.

## Pico 2 W

### Flash MicroPython

1. Hold **BOOTSEL** and plug in the USB cable. A drive called `RP2350`
   appears.
2. Download the firmware for **RPI_PICO2_W** (with "W") from
   <https://micropython.org/download/RPI_PICO2_W>.
3. Copy the `.uf2` file to the drive. The board restarts by itself.
4. Check:
   ```bash
   mpremote connect list
   mpremote exec "import network, bluetooth; print('radio ok')"
   ```

`os.uname().machine` names the firmware build, not the board. A Pico 2 W
running a build without radio (for example `RPI_PICO2`) reports itself as a
"Pico 2" and has no `network` module. Only trust the check after flashing
`RPI_PICO2_W`. Ways to tell the boards apart regardless of firmware: the
print on the board (`PICO 2 W`) and the radio module with its antenna.

### Configure and copy

```bash
cp firmware/common/config.example.py firmware/common/config.py
$EDITOR firmware/common/config.py        # NODE_ID, WLAN_SSID, WLAN_PASSWORD, SERVER_HOST
bash tools/flash_node.sh                 # checks the board, copies, shows the log
```

`config.py` is in `.gitignore`. For a second Pico change `NODE_ID` and
`BEACON_NAME` and run the script again.

Expected log:

```
[A] firmware 2.0.0, 3.4.0; MicroPython v1.29.0 ...
[A] beacon on: RSSI-Node-A
[A] Wi-Fi up: HOME, IP 192.168.1.30
[A] cycle 20: 14 BLE, sent ok, free 412345
```

The on-board LED toggles on every successful report.

### Optional settings

| Key | Effect |
|-----|--------|
| `API_TOKEN` | sent as `X-Token`, must match `RSSI_TOKEN` on the server |
| `WATCHDOG` | hardware watchdog, resets the board after 8 s without progress. Leave it off while working on the board: it also fires when `mpremote` interrupts `main.py`. |
| `WIFI_SCAN_EVERY` | Wi-Fi scan every n cycles (each takes about 2 s) |
| `BLE_SCAN_MS` | BLE scan window per cycle |

### Pitfalls found on real hardware

- `bluetooth.ble` no longer exists; the instance comes from `BLE()`.
- `wlan.scan()` takes no argument on rp2 and returns tuples
  `(ssid, bssid, security, rssi, ?, channel)`.
- Variables assigned in an IRQ handler need `global` in every function that
  assigns them, otherwise the main loop waits on a local copy.
- Right after DHCP the first TCP connect sometimes times out; `post` retries
  once.
- BLE and Wi-Fi scans never overlap; the CYW43 driver does not cope well with
  both at once.

### Without root on the development machine

```bash
echo 'SUBSYSTEM=="tty", ATTRS{idVendor}=="2e8a", MODE="0666"' | sudo tee /etc/udev/rules.d/99-pico.rules
sudo udevadm control --reload-rules
```

## Placing the nodes

- **Spacing first.** About half the largest distance you want to measure.
  Nodes 45 cm apart are useless; for a whole flat use opposite corners. The
  numbers are in [calibration.md](calibration.md#1-node-spacing-the-most-important-value).
- **Three nodes, not on one line.** Two nodes always leave a mirror image; a
  third node off their line removes it.
- **Same height, same orientation.** Put all boards at about the same height
  with the antenna end (the end opposite the USB socket) pointing the same way.
  Different antenna orientations show up as a constant offset in RSSI.
- **Keep metal and water away from the antenna.** Radiators, fridges, mirrors
  and fish tanks weaken or reflect the signal. A shelf edge is better than
  the floor behind a sofa.
- **Fix the boards in place.** Moving a node after entering its position
  shifts every fix. A bit of tape or a small case is enough.
- **Line of sight between nodes.** It helps the measured spacing on the Nodes
  tab; walls between them make it read too far.

## Troubleshooting

What the serial log says (`mpremote connect <port> repl`, or the 15 s
start-up log that `tools/flash_node.sh` prints) and what to do about it.

| Log line or symptom | Cause | Fix |
|---------------------|-------|-----|
| `ERROR: the board has no network module` (flash script) | Pico 2 without W, or firmware `RPI_PICO2` instead of `RPI_PICO2_W` | On a Pico 2 W, flash the `RPI_PICO2_W` build. A Pico 2 without W cannot be a node. |
| `WARNING: no bluetooth, Wi-Fi scan only` (firmware) or `WARNING: no bluetooth module` (flash script) | Firmware build without Bluetooth | Flash the current `RPI_PICO2_W` build. |
| `no Wi-Fi connection to <SSID>` | Wrong SSID or password, or the network has no 2.4 GHz band | Fix `config.py`, run the flash script again. The node tries again about every 30 s (20 s connect timeout plus 10 s pause). |
| `send failed: ...` | Server not reachable: wrong `SERVER_HOST`, server stopped, firewall on port 8099 | Check `curl http://<server>:8099/healthz` from another machine. A fixed IP address for `SERVER_HOST` is the safe choice. |
| `server says 401` | Token mismatch | `API_TOKEN` in `config.py` must equal `RSSI_TOKEN` on the server. |
| `server says 404` | Wrong `SERVER_PATH` | Leave it at `/ingest`. |
| `server says 422` | Server rejected the report format | Usually server and firmware from different versions; update both from the same commit. |
| `beacon off: ...` | Advertising failed | Other nodes cannot measure the spacing to this one. Positioning still works. |
| LED never toggles | No report accepted yet | Read the log; the LED toggles only on HTTP 2xx. |
| Board resets every few seconds | `WATCHDOG = True` while `mpremote` holds the board | Set `WATCHDOG = False` while working on it. |
| Node shows offline in the UI | No report within "Node offline after" (default 12 s), usually failed sends with back-off | Check the log for `send failed` or `server says`. Keep the setting above about 6 s; a lower `BLE_SCAN_MS` gives shorter cycles. |

## Raspberry Pi as a node

The Pi 4 B has Wi-Fi (`wlan0`) and Bluetooth on board. With the server
deployed:

```bash
ssh pi@<pi> 'bash ~/rssi-locator/pi-node/install.sh'
ssh pi@<pi> 'sudo journalctl -u rssi-node -f'
```

The service runs as node `B` and posts to the server on the same Pi. Change
ID, interface or URL with `sudo systemctl edit rssi-node`:

```ini
[Service]
Environment=NODE_ID=C
```

`iw` needs `CAP_NET_ADMIN` to scan, which the unit grants; `bleak` talks to
BlueZ over D-Bus without extra rights. The Pi stays on Ethernet and only uses
`wlan0` for measuring, so it needs no Wi-Fi credentials.

The unit file assumes user `pi` and the code in `/home/pi/rssi-locator`.
For another user or path, change `User=`, `Group=`, `WorkingDirectory=`,
`ExecStart=` and `ReadWritePaths=` in `pi-node/rssi-node.service` in your
checkout, before `deploy.sh` copies it (`rsync --delete` would overwrite an
edit made on the Pi). A Linux node on a different machine than the server
needs `Environment=NODE_URL=http://<server>:8099/ingest`.

A Linux node cannot advertise a beacon, but it does report the beacons of Pico
nodes it hears.

## Token

To require a token on `/ingest`, create `/etc/default/rssi-locator` on the
Pi (mode 600):

```
RSSI_TOKEN=some-long-random-string
```

Both systemd units read it. Put the same value into `API_TOKEN` in the Pico
config, then restart both services.
