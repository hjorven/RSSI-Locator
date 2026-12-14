# Calibration

Without calibration the metres on the map are only a rough scale. Three
things matter, in this order: node spacing, `RSSI at 1 m`, path loss `n`.

## 1. Node spacing: the most important value

The spacing between the nodes decides the accuracy more than everything else.
Mean position error with 3 dB noise, two nodes:

| Spacing | device 1 m away | 2 m | 4 m | Verdict |
|---------|----------------:|----:|----:|---------|
| 0.45 m | 0.58 m | 1.29 m | 3.74 m | useless |
| 1.5 m | 0.37 m | 0.70 m | 2.48 m | good for 1 to 2 m |
| 2.0 m | 0.85 m | 0.31 m | 2.18 m | good for 1 to 3 m |
| 3.0 m | 1.84 m | 0.73 m | 1.40 m | good for 2 to 5 m |
| 4.0 m | 2.83 m | 1.70 m | 0.62 m | good from 4 m |

The reason is geometric: with nodes close together the two distance circles
are nearly the same and the intersection can slide in any direction. Rule of
thumb: **spacing about half the largest distance you want to measure.** For a
whole flat, put the nodes in opposite corners.

Measure antenna to antenna and enter the coordinates on the **Nodes** tab.
Keep the nodes at the same height with the antennas facing the same way.

A third node that is not on the line through the first two removes the mirror
ambiguity and improves the fix more than any parameter tweak.

### Measured spacing

Pico nodes advertise a BLE beacon (`BEACON_ADVERTISE = True`). Every node that
hears it reports the RSSI, and the **Nodes** tab shows "B hears A at -62 dBm,
about 1.9 m (layout: 2.0 m)". Two buttons:

- **Use measured spacing** moves the target node along the line from the
  observer to the measured distance. Useful as a first guess.
- **Calibrate BLE from layout** trusts the tape measure and sets
  `RSSI at 1 m, BLE` so the model matches it.

Node radios differ, so treat both as a starting point.

## 2. RSSI at 1 m and n

Fastest way: put a device (best a BLE beacon with fixed transmit power) at a
measured distance from one node, wait about 10 seconds, select it in the
device list and press **Set RSSI at 1 m** with that distance. The server
computes `RSSI_1m = RSSI + 10 n log10(d)`.

To get `n` as well, measure at two distances:

```
n = (RSSI_near - RSSI_far) / (10 * log10(d_far / d_near))
```

Example: -60 dBm at 1 m, -78 dBm at 4 m gives `n = 18 / 6.02 = 3.0`, typical
for a flat. About 2 in open space.

## 3. Filters and limits

| Setting | Meaning | Default |
|---------|---------|---------|
| RSSI window | readings per median | 7 |
| Max. walking speed | Kalman process noise; lower is smoother but slower | 0.7 m/s |
| Min. RSSI sigma | lower bound for the RSSI spread | 3 dB |
| Max. distance | distances beyond are dropped | 12 m |
| Max. uncertainty | larger ellipses stay off the map | 6 m |
| Reading stale after | older readings are ignored | 10 s |
| Device dropped after | silent devices are removed | 120 s |
| Node offline after | node shown offline | 12 s |

A Pico needs up to about 6 s per cycle when a Wi-Fi scan is due, so keep
"Node offline after" above that.

## 4. Check the result

Put a beacon at 3 to 5 known points, let each run for a minute and note the
error. 1 to 3 m is realistic. If the error always points the same way, `n`
is off or the nodes' antennas differ.

## Where the values live

Settings are stored in `server/settings.json` and survive restarts and
deployments (`deploy.sh` excludes the file from `rsync --delete`). A broken
file is logged and left untouched; the server runs on defaults until a
setting is saved again.

## Limits

The ellipse comes from the RSSI spread of the recent readings. It does not
cover reflections (RSSI too strong), shielding by walls and furniture (too
weak) or different antennas. Treat it as a lower bound, especially for weak
signals.

- Wi-Fi scans only see access points, not Wi-Fi clients. Moving targets must
  send BLE (tags, beacons, phones, watches).
- RSSI varies by 5 to 10 dB from reflections, furniture and bodies. Most of
  that error is systematic, which is why the ellipse is not shrunk by
  averaging over time.
- With two nodes every fix has a mirror image. The UI shows the room side
  set in the settings and draws such ellipses dashed. A third node fixes it.
- Devices that randomise their BLE address show up as new devices regularly.
- Spacing matters most: nodes 45 cm apart give about 1.9 m mean error, 2 m
  apart about 1.1 m. See [section 1](#1-node-spacing-the-most-important-value).
