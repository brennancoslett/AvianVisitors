"""render_local.py must place birds and their names exactly where the browser frontend does.

The expected rectangles were measured from the real page (apt.js in headless
Chromium, shoot.py's BirdWeather settings, every bird perched)."""
import json
import math
import os
import time
import unittest

import render_local

SPECIES = [
    {"sci": "Passer domesticus", "com": "House Sparrow", "n": 4556},
    {"sci": "Poecile atricapillus", "com": "Black-capped Chickadee", "n": 1126},
    {"sci": "Cyanocitta cristata", "com": "Blue Jay", "n": 1046},
    {"sci": "Haemorhous mexicanus", "com": "House Finch", "n": 508},
    {"sci": "Bombycilla cedrorum", "com": "Cedar Waxwing", "n": 429},
    {"sci": "Sitta canadensis", "com": "Red-breasted Nuthatch", "n": 369},
    {"sci": "Dryobates pubescens", "com": "Downy Woodpecker", "n": 345},
    {"sci": "Branta canadensis", "com": "Canada Goose", "n": 332},
    {"sci": "Dryobates villosus", "com": "Hairy Woodpecker", "n": 322},
    {"sci": "Sitta carolinensis", "com": "White-breasted Nuthatch", "n": 199},
]

# sci, left, top, width, height (collage-local CSS px), from the browser.
BROWSER = [
    ["Passer domesticus", 152.45, 87.98, 232.26, 189.54],
    ["Poecile atricapillus", 195.31, 233.37, 121.9, 89.25],
    ["Cyanocitta cristata", 253.86, 259.3, 88.61, 114.07],
    ["Haemorhous mexicanus", 294.42, 87.53, 71.81, 68.35],
    ["Bombycilla cedrorum", 145.38, 168.0, 64.67, 64.09],
    ["Sitta canadensis", 219.57, 64.47, 77.2, 46.18],
    ["Dryobates pubescens", 151.83, 229.9, 37.72, 88.38],
    ["Branta canadensis", 349.09, 160.15, 54.68, 58.66],
    ["Dryobates villosus", 362.4, 110.37, 44.22, 70.35],
    ["Sitta carolinensis", 307.53, 30.63, 37.29, 51.56],
]

# Same birds with names, in the tall box: sci, left, top, width, height, then each
# name line as text, px, first and last path point, point count (browser SVG, 0.1 px).
BROWSER_NAMES = [
    ["Passer domesticus", 99.55, 132.36, 221.59, 180.84, [["House Sparrow", 21, [64.6, -1.7, 154.9, 62.3], 20]]],
    ["Poecile atricapillus", 98.79, 302.36, 116.31, 85.15, [["Black-capped", 16, [7.6, -9.1, 81.9, 0.3], 14], ["Chickadee", 16, [17.1, 7.9, 73.2, 16.8], 11]]],
    ["Cyanocitta cristata", 204.4, 308.85, 84.54, 108.83, [["Blue Jay", 15, [11.1, 50.7, 42.0, 18.7], 8]]],
    ["Haemorhous mexicanus", 279.9, 197.69, 68.52, 65.21, [["House Finch", 11, [26.2, 5.2, 62.1, 39.5], 9]]],
    ["Bombycilla cedrorum", 264.35, 120.04, 61.7, 61.15, [["Cedar Waxwing", 11, [25.2, -6.1, 66.8, 39.5], 11]]],
    ["Sitta canadensis", 196.99, 84.09, 73.66, 44.06, [["Red-breasted", 11, [15.2, -15.7, 67.0, -6.7], 10], ["Nuthatch", 11, [19.2, -4.4, 61.8, 5.5], 8]]],
    ["Dryobates pubescens", 73.89, 203.57, 35.99, 84.32, [["Downy", 11, [-2.9, -9.1, 24.9, -17.1], 6], ["Woodpecker", 11, [-9.4, 4.8, 36.7, -8.5], 9]]],
    ["Branta canadensis", 116.58, 58.8, 52.17, 55.97, [["Canada Goose", 11, [17.6, 6.2, 64.6, 36.3], 10]]],
    ["Dryobates villosus", 67.45, 80.11, 42.19, 67.12, [["Hairy", 11, [1.1, -13.1, 26.1, -17.0], 5], ["Woodpecker", 11, [-8.2, -0.2, 39.2, -7.3], 9]]],
    ["Sitta carolinensis", 153.4, 379.38, 35.58, 49.2, [["White-breasted Nuthatch", 11, [-32.9, 54.6, 68.9, 63.5], 2]]],
]


