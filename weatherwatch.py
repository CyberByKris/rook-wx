#!/usr/bin/env python3
"""Serve local IEM NEXRAD radar to the WeatherWatch display."""
import argparse
import html
import re
from pathlib import Path
import io
import json
import math
import threading
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.client import IncompleteRead, RemoteDisconnected
from time import sleep
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from zoneinfo import ZoneInfo

from PIL import Image

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
if not CONFIG_PATH.exists():
    CONFIG_PATH = ROOT / "config.example.json"
CONFIG = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
CENTER = (float(CONFIG["longitude"]), float(CONFIG["latitude"]))
if not (-126 < CENTER[0] < -65 and 23 < CENTER[1] < 50):
    raise ValueError("Choose a center inside the contiguous US radar grid")
CITIES = [(CONFIG["location"].split(",")[0], *CENTER, 7, -5)] + CONFIG["cities"]
if not CONFIG["stations"] or any(not re.fullmatch("[A-Z0-9]{4}", key) for key in CONFIG["stations"]):
    raise ValueError("Use four-character NWS station IDs")
RANGES = (50, 100)
SIZE = 500
ARCHIVE = "https://mesonet.agron.iastate.edu/archive/data"
UTC = timezone.utc
LOCAL_ZONE = ZoneInfo(CONFIG["timezone"])
# Published IEM CONUS N0Q world file for current and recent archived frames.
CONUS_GRID = (0.005, 0.0, 0.0, -0.005, -126.0, 50.0)


def fetch(url, limit):
    request = Request(url, headers={"User-Agent": "ROOK-WX/1.0 (https://github.com/CyberByKris/rook-wx)"})
    with urlopen(request, timeout=35) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Radar response exceeded the expected size")
    return data


def fetch_radar(url):
    for attempt in range(2):
        try:
            return fetch(url, 16 * 1024 * 1024)
        except (TimeoutError, IncompleteRead, RemoteDisconnected, ConnectionResetError) as exc:
            if attempt:
                raise
            print(f"Radar download interrupted: {exc}. Retrying in 5 seconds.", flush=True)
            sleep(5)


def radar_extent(miles):
    longitude, latitude = CENTER
    dy = miles * 1.609344 / 111.195
    dx = dy / math.cos(math.radians(latitude))
    return longitude - dx, latitude - dy, longitude + dx, latitude + dy


def city_markers(miles):
    west, south, east, north = radar_extent(miles)
    center = SIZE / 2
    markers = []
    for name, longitude, latitude, dx, dy in CITIES:
        x = (longitude - west) * SIZE / (east - west)
        y = (north - latitude) * SIZE / (north - south)
        if math.hypot(x - center, y - center) < center - 2:
            markers.append([name, round(x, 1), round(y, 1), dx, dy])
    return markers


def radar_images(frame, world):
    step_x, rotate_y, rotate_x, step_y, first_x, first_y = world
    if rotate_x or rotate_y or step_x <= 0 or step_y >= 0:
        raise ValueError("Unsupported radar grid")
    result = {}
    for miles in RANGES:
        west, south, east, north = radar_extent(miles)
        left = (west - first_x) / step_x + 0.5
        right = (east - first_x) / step_x + 0.5
        top = (north - first_y) / step_y + 0.5
        bottom = (south - first_y) / step_y + 0.5
        if not (0 <= left < right <= frame.width and 0 <= top < bottom <= frame.height):
            raise ValueError("Range falls outside the radar grid")
        tile = frame.transform(
            (SIZE, SIZE), Image.Transform.EXTENT, (left, top, right, bottom),
            resample=Image.Resampling.NEAREST
        )
        image = tile.convert("RGBA")
        # IEM marks palette index zero as missing.
        if tile.mode == "P":
            indices = Image.frombytes("L", tile.size, tile.tobytes())
            mask = indices.point([0] + [255] * 255)
            image.putalpha(mask)
        output = io.BytesIO()
        image.save(output, "PNG")
        result[miles] = output.getvalue()
    return result


