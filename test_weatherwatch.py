import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
from PIL import Image
import weatherwatch as wx


class WeatherTests(unittest.TestCase):
    def test_missing_recent_and_expired_temperature(self):
        now = datetime.now(wx.UTC)

        def report(age, value):
            return {"properties": {"timestamp": (now - timedelta(minutes=age)).isoformat(),
                                   "temperature": {"unitCode": "wmoUnit:degC", "value": value}}}

        result = wx.latest_temperature([report(0, None), report(5, 0), report(91, 12)], now)
        self.assertEqual(result[1], 32)
        self.assertIsNone(wx.latest_temperature([report(91, 15)], now))

    def test_rolling_history(self):
        radar = wx.Radar()
        now = datetime.now(wx.UTC)
        for i in range(16):
            radar.remember(now - timedelta(minutes=i * 5), {})
        self.assertEqual(len(radar.history), 13)
        self.assertEqual(radar.snapshot[0], now)

    def test_projection(self):
        wx.radar_extent_check()
        for miles in wx.RANGES:
            self.assertEqual(wx.city_markers(miles)[0][1:3], [250, 250])
        x, y = wx.CENTER
        images = wx.radar_images(Image.new("P", (600, 600)), (.01, 0, 0, -.01, x-3, y+3))
        self.assertEqual(set(images), set(wx.RANGES))

    def test_config_escape(self):
        with patch.dict(wx.CONFIG, location="<unsafe>", quotes=["</script>"]):
            page = wx.render_page()
            self.assertIn("&lt;unsafe&gt;", page)
            self.assertEqual(page.count("</script>"), 1)

    def test_retry(self):
        with patch.object(wx, "sleep"), patch.object(wx, "fetch", side_effect=[TimeoutError(), b"png"]):
            self.assertEqual(wx.fetch_radar("example"), b"png")