class RenderLocalLayoutTests(unittest.TestCase):
    def test_layout_matches_browser(self):
        dims = json.load(open(os.path.join(render_local.FRONTEND, "dims.json")))
        masks = json.load(open(os.path.join(render_local.FRONTEND, "masks.json")))
        tiles = render_local.layout(render_local.floor_counts(SPECIES), dims, masks, rng=lambda: 0.99)
        got = {t["data"]["sci"]: t for t in tiles}
        self.assertEqual(sorted(got), sorted(r[0] for r in BROWSER))
        for sci, left, top, w, h in BROWSER:
            t = got[sci]
            for name, mine, theirs in (("x", t["x"], left), ("y", t["y"], top),
                                       ("w", t["fullW"], w), ("h", t["fullH"], h)):
                self.assertAlmostEqual(mine, theirs, delta=0.01, msg=f"{sci} {name}")

    def test_names_match_browser(self):
        os.environ["AVIAN_NO_HARFBUZZ"] = "1"   # the precomputed widths, as on a Pi
        dims = json.load(open(os.path.join(render_local.FRONTEND, "dims.json")))
        masks = json.load(open(os.path.join(render_local.FRONTEND, "masks.json")))
        _, _, W, H = render_local.BOXES["tall"]["collage"]
        tiles = render_local.layout(render_local.floor_counts(SPECIES), dims, masks, rng=lambda: 0.99,
                                    W=W, H=H, names=True)
        got = {t["data"]["sci"]: t for t in tiles}
        for sci, left, top, w, h, labels in BROWSER_NAMES:
            t = got[sci]
            for name, mine, theirs in (("x", t["x"], left), ("y", t["y"], top),
                                       ("w", t["fullW"], w), ("h", t["fullH"], h)):
                self.assertAlmostEqual(mine, theirs, delta=0.01, msg=f"{sci} {name}")
            self.assertEqual([r["text"] for r in t["labelRows"]], [lab[0] for lab in labels], sci)
            for row, (text, px, ends, count) in zip(t["labelRows"], labels):
                self.assertEqual(t["labelPx"], px, sci)
                self.assertEqual(len(row["pts"]), count, f"{sci} {text}")
                first, last = row["pts"][0], row["pts"][-1]
                for mine, theirs in zip((first[0], first[1], last[0], last[1]), ends):
                    self.assertAlmostEqual(mine, theirs, delta=0.06, msg=f"{sci} {text}")

    def test_empty_list_renders_the_nest(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "frame.png")
            render_local.render(out, [], box="classic")
            from PIL import Image
            with Image.open(out) as im:
                self.assertEqual(im.size, (1200, 1600))


if __name__ == "__main__":
    unittest.main()


class UpdatedStampTests(unittest.TestCase):
    def setUp(self):
        import display
        self.display = display
        display.configure_panel("e673")
        self.addCleanup(display.configure_panel, "")

    def _panel(self):
        from PIL import Image
        return Image.new("RGB", (self.display.PANEL_W, self.display.PANEL_H), (252, 252, 251))

    def test_off_by_default_leaves_the_panel_untouched(self):
        img = self._panel()
        before = img.tobytes()
        self.display.draw_updated_stamp(img, self.display.DEFAULTS["updated_stamp"], 0.89, 0.08, 0)
        self.assertEqual(img.tobytes(), before)

    def test_stamp_sits_inside_the_opening_below_the_content(self):
        from PIL import ImageChops, Image
        img = self._panel()
        self.display.draw_updated_stamp(img, "Updated %b %-d, %-I:%M %p", 0.89, 0.08, 1796413088)
        diff = ImageChops.difference(img, Image.new("RGB", img.size, (252, 252, 251))).getbbox()
        self.assertIsNotNone(diff)
        ow, oh = self.display.opening_size(0.89)
        content_bottom = self.display.PANEL_H / 2 + oh * (1 - 0.08) / 2
        opening_bottom = self.display.PANEL_H / 2 + oh / 2
        self.assertGreaterEqual(diff[1], content_bottom - 1)
        self.assertLessEqual(diff[3], opening_bottom + 1)
        self.assertGreater(diff[0], 0)
        self.assertLess(diff[2], self.display.PANEL_W)

    def test_offset_lifts_the_stamp(self):
        from PIL import ImageChops, Image

        def top(offset):
            img = self._panel()
            self.display.draw_updated_stamp(img, "Updated %b %-d", 0.89, 0.08, 1796413088, 22, offset)
            return ImageChops.difference(img, Image.new("RGB", img.size, (252, 252, 251))).getbbox()[1]
        self.assertEqual(top(0) - top(10), 10)

    def test_stamp_px_sets_the_size(self):
        from PIL import ImageChops, Image

        def height(px):
            img = self._panel()
            self.display.draw_updated_stamp(img, "Updated %b %-d", 0.89, 0.08, 1796413088, px)
            bb = ImageChops.difference(img, Image.new("RGB", img.size, (252, 252, 251))).getbbox()
            return bb[3] - bb[1]
        self.assertGreater(height(22), height(14))