def download_frame(observed):
    stem = f"{ARCHIVE}/{observed:%Y/%m/%d}/GIS/uscomp/n0q_{observed:%Y%m%d%H%M}"
    raw = fetch_radar(stem + ".png")
    with Image.open(io.BytesIO(raw)) as frame:
        if frame.format != "PNG" or frame.size != (12200, 5400):
            raise ValueError(f"Unexpected IEM raster format or size: {frame.format} {frame.size}")
        return radar_images(frame, CONUS_GRID)


STATIONS = CONFIG["stations"]


def latest_temperature(features, now):
    best = None
    for feature in features:
        try:
            data = feature["properties"]
            reading = data["temperature"]
            value = reading["value"]
            if type(value) not in (int, float) or reading.get("qualityControl") in ("X", "Q"):
                continue
            unit = reading["unitCode"].split(":")[-1]
            stamp = datetime.fromisoformat(data["timestamp"].replace("Z", "+00:00"))
            if unit not in ("degC", "degF") or stamp.tzinfo is None:
                continue
            if not -300 <= (now - stamp).total_seconds() <= 5400:
                continue
            degrees = value * 1.8 + 32 if unit == "degC" else value
            if -100 <= degrees <= 150 and (best is None or stamp > best[0]):
                best = stamp, round(degrees)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            continue
    return best


def temperature_worker(radar, stop):
    while not stop.is_set():
        for station in STATIONS:
            url = f"https://api.weather.gov/stations/{station}/observations?limit=24"
            try:
                features = json.loads(fetch(url, 2000000))["features"]
                result = latest_temperature(features, datetime.now(UTC))
                if result is None:
                    print(f"{station}: no valid temperature in past 90 minutes", flush=True)
                    continue
                stamp, degrees = result
                if radar.temperature is None or stamp >= radar.temperature[0]:
                    radar.temperature = stamp, degrees, station
                    print(f"{station} temperature: {degrees} F at {stamp}", flush=True)
                break
            except (OSError, IncompleteRead, KeyError, ValueError, TypeError) as exc:
                print(f"{station} temperature unavailable: {exc}", flush=True)
        stop.wait(300)


def panel_status(reading):
    now = datetime.now(LOCAL_ZONE)
    result = {"clock": now.strftime("%I:%M %p %Z").lstrip("0"),
              "degrees": None, "reading": "No recent reading"}
    if reading:
        stamp, degrees, station = reading
        age = (now.astimezone(UTC) - stamp).total_seconds()
        if -300 <= age <= 5400:
            result["degrees"] = degrees
            result["reading"] = STATIONS[station] + " · " + stamp.astimezone(LOCAL_ZONE).strftime("%I:%M %p").lstrip("0")
    return result


