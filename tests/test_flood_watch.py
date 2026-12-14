"""Tests for the read-only Flood watch page, its map-image route and the home-page banner."""

from __future__ import annotations

import datetime
import json
import os
import tempfile
import unittest
from unittest import mock

from test_workflow import A, Base  # sets up the temporary database before importing the app

UTC = datetime.timezone.utc


def iso(dt: datetime.datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def entry(acquired: datetime.datetime, scene: str = "S1_TEST", alert: bool = True,
          radar_alert: bool = True, status: str = "confirmed", name: str = "ghatal") -> dict:
    e = {"checked_utc": iso(acquired), "area": {"name": name}, "scene": scene, "acquired_utc": iso(acquired),
         "flood_km2": 12.5, "alert": alert, "radar_alert": radar_alert, "map_png": "artifacts/monitor/none.png"}
    if status:
        e["optical_check"] = {"status": status}
    return e


class FloodWatchBase(Base):
    def use_log(self, *entries: dict) -> None:
        fd, path = tempfile.mkstemp(suffix=".jsonl")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(json.dumps(e) for e in entries) + "\n")
        self.addCleanup(os.remove, path)
        patcher = mock.patch.object(A, "MONITOR_LOG", path)
        patcher.start()
        self.addCleanup(patcher.stop)


class FloodWatchPageTests(FloodWatchBase):
    def test_page_loads_with_current_log(self):
        resp = self.farmer.get("/flood-watch")
        html = resp.get_data(as_text=True)
        self.assertEqual(resp.status_code, 200)
        entries = A.load_flood_watch()
        self.assertTrue(entries, "artifacts/monitor/log.jsonl should have entries")
        scenes = [e["scene"] for e in entries]
        self.assertEqual(len(scenes), len(set(scenes)))  # one entry per scene
        self.assertEqual(html.count('class="panel flood-entry"'), len(entries))
        self.assertIn("Contains modified Copernicus Sentinel data", html)
        for e in entries:
            self.assertIn(e["date_ist"], html)
            if e["map_name"]:
                self.assertIn(f'src="/flood-watch/map/{e["map_name"]}"', html)
        # The 25 Oct 2026 scene has three lines; only the last (optically rejected) one counts.
        oct26 = [e for e in entries if e["date_ist"] == "25 Oct 2026"]
        if oct26:
            self.assertEqual(oct26[0]["result"], "rejected")
            self.assertIn("Radar alert rejected: Sentinel-2 showed dry fields", html)

    def test_last_line_per_scene_newest_first_and_labels(self):
        now = datetime.datetime.now(UTC)
        self.use_log(entry(now - datetime.timedelta(days=30), scene="A", status="unconfirmed"),
                     entry(now - datetime.timedelta(days=400), scene="B", name="replay_2024"),
                     entry(now - datetime.timedelta(days=30), scene="A", alert=False, status="contradicted"),
                     entry(now - datetime.timedelta(days=2), scene="C", status=None),
                     entry(now - datetime.timedelta(days=1), scene="D", alert=False, radar_alert=False,
                           status=None),
                     {"not": "valid"})
        entries = A.load_flood_watch()
        self.assertEqual([e["scene"] for e in entries], ["D", "C", "A", "B"])
        self.assertEqual([e["result"] for e in entries], ["none", "unconfirmed", "rejected", "confirmed"])
        self.assertEqual([e["replay"] for e in entries], [False, False, False, True])
        html = self.farmer.get("/flood-watch").get_data(as_text=True)
        for phrase in ("No flood alert", "Possible flood, not yet confirmed (cloud)",
                       "Radar alert rejected: Sentinel-2 showed dry fields",
                       "Flood detected, confirmed by Sentinel-2", "Replay of a past flood"):
            self.assertIn(phrase, html)

    def test_page_in_bengali_and_empty_log(self):
        self.farmer.get("/lang/bn?next=/")
        html = self.farmer.get("/flood-watch").get_data(as_text=True)
        self.assertIn('<html lang="bn">', html)
        self.assertIn("বন্যা-নজরদারি — ঘাটাল এলাকা", html)
        self.use_log()
        resp = self.farmer.get("/flood-watch")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("এখনও কোনো উপগ্রহ-পরীক্ষার ফল নেই।", resp.get_data(as_text=True))

    def test_linked_from_header_and_home(self):
        html = self.farmer.get("/").get_data(as_text=True)
        self.assertGreaterEqual(html.count('href="/flood-watch"'), 2)