class ContentAlignTests(unittest.TestCase):
    def setUp(self):
        import display
        self.display = display
        display.configure_panel("e673")
        self.addCleanup(display.configure_panel, "")

    def _capture(self):
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (880, 1600), (252, 252, 251))
        d = ImageDraw.Draw(img)
        d.rectangle((300, 200, 580, 260), fill=(20, 20, 20))     # title
        d.rectangle((200, 420, 680, 900), fill=(120, 60, 40))    # a short, wide collage
        return img

    def _top(self, align):
        from PIL import ImageChops, Image
        out = self.display.mat_and_center(self._capture(), 0.08, 0.89, 0.09, 0.95, 0.035, align)
        return ImageChops.difference(out, Image.new("RGB", out.size, (252, 252, 251))).getbbox()[1]

    def test_top_pins_the_title_to_the_top_of_the_content_box(self):
        _, oh = self.display.opening_size(0.89)
        self.assertEqual(self._top("top"), round((self.display.PANEL_H - oh * 0.92) / 2))
        self.assertGreater(self._top("center"), self._top("top"))


class OutlineTests(unittest.TestCase):
    def _compose(self, outline):
        import io
        import capture_art
        from PIL import Image
        art = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
        art.paste((240, 220, 80, 255), (10, 10, 30, 30))          # a pale square "bird"
        buf = io.BytesIO()
        art.save(buf, "PNG")
        item = {"body": buf.getvalue(), "natural": [40, 40], "fit": "contain", "position": [0.5, 0.5],
                "rect": [0, 0, 40, 40], "shadow": None, "outline": outline}
        png = capture_art.compose_capture(Image.new("RGBA", (40, 40), (0, 0, 0, 0)), [item], (40, 40),
                                          (252, 252, 251))
        return Image.open(io.BytesIO(png)).convert("RGB")

    def test_outline_draws_a_dark_rim_outside_the_bird(self):
        plain = self._compose(None)
        rimmed = self._compose({"color": [26, 22, 18, 255], "width": 2})
        self.assertEqual(plain.getpixel((8, 20)), (252, 252, 251))
        self.assertEqual(rimmed.getpixel((8, 20)), (26, 22, 18))     # just outside the edge
        self.assertEqual(rimmed.getpixel((20, 20)), (240, 220, 80))  # the bird itself unchanged
        self.assertEqual(rimmed.getpixel((5, 20)), (252, 252, 251))  # no further than `width`


class BootStatusTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        import display
        self.display = display
        display.configure_panel("e673")
        self.addCleanup(display.configure_panel, "")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = dict(display.DEFAULTS, panel="e673", opening=0.89, cache=self.tmp.name,
                        state=os.path.join(self.tmp.name, "state.json"))
        self.boot = os.path.join(self.tmp.name, "boot_id_src")

    def _set_boot(self, value):
        with open(self.boot, "w") as f:
            f.write(value + "\n")

    def test_first_run_this_boot_fires_once_per_boot(self):
        self._set_boot("aaa")
        self.assertTrue(self.display.first_run_this_boot(self.cfg, self.boot))
        self.assertFalse(self.display.first_run_this_boot(self.cfg, self.boot))
        self._set_boot("bbb")
        self.assertTrue(self.display.first_run_this_boot(self.cfg, self.boot))

    def test_online_boot_shows_one_card_and_clears_the_signature(self):
        self.display.save_state(self.cfg["state"], "abc", 5)
        cards = []
        ok = self.display.boot_sequence(self.cfg, online=lambda: True, clock_synced=lambda: True,
                                        sleep=lambda s: None, push=lambda img, *a, **k: cards.append(img.size))
        self.assertTrue(ok)
        self.assertEqual(cards, [(self.display.PANEL_W, self.display.PANEL_H)])
        self.assertIsNone(self.display.load_state(self.cfg["state"])["signature"])

    def test_offline_boot_gives_up_in_time_with_the_no_internet_card(self):
        now = [0.0]

        def sleep(s):
            now[0] += s
        cards = []
        ok = self.display.boot_sequence(self.cfg, online=lambda: False, clock_synced=lambda: True,
                                        sleep=sleep, monotonic=lambda: now[0],
                                        push=lambda img, *a, **k: cards.append(img))
        self.assertFalse(ok)
        self.assertEqual(len(cards), 2)
        self.assertLessEqual(now[0], self.display.BOOT_ONLINE_WAIT + 10)

    def test_early_card_marker_skips_the_duplicate_card(self):
        marker = os.path.join(self.tmp.name, "card-shown")
        with open(marker, "w") as f:
            f.write("12.0\n")
        self.display.save_state(self.cfg["state"], "abc", 5)
        pushes = []
        ok = self.display.boot_sequence(self.cfg, online=lambda: True, clock_synced=lambda: True,
                                        sleep=lambda s: None, push=lambda img, *a, **k: pushes.append(k),
                                        card_marker=marker)
        self.assertTrue(ok)
        self.assertEqual(len(pushes), 1)            # only the connected footer, as a partial refresh
        self.assertIn("region", pushes[0])
        self.assertIsNone(self.display.load_state(self.cfg["state"])["signature"])


