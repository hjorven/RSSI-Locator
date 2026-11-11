# Architecture

How a reading becomes a dot on the map, and where each step lives.

```
 node                      server/app.py                 server/rssi/                         browser
 ----                      -------------                 ------------                         -------
 scan BLE / Wi-Fi  --POST /ingest-->  validate  --> Locator.ingest()  (locator.py)
                                                       per device and node: RssiFilter (median window)
                                                       node beacons -> Link (measured spacing)
                                                       raw ring buffer (CSV)

                          ticker, PUSH_HZ (2 Hz)  --> Locator.recompute()
                                                       RSSI -> distance        (geometry.rssi_to_distance)
                                                       sigma -> distance sigma (geometry.distance_sigma)
                                                       solve_position()        weighted LSQ + covariance
                                                       status checks           too_far / conflict / uncertain
                                                       PositionKalman          smoothed x, y
                                                  --> Locator.snapshot()  --WebSocket /ws-->  static/app.js
```

## Modules

| File | Responsibility |
|------|----------------|
| `server/app.py` | HTTP and WebSocket endpoints, the tick task, saving settings. No maths. |
| `server/rssi/filters.py` | `median`, `mad_sigma`, `RssiFilter` (sliding window), `PositionKalman`. |
| `server/rssi/geometry.py` | Log-distance model, circle intersection, linear trilateration (start value), `solve_position` (Gauss-Newton with Levenberg damping), confidence ellipse, default node layout. |
| `server/rssi/settings.py` | `Settings` dataclass with validation, clamping, atomic save and tolerant load. |
| `server/rssi/locator.py` | Live state: nodes, devices, links, raw buffer; status logic; snapshot for the UI. |
| `server/static/` | UI. `app.js` keeps view state, trails and DOM rows; it only ever reads the snapshot and posts to `/api/*`. |

## Positioning in detail

1. **Smoothing.** Each (device, node) pair keeps the last `rssi_window`
   readings. The median is the RSSI, the MAD (scaled to sigma, at least
   `min_sigma_rssi`) is its spread.
2. **Distance.** `d = 10 ^ ((RSSI_1m - RSSI) / (10 n))` with separate
   parameters for BLE and Wi-Fi. Its sigma follows from error propagation:
   `sigma_d = ln(10) / (10 n) * d * sigma_rssi`.
3. **Selection.** Readings older than `stale_after` are ignored. Distances
   beyond `max_distance` are dropped: such a signal only says "far away".
4. **Fix.** `solve_position` minimises `sum(((|p - n_i| - d_i) / sigma_i)^2)`.
   It starts from both circle intersections of the widest node pair and from
   the linear solution, refines each, and keeps the best. The covariance is
   `(J^T W J)^-1` at the solution.
5. **Checks.** `chi2 > 9` means the distances contradict the layout
   (`conflict`). A 95 % ellipse with a semi-axis above `max_uncertainty` is
   `uncertain`. Both stay off the map unless "uncertain" is ticked.
6. **Smoothing the position.** A Kalman filter with a random-walk model
   (`motion_speed` in m/s) takes the fix and its covariance, but only when new
   readings arrived. The displayed ellipse is the one of the single fix: room
   effects are systematic and do not average out.
7. **Mirror.** With two nodes, or all nodes on one line, the fix is mirrored
   onto `room_side` of the line and marked `mirrored`.

## Node layout

`settings.nodes` holds saved coordinates. Other nodes are placed by
`auto_layout`: first at the origin, second at `(node_distance, 0)`, third on
top of an equilateral triangle, further ones on a circle. Unsaved nodes leave
the layout after `drop_after` seconds of silence, so simulator runs do not
linger.

## State and persistence

Only `server/settings.json` is written (atomically). It holds the model,
limits, node positions, device names and the hidden list. A broken file is
logged and left alone; the server then runs on defaults.

## Tests

| Suite | Covers |
|-------|--------|
| `server/tests/test_filters.py` | median, MAD, window, Kalman |
| `server/tests/test_geometry.py` | model, intersections, solver incl. a Monte Carlo check of the covariance |
| `server/tests/test_settings.py` | validation, save and load |
| `server/tests/test_locator.py` | status logic, layout, links, calibration, snapshot |
| `server/tests/test_api.py` | endpoints, token, WebSocket (needs httpx) |
| `firmware/tests/` | firmware parsing and request format under CPython with stubs |
| `pi-node/test_node.py` | `iw` parser, BLE window, payload |
| `server/tests/smoke.py` | simulator against a running server |
| `tools/check_page.py` | UI in headless Chrome |
