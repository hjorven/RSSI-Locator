# Hardware and flashing

## Nodes

| Node | Hardware | Code | Config |
|------|----------|------|--------|
| Pico | Raspberry Pi Pico 2 W, MicroPython 1.22 or newer | `firmware/node/main.py` | `firmware/common/config.py` |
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
