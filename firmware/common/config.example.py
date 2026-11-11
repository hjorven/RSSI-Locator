# Node configuration. Copy to config.py and edit:
#
#   cp firmware/common/config.example.py firmware/common/config.py
#
# config.py is in .gitignore and must never be committed (Wi-Fi password).

# Identity: one letter per node. A at the origin, B on the x axis, C above.
NODE_ID = "A"

# Wi-Fi
WLAN_SSID = "YOUR_WIFI"
WLAN_PASSWORD = "YOUR_PASSWORD"
WLAN_CONNECT_S = 20          # seconds to wait for a connection

# Server
SERVER_HOST = "192.168.1.20"
SERVER_PORT = 8099
SERVER_PATH = "/ingest"
API_TOKEN = ""               # same as RSSI_TOKEN on the server, empty = none

# Scanning
BLE_SCAN_MS = 3000           # BLE scan window per cycle
WIFI_SCAN_EVERY = 3          # Wi-Fi scan every n cycles (takes about 2 s)

# Beacon: lets the other nodes measure their distance to this one.
BEACON_ADVERTISE = True
BEACON_NAME = "RSSI-Node-A"

# Hardware watchdog (resets the board after 8 s without progress). Leave it
# off while you work on the board: it also fires when mpremote stops main.py.
WATCHDOG = False

LOG_EVERY = 20               # status line on the serial console every n cycles
