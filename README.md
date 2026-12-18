# ROOK WX · Community Edition

A retired Raspberry Pi 4 and a first-generation iPad mini became a desktop weather radar for $0 in additional hardware. I built the original with AI assistance and tested it on a segmented home network. The Pi processes the images so older tablets can share the feed.

## Dashboard preview

![ROOK WeatherWatch dashboard showing the Bartlett regional precipitation display, weather observation, radar controls, legend, CyberByKris branding, and personal quote](docs/images/rook-wx-dashboard.png)

*ROOK WeatherWatch — Raspberry Pi-hosted environmental monitoring with NOAA weather data integration, interactive radar visualization and browser-based display clients.*

This authentic dashboard capture shows public weather data in the Bartlett regional context. Its timestamp identifies the displayed observation period; it is not a statement of current conditions. The live application displays measured public radar observations, while its rotating sweep is decorative.

## How it works

The Pi downloads a national radar mosaic, crops 50- and 100-mile views and keeps up to 13 five-minute frames in memory. A separate worker checks nearby weather stations every five minutes. When a report has no temperature, it checks recent observations and a backup station. Each browser controls its own playback, range, sweep and legend.

~~~mermaid
flowchart TD
  I[Iowa Environmental Mesonet] --> R[Pi radar processing]
  N[National Weather Service] --> T[Station selection]
  R --> S[Local HTTP server]
  T --> S
  S --> A[Desk tablet]
  S --> B[Second browser]
~~~

## First run

Use Python 3.11 or newer and internet access. In the project folder on Raspberry Pi OS Lite or Debian:

~~~sh
sudo apt install python3-venv tzdata
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest -v
.venv/bin/python weatherwatch.py
~~~

Open http://127.0.0.1:8080/ on the host. For a headless Pi, append --bind followed by the Pi's LAN IPv4 address to the last command. Browse to that address on port 8080. Keep this unauthenticated HTTP service on a trusted network and restrict access to intended devices. Avoid public port forwarding. For landscape display on older iPads, add the page to the Home Screen.

## Make it yours

Copy config.example.json to config.json and restart after edits. Git ignores the local file. Connected clients can see display fields.

- Set location, decimal longitude and latitude, and an IANA time zone. Both ranges must fit within the contiguous US radar grid. Distances are approximate.
- List four-character station IDs in preferred order. Find nearby stations via the [NWS API](https://www.weather.gov/documentation/services-web-api).
- Each city row contains name, longitude, latitude, horizontal label offset and vertical label offset in pixels. A negative horizontal offset puts text on the left. Replace the example cities when moving the center.
- Customize the quotes and signature. Use an empty array and empty signature to omit personal text. Quotes rotate once a minute.

## Start on boot

From the project directory with the virtual environment installed, run as the account that will own the service. Use a path without spaces and a reserved LAN address.

~~~bash
read -r -p 'Pi LAN IPv4 address: ' bind_ip
sudo tee /etc/systemd/system/rook-wx.service >/dev/null <<UNIT
[Unit]
Description=ROOK WX
Wants=network-online.target
After=network-online.target
[Service]
User=$(id -un)
WorkingDirectory=$PWD
ExecStart=$PWD/.venv/bin/python -u $PWD/weatherwatch.py --bind $bind_ip
Restart=on-failure
RestartSec=10
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now rook-wx
~~~

## Checks and limits

Check /status for observation times. Run **journalctl -u rook-wx -n 30** for download errors. Allow several minutes for history to load. A stale flag appears when the newest frame exceeds 20 minutes. Temperatures expire after 90 minutes. A blank scope can indicate missing coverage. Use official warnings for safety decisions.

The original ran on a Pi 4 with 2 GB RAM and iOS 9.3.5 Safari. This configurable edition has offline tests. National downloads can consume substantial bandwidth.

## Credits

Kris Boehm · CyberByKris. The MIT license applies to the software only. CyberByKris branding and the ROOK WX emblem are excluded from the MIT license grant; their provenance and authorized uses are recorded in the [ROOK WX Branding Notice](BRANDING.md). Third-party feeds retain their own terms.

- [IEM NEXRAD mosaics](https://mesonet.agron.iastate.edu/docs/nexrad_mosaic/) and [reflectivity palette](https://mesonet.agron.iastate.edu/GIS/rasters.php?rid=2)
- [NWS observations](https://www.weather.gov/documentation/services-web-api) and [usage guidance](https://www.weather.gov/disclaimer)