class Radar:
    temperature = None

    def __init__(self):
        self.lock = threading.Lock()
        self.history = ()
        self.error = None
        self.history_started = False

    @property
    def snapshot(self):
        return self.history[-1] if self.history else None

    def remember(self, observed, images):
        with self.lock:
            self._store(observed, images)

    def _store(self, observed, images):
        frames = dict(self.history)
        frames[observed] = images
        cutoff = max(frames) - timedelta(hours=1)
        self.history = tuple((t, frames[t]) for t in sorted(frames) if t >= cutoff)

    def backfill(self, stop):
        # Fetch one older frame at a time between live checks.
        if not self.snapshot:
            return
        newest = self.snapshot[0]
        known = dict(self.history)
        for offset in range(5, 61, 5):
            stamp = newest - timedelta(minutes=offset)
            if stamp in known or stop.wait(2):
                if stop.is_set():
                    return
                continue
            try:
                self.remember(stamp, download_frame(stamp))
            except (OSError, ValueError, IncompleteRead) as exc:
                print(f"History unavailable for {stamp}: {exc}", flush=True)
                if not isinstance(exc, HTTPError) or exc.code != 404:
                    return

    def refresh(self):
        now = datetime.now(UTC)
        slot = now.replace(minute=now.minute // 5 * 5, second=0, microsecond=0)
        for offset in range(0, 31, 5):
            observed = slot - timedelta(minutes=offset)
            if self.snapshot and observed <= self.snapshot[0]:
                if (now - observed).total_seconds() > 1200:
                    raise ValueError("No newer radar frame is available")
                return
            try:
                images = download_frame(observed)
            except HTTPError as exc:
                if exc.code == 404:
                    continue
                raise
            self.remember(observed, images)
            print(f"Radar observation loaded: {observed:%Y-%m-%d %H:%M UTC}", flush=True)
            return
        raise ValueError("No radar frame found in the past 30 minutes")

    def run(self, stop):
        while not stop.is_set():
            try:
                self.refresh()
                self.error = None
                if not self.history_started:
                    self.history_started = True
                    threading.Thread(target=self.backfill, args=(stop,), daemon=True).start()
            except (OSError, ValueError, IncompleteRead) as exc:
                self.error = str(exc)
                print(f"Radar refresh failed: {exc}", flush=True)
            stop.wait(60)


def script_data(value):
    return json.dumps(value).replace("<", r"\u003c")


def render_page():
    import base64
    fields = {
        "LOGO": base64.b64encode((ROOT / "docs/rook.png").read_bytes()).decode(),
        "CITY_MARKERS": script_data({m: city_markers(m) for m in RANGES}),
        "LOCATION": html.escape(CONFIG["location"]),
        "QUOTES": script_data(CONFIG["quotes"]),
        "SIGNATURE": html.escape(CONFIG["signature"]),
    }
    template = (ROOT / "display.html").read_text(encoding="utf-8")
    return re.sub(r"__([A-Z_]+)__", lambda match: fields[match[1]], template)


PAGE = render_page()


def handler(radar):
    class WeatherWatchHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?", 1)[0]
            history = radar.history
            snapshot = history[-1] if history else None
            if path == "/":
                self.deliver(PAGE.encode(), "text/html; charset=utf-8")
            elif path == "/status":
                observed = snapshot[0] if snapshot else None
                payload = {
                    "panel": panel_status(radar.temperature),
                    "frames": [{"version": int(t.timestamp()), "time": t.astimezone(LOCAL_ZONE).strftime("%b %d %I:%M %p %Z")} for t, _ in history],
                    "observed": observed.astimezone(LOCAL_ZONE).strftime("%b %d %I:%M %p %Z") if observed else None,
                    "version": int(observed.timestamp()) if observed else None,
                    "stale": bool(observed and (datetime.now(UTC) - observed).total_seconds() > 1200),
                    "error": bool(radar.error),
                }
                self.deliver(json.dumps(payload).encode(), "application/json")
            elif path.startswith("/frames/"):
                for stamp, images in history:
                    for miles in RANGES:
                        if path == f"/frames/{int(stamp.timestamp())}/{miles}.png":
                            self.deliver(images[miles], "image/png")
                            return
                self.send_error(HTTPStatus.NOT_FOUND)
            elif path in ("/radar/50.png", "/radar/100.png") and snapshot:
                miles = int(path.split("/")[-1].split(".")[0])
                self.deliver(snapshot[1][miles], "image/png")
            else:
                self.send_error(HTTPStatus.NOT_FOUND)

        def deliver(self, body, mime):
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    return WeatherWatchHandler


def radar_extent_check():
    west, south, east, north = radar_extent(max(RANGES))
    if west < -125.9975 or east > -65.0025 or south < 23.0075 or north > 49.9975:
        raise ValueError("The full 100-mile view must fit within the radar grid")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", default=8080, type=int)
    args = parser.parse_args()
    radar_extent_check()
    radar = Radar()
    stop = threading.Event()
    with ThreadingHTTPServer((args.bind, args.port), handler(radar)) as server:
        threading.Thread(target=temperature_worker, args=(radar, stop), daemon=True).start()
        threading.Thread(target=radar.run, args=(stop,), daemon=True).start()
        print(f"WeatherWatch listening on http://{args.bind}:{args.port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            stop.set()


if __name__ == "__main__":
    main()