class ConnectedFooterTests(unittest.TestCase):
    def setUp(self):
        import display
        self.display = display
        display.configure_panel("e673")
        self.addCleanup(display.configure_panel, "")
        self.cfg = dict(display.DEFAULTS, panel="e673", opening=0.89, rotate=90)

    def test_only_the_footer_is_refreshed_and_at_card_speed(self):
        pushes = []
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.display.boot_connected(
            dict(self.cfg, cache=tmp.name),
            push=lambda img, *a, **k: pushes.append(k),
            footer=["birdpic", "Wi-Fi Home · 192.168.1.5", "Tailscale 100.1.2.3", "Online. Drawing today's birds…"])
        self.assertEqual(len(pushes), 1)
        x, y, w, h = pushes[0]["region"]
        self.assertEqual(pushes[0]["speed"], "fast")
        self.assertLess(w * h, 800 * 480 * 0.25)        # a strip, not the panel


class BootCardSizeTests(unittest.TestCase):
    def test_card_image_uses_the_configured_panel_even_if_display_was_not_configured(self):
        import boot_card
        import display
        display.configure_panel("")                    # 13.3" defaults, as in a fresh module copy
        self.addCleanup(display.configure_panel, "")
        img = boot_card.card_image(dict(display.DEFAULTS, panel="e673", opening=0.89))
        self.assertEqual(img.size, (480, 800))


class ReuseCaptureTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from unittest import mock
        import display
        self.display, self.mock = display, mock
        display.configure_panel("e673")
        self.addCleanup(display.configure_panel, "")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = dict(display.DEFAULTS, panel="e673", opening=0.89, species_source="birdweather", zip="58501",
                        renderer="local", cache=self.tmp.name, state=os.path.join(self.tmp.name, "state.json"))
        self.species = [{"sci": "Passer domesticus", "com": "House Sparrow", "n": 40}]

    def _run(self, cfg=None):
        from PIL import Image
        cfg = cfg or self.cfg
        rendered = []

        def obtain(c, species, bundle, capture=None):
            rendered.append(1)
            img = Image.new("RGB", (880, 1600), (252, 252, 251))
            img.paste((20, 20, 20), (300, 200, 580, 260))
            img.paste((120, 60, 40), (200, 420, 680, 900))
            img.save(os.path.join(c["cache"], "frame.png"))
            return img
        m = self.mock
        with m.patch.object(self.display, "fetch_species", return_value=self.species), \
                m.patch.object(self.display, "obtain_image", side_effect=obtain), \
                m.patch.object(self.display, "push_panel"), \
                m.patch("bundle_runtime.active_bundle", return_value=None):
            self.assertTrue(self.display.run(cfg, force=True))
        return len(rendered)

    def test_same_birds_and_settings_reuse_the_saved_collage(self):
        self.assertEqual(self._run(), 1)
        self.assertEqual(self._run(), 0)

    def test_new_drawing_settings_render_again(self):
        self.assertEqual(self._run(), 1)
        self.assertEqual(self._run(dict(self.cfg, label_min_px=16)), 1)

    def test_other_birds_render_again(self):
        self.assertEqual(self._run(), 1)
        self.species = self.species + [{"sci": "Cyanocitta cristata", "com": "Blue Jay", "n": 9}]
        self.assertEqual(self._run(), 1)