class FloodBannerTests(FloodWatchBase):
    def home(self) -> str:
        return self.farmer.get("/").get_data(as_text=True)

    def test_banner_for_recent_alert(self):
        acquired = datetime.datetime.now(UTC) - datetime.timedelta(days=2)
        self.use_log(entry(acquired))
        html = self.home()
        self.assertIn('id="flood-banner"', html)
        self.assertIn("Possible flooding detected near Ghatal on", html)
        self.assertIn(A.load_flood_watch()[0]["date_ist"], html)
        self.assertIn('href="/report"', html)

    def test_banner_for_recent_unconfirmed_alert(self):
        self.use_log(entry(datetime.datetime.now(UTC) - datetime.timedelta(hours=6), status="unconfirmed"))
        self.assertIn('id="flood-banner"', self.home())

    def test_no_banner_for_old_alert(self):
        self.use_log(entry(datetime.datetime.now(UTC) - datetime.timedelta(days=8)))
        self.assertNotIn('id="flood-banner"', self.home())

    def test_no_banner_for_rejected_alert(self):
        self.use_log(entry(datetime.datetime.now(UTC) - datetime.timedelta(days=1), alert=False,
                           status="contradicted"))
        self.assertNotIn('id="flood-banner"', self.home())

    def test_no_banner_without_alert_or_log(self):
        self.use_log(entry(datetime.datetime.now(UTC) - datetime.timedelta(days=1), alert=False,
                           radar_alert=False, status=None))
        self.assertNotIn('id="flood-banner"', self.home())
        with mock.patch.object(A, "MONITOR_LOG", os.path.join(tempfile.gettempdir(), "no-such-log.jsonl")):
            self.assertNotIn('id="flood-banner"', self.home())

    def test_only_newest_entry_counts(self):
        now = datetime.datetime.now(UTC)
        self.use_log(entry(now - datetime.timedelta(days=3), scene="old-alert"),
                     entry(now - datetime.timedelta(days=1), scene="new-quiet", alert=False, radar_alert=False,
                           status=None))
        self.assertNotIn('id="flood-banner"', self.home())


class FloodMapRouteTests(Base):
    def setUp(self) -> None:
        super().setUp()
        root = tempfile.mkdtemp(prefix="pramaana_fw_")
        self.monitor = os.path.join(root, "monitor")
        os.makedirs(os.path.join(self.monitor, "sub"))
        for rel in ("map.png", "sub/inner.png", "../outside.png", "state.json", "log.jsonl"):
            with open(os.path.join(self.monitor, rel), "wb") as fh:
                fh.write(b"\x89PNG\r\n\x1a\n")
        patcher = mock.patch.object(A, "MONITOR_DIR", self.monitor)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_serves_png_directly_inside_monitor_dir(self):
        resp = self.farmer.get("/flood-watch/map/map.png")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.mimetype, "image/png")
        resp.close()

    def test_rejects_every_other_path(self):
        for name in ("../outside.png", "..%2Foutside.png", "%2E%2E%2Foutside.png", "sub/inner.png",
                     "sub%2Finner.png", "..%5Coutside.png", "state.json", "log.jsonl", "missing.png",
                     ".png", "map.PNG", "map.png.json", "%2Fetc%2Fpasswd", "..", "C:%5Cwindows%5Cwin.png",
                     "../../app.py", "..%2F..%2Fapp.py"):
            resp = self.farmer.get(f"/flood-watch/map/{name}")
            self.assertEqual(resp.status_code, 404, name)
            resp.close()

    def test_real_log_maps_are_served(self):
        with mock.patch.object(A, "MONITOR_DIR", os.path.join(A.BASE_DIR, "artifacts", "monitor")):
            for e in A.load_flood_watch():
                if e["map_name"]:
                    resp = self.farmer.get(f"/flood-watch/map/{e['map_name']}")
                    self.assertEqual(resp.status_code, 200, e["map_name"])
                    resp.close()


if __name__ == "__main__":
    unittest.main()