class NativeParityTests(unittest.TestCase):
    """native/framefast.c must give exactly what the Python versions give."""

    def setUp(self):
        import native
        if native.fast is None:
            self.skipTest("native helpers unavailable (no compiler or Python headers)")
        import numpy as np
        import render_labels as rl
        self.np, self.rl = np, rl
        self.rng = np.random.default_rng(7)

    def _outline(self, w=48, h=40):
        np = self.np
        yy, xx = np.mgrid[0:h, 0:w]
        grid = (((xx - w * 0.45) / (w * 0.35)) ** 2 + ((yy - h * 0.55) / (h * 0.3)) ** 2 < 1)
        grid |= self.rng.random((h, w)) < 0.04
        return self.rl.Outline([], w, h, grid, np.argwhere(grid)[:, ::-1])

    def _path(self, n, W, H):
        t = self.np.sort(self.rng.random(n)) * 6
        return [(W * (0.5 + 0.45 * self.np.cos(a)) + self.rng.normal(0, 2),
                 H * (0.5 + 0.4 * self.np.sin(a)) + self.rng.normal(0, 2)) for a in t]

    def test_label_scoring_matches_python_exactly(self):
        rl = self.rl
        for _ in range(300):
            out = self._outline()
            W, H = float(self.rng.uniform(40, 200)), float(self.rng.uniform(40, 200))
            pts = self._path(int(self.rng.integers(2, 30)), W, H)
            px = float(self.rng.uniform(11, 21))
            self.assertEqual(rl.band_ink(out, pts, px, W, H), rl._band_ink_py(out, pts, px, W, H))
            reach = float(self.rng.uniform(0.2, 1.5))
            self.assertEqual(rl.hug_share(out, pts, px, W, H, reach), rl._hug_share_py(out, pts, px, W, H, reach))
            p = pts[0]
            a = float(self.rng.uniform(0, 6.3))
            self.assertEqual(rl.ink_depth(out, W, H, p, math.cos(a), math.sin(a), 60.0),
                             rl._ink_depth_py(out, W, H, p, math.cos(a), math.sin(a), 60.0))

    def test_offset_run_matches_python_exactly(self):
        rl = self.rl
        for _ in range(200):
            out = self._outline()
            W, H = float(self.rng.uniform(40, 200)), float(self.rng.uniform(40, 200))
            run = self._path(int(self.rng.integers(3, 30)), W, H)
            px, lift = float(self.rng.uniform(11, 21)), float(self.rng.choice([0, 0.06, 0.18]))
            fast = rl.offset_run(run, out, W, H, px, lift)
            saved, rl._fast = rl._fast, None
            try:
                slow = rl.offset_run(run, out, W, H, px, lift)
            finally:
                rl._fast = saved
            self.assertEqual(fast, slow)

    def test_whole_layout_matches_python_exactly(self):
        import random
        import render_local
        import render_labels
        species = [{"sci": s["sci"], "com": s["com"], "n": s["n"]} for s in SPECIES]
        dims = render_local._read_json(os.path.join(render_local.FRONTEND, "dims.json"))
        masks = render_local._read_json(os.path.join(render_local.FRONTEND, "masks.json"))

        def lay():
            render_labels._outline_cache.clear()
            r = random.Random(5)
            tiles = render_local.layout(render_local.floor_counts(species), dims, masks, rng=r.random,
                                        W=406, H=560, names=True)
            return [(t["slug"], t["x"], t["y"], t["fullW"], t["fullH"], t.get("labelPx"), t.get("labelRows"))
                    for t in tiles]
        fast = lay()
        saved = (render_labels._fast, render_local._fast)
        render_labels._fast = render_local._fast = None
        try:
            slow = lay()
        finally:
            render_labels._fast, render_local._fast = saved
        self.assertEqual(fast, slow)

    def test_hypot_matches_python(self):
        import native
        rng = self.np.random.default_rng(3)
        for x, y in rng.normal(0, 50, (20000, 2)):
            self.assertEqual(native.fast.hypot(float(x), float(y)), math.hypot(x, y))

    def test_centred_span_and_arc_len_match_python_exactly(self):
        rl = self.rl
        for _ in range(2000):
            W, H = float(self.rng.uniform(40, 200)), float(self.rng.uniform(40, 200))
            pts = self._path(int(self.rng.integers(2, 25)), W, H)
            want = float(self.rng.uniform(5, 300))
            toward = None if self.rng.random() < 0.5 else (float(self.rng.uniform(0, W)), float(self.rng.uniform(0, H)))
            self.assertEqual(rl.arc_len(pts), rl._arc_len_py(pts))
            self.assertEqual(rl.centred_span(pts, want, toward), rl._centred_span_py(pts, want, toward))
        flat = [(3.0, 4.0), (3.0, 4.0)]
        self.assertIs(rl.centred_span(flat, 10.0), flat)


class ShapeCacheTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        import shapecache
        self.sc = shapecache
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {k: os.environ.get(k) for k in ("AVIAN_NATIVE_CACHE", "AVIAN_NO_SHAPE_CACHE")}
        os.environ["AVIAN_NATIVE_CACHE"] = self.tmp.name
        os.environ.pop("AVIAN_NO_SHAPE_CACHE", None)
        shapecache.reset()
        self.addCleanup(self._restore)

    def _restore(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.sc.reset()

    def test_cached_masks_and_outlines_equal_fresh_ones_after_a_reload(self):
        import render_labels
        masks = render_local._read_json(os.path.join(render_local.FRONTEND, "masks.json"))
        slugs = sorted(masks)[:15]

        def build():
            render_labels._outline_cache.clear()
            out = {}
            for s in slugs:
                m = render_local.Mask(masks[s])
                o = render_labels.outline(s, m)
                out[s] = (m.xa.tolist(), m.xb.tolist(), m.y.tolist(), o.pts if o else False)
            return out
        fresh = build()                 # computes and fills the cache
        self.sc.save()
        self.assertTrue(os.path.exists(self.sc.path()))
        self.sc.reset()                 # a new process: load from disk
        self.assertEqual(build(), fresh)
        os.environ["AVIAN_NO_SHAPE_CACHE"] = "1"
        self.sc.reset()
        self.assertEqual(build(), fresh)


class BackgroundFooterTests(unittest.TestCase):
    def test_footer_refresh_runs_in_the_background_and_is_awaited(self):
        import tempfile
        import threading
        import display
        display.configure_panel("e673")
        self.addCleanup(display.configure_panel, "")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        marker = os.path.join(tmp.name, "card-shown")
        open(marker, "w").close()
        cfg = dict(display.DEFAULTS, panel="e673", opening=0.89, cache=tmp.name,
                   state=os.path.join(tmp.name, "state.json"))
        release, pushed = threading.Event(), []

        def slow_push(img, *a, **k):        # a refresh that takes a while
            release.wait(5)
            pushed.append(k.get("region"))
        ok = display.boot_sequence(cfg, online=lambda: True, clock_synced=lambda: True, sleep=lambda s: None,
                                   push=slow_push, card_marker=marker, background=True)
        self.assertTrue(ok)
        self.assertEqual(pushed, [])        # boot_sequence returned while the footer is still refreshing
        release.set()
        display.finish_pending()
        self.assertEqual(len(pushed), 1)


class DurableWriteTests(unittest.TestCase):
    def test_commit_replaces_atomically_and_boot_card_rejects_short_files(self):
        import tempfile
        import boot_card
        import fsutil
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        dst, tmp = os.path.join(d.name, "f"), os.path.join(d.name, "f.tmp")
        with open(tmp, "wb") as f:
            f.write(b"new")
        fsutil.commit(tmp, dst)
        self.assertFalse(os.path.exists(tmp))
        with open(dst, "rb") as f:
            self.assertEqual(f.read(), b"new")
        self.assertEqual(boot_card.FRAME_BYTES, 192000)


class FooterPackTests(unittest.TestCase):
    def test_pack_region_matches_the_drivers_region_update(self):
        import numpy as np
        import boot_card
        rng = np.random.default_rng(11)
        for _ in range(200):
            buf = rng.choice(np.array([0, 1, 2, 3, 5, 6], dtype=np.uint8), size=(480, 800))
            x, y = int(rng.integers(0, 790)), int(rng.integers(0, 470))
            w, h = int(rng.integers(1, 800 - x + 1)), int(rng.integers(1, 480 - y + 1))
            # Inky E673 _update_region(), rotation 0, no flips:
            c0, c1 = x & ~3, (x + w - 1) | 3
            px = buf[y:y + h, c0:c1 + 1].flatten()
            ref = (((px[::2] << 4) & 0xF0) | (px[1::2] & 0x0F)).astype("uint8").tobytes()
            data, window = boot_card.pack_region(buf.tobytes(), 800, x, y, w, h)
            self.assertEqual(data, ref)
            self.assertEqual(window, [c0 >> 8, c0 & 0xFF, c1 >> 8, c1 & 0xFF,
                                      y >> 8, y & 0xFF, (y + h - 1) >> 8, (y + h - 1) & 0xFF, 1])


class FooterClaimTests(unittest.TestCase):
    def test_a_claimed_footer_is_left_to_boot_card_and_awaited(self):
        import tempfile
        import threading
        import display
        display.configure_panel("e673")
        self.addCleanup(display.configure_panel, "")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        card, claim = os.path.join(tmp.name, "card-shown"), os.path.join(tmp.name, "footer-claimed")
        open(card, "w").close()
        open(claim, "w").close()
        cfg = dict(display.DEFAULTS, panel="e673", opening=0.89, cache=tmp.name,
                   state=os.path.join(tmp.name, "state.json"))
        pushes = []
        saved = display.BOOT_FOOTER_CLAIM
        display.BOOT_FOOTER_CLAIM = claim
        self.addCleanup(setattr, display, "BOOT_FOOTER_CLAIM", saved)
        display.boot_sequence(cfg, online=lambda: True, clock_synced=lambda: True, sleep=lambda s: None,
                              push=lambda *a, **k: pushes.append(k), card_marker=card, background=True)
        self.assertEqual(pushes, [])                    # boot_card.py has it
        threading.Timer(0.3, os.unlink, [claim]).start()
        t0 = time.monotonic()
        display.finish_pending(markers=(claim,))
        self.assertGreaterEqual(time.monotonic() - t0, 0.25)   # waited for the claim to clear


class AutoZipTests(unittest.TestCase):
    """auto_zip: one lookup per router, never on a phone hotspot, fallbacks on failure."""

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "location.json")
        self.lookups = 0

    def find(self, result):
        def go():
            self.lookups += 1
            return result
        return go

    def test_route_and_arp_parsing(self):
        import locate
        route = os.path.join(self.dir, "route")
        arp = os.path.join(self.dir, "arp")
        with open(route, "w") as f:
            f.write("Iface\tDestination\tGateway\tFlags\n"
                    "wlan0\t00000000\t0101A8C0\t0003\n"
                    "wlan0\t0001A8C0\t00000000\t0001\n")
        with open(arp, "w") as f:
            f.write("IP address HW type Flags HW address Mask Device\n"
                    "192.168.1.1 0x1 0x2 D8:B3:70:FE:34:15 * wlan0\n")
        self.assertEqual(locate.gateway(route), "192.168.1.1")
        self.assertEqual(locate.gateway_mac("192.168.1.1", arp), "d8:b3:70:fe:34:15")
        self.assertEqual(locate.gateway(os.path.join(self.dir, "missing")), "")

    def test_lookup_once_per_network_then_cached(self):
        import locate
        bis = {"zip": "58501", "country": "us", "place": "Bismarck, North Dakota"}
        got = locate.resolve(self.path, ("94107", "us"), net=lambda: ("aa", False), find=self.find(bis))
        self.assertEqual((got["zip"], got["how"]), ("58501", "looked up"))
        got = locate.resolve(self.path, ("94107", "us"), net=lambda: ("aa", False), find=self.find(None))
        self.assertEqual((got["zip"], got["how"]), ("58501", "cached"))
        self.assertEqual(self.lookups, 1)

    def test_hotspot_keeps_last_network(self):
        import locate
        fargo = {"zip": "58103", "country": "us", "place": "Fargo"}
        locate.resolve(self.path, ("58501", "us"), net=lambda: ("home", False), find=self.find(fargo))
        got = locate.resolve(self.path, ("58501", "us"), net=lambda: ("phone", True),
                             find=self.find({"zip": "80202", "country": "us", "place": "Denver"}))
        self.assertEqual(got["zip"], "58103")
        self.assertEqual(self.lookups, 1)

    def test_failure_falls_back_to_config(self):
        import locate
        got = locate.resolve(self.path, ("58501", "us"), net=lambda: ("new", False), find=self.find(None))
        self.assertEqual((got["zip"], got["how"]), ("58501", "configured"))
        got = locate.resolve(self.path, ("58501", "us"), net=lambda: ("", False), find=self.find(None))
        self.assertEqual(got["zip"], "58501")

    def test_stale_entry_is_refreshed(self):
        import locate
        a = {"zip": "58103", "country": "us", "place": "Fargo"}
        b = {"zip": "58102", "country": "us", "place": "Fargo"}
        locate.resolve(self.path, ("", "us"), net=lambda: ("k", False), find=self.find(a), now=lambda: 0)
        late = locate.MAX_AGE + 1
        got = locate.resolve(self.path, ("", "us"), net=lambda: ("k", False), find=self.find(None), now=lambda: late)
        self.assertEqual((got["zip"], got["how"]), ("58103", "cached (stale)"))
        got = locate.resolve(self.path, ("", "us"), net=lambda: ("k", False), find=self.find(b), now=lambda: late)
        self.assertEqual(got["zip"], "58102")

    def test_lookup_parses_and_validates(self):
        import io
        import locate

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        bodies = iter([b'{"postal": "Fargo", "country": "US"}',
                       b'{"postal": "58103", "country_code": "US", "city": "Fargo", "region": "North Dakota"}'])
        got = locate.lookup(opener=lambda req, timeout: Resp(next(bodies)))
        self.assertEqual(got, {"zip": "58103", "country": "us", "place": "Fargo, North Dakota"})

    def test_display_applies_it_only_when_asked(self):
        import display
        cfg = dict(display.DEFAULTS, species_source="birdweather", zip="58501", cache=self.dir)
        found = {"zip": "58103", "country": "us", "place": "Fargo", "how": "looked up"}
        display.apply_auto_zip(cfg, resolve=lambda p, fb: found)
        self.assertEqual(cfg["zip"], "58501")
        cfg["auto_zip"] = True
        display.apply_auto_zip(cfg, resolve=lambda p, fb: found)
        self.assertEqual(cfg["zip"], "58103")


class LocationLineTests(unittest.TestCase):
    """location_line: the ZIP's town, set just above the updated stamp."""

    def setUp(self):
        import display
        self.display = display

    def _ink(self, above):
        from PIL import Image, ImageChops
        img = Image.new("RGB", (self.display.PANEL_W, self.display.PANEL_H), (252, 252, 251))
        self.display.draw_updated_stamp(img, "Updated %b %-d", 0.89, 0.08, 1796413088, 22, 10, above)
        return ImageChops.difference(img, Image.new("RGB", img.size, (252, 252, 251))).getbbox()

    def test_line_sits_above_the_stamp_and_inside_the_opening(self):
        plain, both = self._ink(""), self._ink("Fargo, North Dakota")
        self.assertEqual(plain[3], both[3])                 # the stamp hasn't moved
        self.assertLess(both[1], plain[1] - 15)             # a whole line higher
        ow, oh = self.display.opening_size(0.89)
        self.assertGreater(both[1], self.display.PANEL_H / 2 + oh / 2 - oh * 0.12)

    def test_a_tall_collage_stops_above_the_line(self):
        from PIL import Image, ImageDraw, ImageChops
        self.display.configure_panel("e673")
        self.addCleanup(self.display.configure_panel, "")
        cap = Image.new("RGB", (880, 1600), (252, 252, 251))
        d = ImageDraw.Draw(cap)
        d.rectangle((300, 200, 580, 260), fill=(20, 20, 20))       # title
        d.rectangle((340, 420, 540, 1500), fill=(120, 60, 40))     # a tall, narrow collage
        args = ("Updated %b %-d", 0.89, 0.08, 22, 10, "Fargo, North Dakota")
        self.assertEqual(self.display.stamp_reserve(*args[:5], ""), 0)
        reserve = self.display.stamp_reserve(*args)
        self.assertGreater(reserve, 0)
        out = self.display.mat_and_center(cap, 0.08, 0.89, 0.10, 0.95, 0.035, "top", reserve)
        birds_bottom = ImageChops.difference(out, Image.new("RGB", out.size, (252, 252, 251))).getbbox()[3]
        self.display.draw_updated_stamp(out, "Updated %b %-d", 0.89, 0.08, 0, 22, 10, "Fargo, North Dakota")
        line = ImageChops.difference(out, Image.new("RGB", out.size, (252, 252, 251))).crop(
            (0, birds_bottom, out.width, out.height)).getbbox()
        self.assertIsNotNone(line)
        self.assertGreater(line[1], 3)                             # clear paper between birds and text

    def test_text_is_filled_from_the_zip(self):
        import birdweather
        from unittest import mock
        cfg = dict(self.display.DEFAULTS, species_source="birdweather", zip="58103",
                   location_line="{city}, {st} {zip}")
        town = {"city": "Fargo", "state": "North Dakota", "st": "ND"}
        with mock.patch.object(birdweather, "place", return_value=town):
            self.assertEqual(self.display.location_text(cfg), "Fargo, ND 58103")
            self.assertEqual(self.display.location_text(dict(cfg, location_line="")), "")
        with mock.patch.object(birdweather, "place", side_effect=OSError("offline")):
            self.assertEqual(self.display.location_text(cfg), "")

    def test_place_reuses_the_geocode_cache(self):
        import tempfile
        import birdweather
        from unittest import mock
        path = os.path.join(tempfile.mkdtemp(), "geocode.json")
        with open(path, "w") as f:
            json.dump({"us/58103": [46.8, -96.8],
                       "us/58103#place": {"city": "Fargo", "state": "North Dakota", "st": "ND"}}, f)
        with mock.patch.object(birdweather, "_GEO_CACHE", path), \
                mock.patch.object(birdweather.urllib.request, "urlopen", side_effect=AssertionError("fetched")):
            self.assertEqual(birdweather.place("58103")["st"], "ND")
            self.assertEqual(birdweather.geocode("58103"), (46.8, -96.8))


class TimerDropInTests(unittest.TestCase):
    def test_boot_drop_in_keeps_the_repeat(self):
        """An empty On*Sec= clears every timer of the unit, so a drop-in that
        resets must restate the 15-minute repeat."""
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "systemd", "birdframe-timer-boot.conf")) as f:
            lines = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
        resets = [ln for ln in lines if ln.startswith("On") and ln.endswith("=")]
        if resets:
            self.assertTrue(any(ln.startswith("OnUnitActiveSec=") and not ln.endswith("=") for ln in lines))
