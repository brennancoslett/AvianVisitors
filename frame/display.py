#!/usr/bin/env python3
"""Frame-Pi client: turn a collage screenshot into Inky panel pixels.

Runs on the frame Pi (a 3 A+ or Zero 2 W) on a systemd timer. Each run it decides whether a
refresh is worth it (the species set or call-count brackets changed, and it
is not quiet hours), then crops the title and collage from the screenshot,
centres and mats them, and pushes the result to the Inky Impression 13.3"
(or the 7.3", with panel = "e673").
``--preview out.png`` writes an approximate 6-ink dither instead, so the
look can be checked on any machine without the panel.
"""
from __future__ import annotations

import argparse
import fcntl
import base64
import hashlib
import inspect
import io
import json
import os
import re
import statistics
import sys
import time
import urllib.request
from datetime import datetime

from PIL import Image, ImageChops, ImageDraw

try:
    import fsutil
except ImportError:     # loaded by file path (tests) without frame/ on sys.path: find the siblings here
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import fsutil

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    import tomli as tomllib

PANEL_W, PANEL_H = 1200, 1600  # portrait; the panel itself is 1600x1200

# Portrait canvas size for each supported panel. "" keeps the original 13.3"
# geometry so existing configs behave exactly as before. Both 7.3" Inky
# Impressions are 800x480 with a 160 x 96 mm active area (0.2 mm pixels).
PANELS = {
    "": (1200, 1600),
    "el133uf1": (1200, 1600),   # Inky Impression 13.3" (Spectra 6)
    "e673": (480, 800),         # Inky Impression 7.3" 2025 Edition (Spectra 6)
    "ac073tc1a": (480, 800),    # original Inky Impression 7.3" (7-colour)
}


def configure_panel(panel):
    """Point the module-level canvas size at the configured panel."""
    global PANEL_W, PANEL_H
    if panel not in PANELS:
        raise ValueError(f"unknown panel {panel!r}; use one of: "
                         + ", ".join(repr(k) for k in PANELS if k))
    PANEL_W, PANEL_H = PANELS[panel]


# Approximate Spectra-6 inks, used only for --preview. On hardware the Inky
# library maps to the panel's real palette.
SPECTRA6 = [(236, 234, 223), (26, 26, 28), (165, 60, 56),
            (198, 176, 74), (49, 71, 130), (58, 110, 72)]

DEFAULTS = {
    "base_url": "http://birdnet.local",
    "species_source": "",   # "" = the recent API; "birdweather" = one station or a ZIP
    "zip": "",              # BirdWeather ZIP / postal code (use one locator only)
    "bw_station_id": "",    # public BirdWeather station ID (use instead of zip)
    "bw_days": 7,           # BirdWeather lookback window, in days
    "bw_country": "us",     # geocoder country for the ZIP
    "auto_zip": False,      # find the ZIP from the Wi-Fi's location (locate.py); zip is the fallback
    "bw_birds": 10,         # how many of the top BirdWeather species to draw
    "hours": 24,
    "image": "",            # local PNG written by the shooter
    "image_url": "",        # or a published screenshot URL
    "shoot": False,         # or capture inline (needs a browser; the 3 A+ and Zero 2 W both handle it)
    "renderer": "browser",  # "local" draws BirdWeather collages without a browser (Pi Zero W)
    "collage_box": "tall",  # local renderer's collage box: "tall" (3.5x5 mat), "tall46" (4x6 mat), "classic"
    "label_min_px": 11,     # local renderer: smallest bird-name size, in CSS px (the browser uses 11)
    "bird_outline_px": 0,   # local renderer: dark rim around each bird, in CSS px (0 = none)
    "shoot_title": None, "shoot_subtitle": None,
    "shoot_headline_px": 42, "shoot_eyebrow_px": 18, "shoot_lowercase": False,
    "shoot_mat": 0.04, "shoot_small_floor": 0.04, "shoot_count_exp": 0.65,
    "bird_names": False,
    "mat": 0.0,             # extra global shrink of the content inside the A5 opening
    "opening": 0.7071,      # opening height as a panel fraction; 0.7071 preserves A5
    "rotate": 90,           # 90 or 270 if the frame hangs the other way up
    "saturation": 0.6,
    "panel": "",            # "e673" = 7.3" Spectra 6; "el133uf1" = 13.3"; "" = 13.3" layout + auto-detect
    "title_frac": 0.065,    # title height as a fraction of the opening height
    "collage_frac": 0.66,   # max collage width as a fraction of the opening width
    "gap_frac": 0.1,        # title-to-collage gap as a fraction of the opening height
    "content_align": "center",  # "top" pins the title + collage to the top of the opening
    "updated_stamp": "",    # strftime format for a "last updated" line under the collage; "" = off
    "updated_stamp_px": 0,  # its size in panel px; 0 = fit the mat margin
    "updated_stamp_offset": 0,  # lift it this many panel px (if the mat's window is a touch short)
    "location_line": "",    # a line above the stamp naming the ZIP's town: {city}, {state}, {st}, {zip}; "" = off
    "boot_status": False,   # first run after a boot: show "Starting up", wait for the internet, redraw
    "panel_speed": "",      # Inky refresh for the birds: "normal", "medium", "fast" ("" = the library's)
    "card_speed": "fast",   # refresh for status cards: mostly black and white, so fast loses nothing
    "quiet_start": 0, "quiet_end": 0,    # 0/0 = no quiet hours
    "heal_hours": 24,
    "state": "~/.birdframe/state.json",
    "cache": "~/.birdframe",
    "bundle_root": "~/.birdframe/bundles",
    "timeout": 180,      # seconds; a Zero 2 W needs ~70-120s to shoot the collage
    "basic_user": None, "basic_pass": None,
}


def _auth(cfg):
    if not cfg.get("basic_user"):
        return None
    raw = f"{cfg['basic_user']}:{cfg.get('basic_pass') or ''}".encode()
    return "Basic " + base64.b64encode(raw).decode()


# --- change detection -------------------------------------------------------
def slugify(sci):
    return re.sub(r"[^a-z0-9]+", "-", sci.lower()).strip("-")


def _bucket(n):
    for i, edge in enumerate((1, 2, 5, 15, 40, 100, 300, 1000)):
        if n <= edge:
            return i
    return 8


def fetch_recent(base, hours, timeout, auth=None):
    url = f"{base.rstrip('/')}/avian/api/birdnet-api.php?action=recent&hours={hours}"
    req = urllib.request.Request(url, headers={"User-Agent": "AvianVisitors-frame/1.0"})
    if auth:
        req.add_header("Authorization", auth)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read(2_000_000))
    if not isinstance(data, dict) or not isinstance(data.get("species"), list):
        raise ValueError("recent API has no species list")
    return data["species"]


def signature(species, scope=""):
    items = sorted((slugify(s["sci"]), _bucket(int(s.get("n") or 1))) for s in species)
    material = [scope, items] if scope else items
    return hashlib.sha256(json.dumps(material).encode()).hexdigest()[:16]


def birdweather_locator(cfg):
    """Return (kind, value) for the one configured BirdWeather source."""
    station = cfg.get("bw_station_id")
    has_station = station not in (None, "", 0)
    zip_code = cfg.get("zip")
    has_zip = isinstance(zip_code, str) and bool(zip_code.strip())
    if has_station and has_zip:
        raise ValueError("BirdWeather config must use either bw_station_id or zip, not both")
    if has_station:
        import birdweather
        return "station", birdweather.station_id(station)
    if has_zip:
        return "zip", zip_code.strip()
    raise ValueError("BirdWeather config needs bw_station_id or zip")


def apply_auto_zip(cfg, resolve=None):
    """auto_zip: point the BirdWeather ZIP at wherever the frame's network is."""
    if not cfg.get("auto_zip") or cfg.get("species_source") != "birdweather" or cfg.get("bw_station_id"):
        return
    try:
        if resolve is None:
            import locate
            resolve = locate.resolve
        path = os.path.join(os.path.expanduser(cfg["cache"]), "location.json")
        found = resolve(path, (cfg.get("zip", ""), cfg.get("bw_country", "us")))
    except Exception as e:
        print(f"auto_zip failed: {e}", file=sys.stderr)
        return
    if found.get("zip"):
        cfg["zip"], cfg["bw_country"] = found["zip"], found["country"]
        place = f" ({found['place']})" if found.get("place") else ""
        print(f"location: {found['zip']}{place}, {found['how']}", flush=True)


def birdweather_signature_scope(cfg):
    kind, value = birdweather_locator(cfg)
    if kind == "station":
        return f"birdweather:station:{value}:days:{cfg['bw_days']}"
    return f"birdweather:zip:{cfg['bw_country']}:{value}:days:{cfg['bw_days']}"


def fetch_species(cfg, auth=None, drawable=None):
    """The species list the signature is built from: the BirdNET-Pi recent API
    by default, or BirdWeather detections from one station or near a ZIP when
    species_source = "birdweather"."""
    if cfg.get("species_source") == "birdweather":
        import birdweather
        kind, value = birdweather_locator(cfg)
        inventory = {} if drawable is None else {"drawable": drawable}
        if kind == "station":
            return birdweather.species_for_station(
                value, target=cfg["bw_birds"], days=cfg["bw_days"], **inventory
            )
        return birdweather.species_for_zip(
            value,
            country=cfg["bw_country"],
            target=cfg["bw_birds"],
            days=cfg["bw_days"],
            **inventory,
        )
    return fetch_recent(cfg["base_url"], cfg["hours"], cfg["timeout"], auth)


# --- image ------------------------------------------------------------------
def get_image(src, timeout, auth=None):
    if re.match(r"^https?://", src):
        req = urllib.request.Request(src, headers={"User-Agent": "AvianVisitors-frame/1.0"})
        if auth:
            req.add_header("Authorization", auth)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return Image.open(io.BytesIO(r.read(20_000_000))).convert("RGB")
    return Image.open(os.path.expanduser(src)).convert("RGB")


def fit_panel(img, paper=None):
    """Fit img onto a panel-sized canvas without distorting it. The capture is
    3:4 but a 7.3" panel is 3:5, so a plain resize would squash the birds."""
    if img.size == (PANEL_W, PANEL_H):
        return img
    paper = paper or _paper(img)
    s = min(PANEL_W / img.width, PANEL_H / img.height)
    nw, nh = max(1, round(img.width * s)), max(1, round(img.height * s))
    canvas = Image.new("RGB", (PANEL_W, PANEL_H), paper)
    canvas.paste(img.resize((nw, nh), Image.LANCZOS), ((PANEL_W - nw) // 2, (PANEL_H - nh) // 2))
    return canvas


def _paper(img):
    """Median of the four corners, robust to a stray inked corner."""
    w, h = img.size
    # Sample 4 px in from each corner, clamped so a tiny image can't index outside.
    x0, y0 = min(4, (w - 1) // 2), min(4, (h - 1) // 2)
    x1, y1 = max(w - 5, w - 1 - x0), max(h - 5, h - 1 - y0)
    px = (img.getpixel(p) for p in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)))
    return tuple(int(statistics.median(c)) for c in zip(*px))


# The opening is a 1:sqrt(2) rectangle centred in the panel. `opening` sets
# how much of the panel height it covers; 0.7071 preserves the A5 default.
def opening_size(opening):
    if isinstance(opening, bool):
        raise ValueError("opening must be greater than 0 and at most 1")
    try:
        opening = float(opening)
    except (TypeError, ValueError) as exc:
        raise ValueError("opening must be greater than 0 and at most 1") from exc
    if not 0 < opening <= 1:
        raise ValueError("opening must be greater than 0 and at most 1")
    h = PANEL_H * opening
    # On the narrower 7.3" panel a tall opening's 1:sqrt(2) width can exceed the
    # glass; clamp so content never runs off the sides. A no-op on the 13.3".
    return min(h / 1.41421, PANEL_W), h


def _place(content, paper, mat, opening):
    box_w, box_h = opening_size(opening)
    s = min(box_w * (1 - mat) / content.width, box_h * (1 - mat) / content.height)
    nw, nh = max(1, round(content.width * s)), max(1, round(content.height * s))
    content = content.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGB", (PANEL_W, PANEL_H), paper)
    canvas.paste(content, ((PANEL_W - nw) // 2, (PANEL_H - nh) // 2))
    return canvas


def _region_bbox(img, paper, y0, y1):
    region = img.crop((0, y0, img.width, y1))
    diff = ImageChops.difference(region, Image.new("RGB", region.size, paper))
    bb = diff.convert("L").point(lambda p: 255 if p > 34 else 0).getbbox()
    return None if not bb else (bb[0], y0 + bb[1], bb[2], y0 + bb[3])


def _scale_w(img, target_w):
    s = target_w / img.width
    return img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)


def _scale_h(img, target_h):
    s = target_h / img.height
    return img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)


def _centroid_x(img, paper):
    """Horizontal centre of ink weight (what the eye reads as centred)."""
    m = ImageChops.difference(img, Image.new("RGB", img.size, paper)).convert("L")
    cols = list(m.resize((img.width, 1), Image.BOX).tobytes())
    total = sum(cols) or 1
    return sum(x * v for x, v in enumerate(cols)) / total


# Content layout inside the A5 opening: the title and collage are sized
# independently (as fractions of the opening width), so tuning one leaves the
# other untouched. gap is a fraction of the opening height.
TITLE_H_FRAC, COLLAGE_FRAC, GAP_FRAC = 0.065, 0.66, 0.1


def mat_and_center(img, mat, opening, title_frac=TITLE_H_FRAC,
                   collage_frac=COLLAGE_FRAC, gap_frac=GAP_FRAC, align="center", reserve=0):
    """Crop the title and collage, size each to a fraction of the opening,
    stack with a gap, and centre on the panel. Works from the full-resolution
    capture so the small 7.3" panel is resampled only once. `reserve` keeps
    that many px free at the bottom of the box (for the location line)."""
    img = img.convert("RGB")
    paper = _paper(img)
    mask = ImageChops.difference(img, Image.new("RGB", img.size, paper))
    mask = mask.convert("L").point(lambda p: 255 if p > 34 else 0)
    full = mask.getbbox()
    if not full:
        return fit_panel(img, paper)
    levels = list(mask.resize((1, img.height), Image.BOX).tobytes())  # per-row content
    top, bot = full[1], full[3]
    split, run = None, 0
    for y in range(top, bot):
        if levels[y] <= 2:
            run += 1
            if run >= 60:  # split below the headline; a 60px band clears the ~30px eyebrow/headline gap so the title stays whole
                cy = y
                while cy < bot and levels[cy] <= 2:
                    cy += 1
                split = (y - run + 1, cy)
                break
        else:
            run = 0
    tb = _region_bbox(img, paper, top, split[0]) if split else None
    cb = _region_bbox(img, paper, split[1], bot + 1) if split else None
    ow, oh = opening_size(opening)
    box_w, box_h = ow * (1 - mat), oh * (1 - mat)
    if not (tb and cb):
        return _place(img.crop(full), paper, mat, opening)
    title = _scale_h(img.crop(tb), box_h * title_frac)
    gap = round(box_h * gap_frac)
    # Size the collage to fill the room left under the fixed-size title,
    # binding on whichever of width or remaining height runs out first, so the
    # title stays a consistent size whether the collage is tall or compact
    # instead of ballooning when the collage happens to be short.
    coll = img.crop(cb)
    cs = min(box_w * collage_frac / coll.width, (box_h - title.height - gap - reserve) / coll.height)
    collage = coll.resize((max(1, round(coll.width * cs)), max(1, round(coll.height * cs))), Image.LANCZOS)
    ccx = _centroid_x(collage, paper)  # centre the collage by ink weight, not bbox
    half = max(ccx, collage.width - ccx)
    # A wildly off-centre collage can push the centroid-mirrored width (2*half)
    # past the A5 opening; shrink only the collage, never the fixed-size title,
    # so nothing spills under the physical mat.
    if 2 * half > box_w:
        s = box_w / (2 * half)
        collage = collage.resize((max(1, round(collage.width * s)), max(1, round(collage.height * s))), Image.LANCZOS)
        ccx = round(ccx * s)
        half = max(ccx, collage.width - ccx)
    cw = round(max(title.width, 2 * half))
    comp = Image.new("RGB", (cw, title.height + gap + collage.height), paper)
    comp.paste(title, ((cw - title.width) // 2, 0))
    comp.paste(collage, (round(cw / 2 - ccx), title.height + gap))
    canvas = Image.new("RGB", (PANEL_W, PANEL_H), paper)
    # "top" hands any room the collage leaves to the bottom of the opening
    # instead of splitting it above the title and below the collage.
    y = round((PANEL_H - box_h) / 2) if align == "top" else (PANEL_H - comp.height) // 2
    canvas.paste(comp, ((PANEL_W - comp.width) // 2, y))
    return canvas


def location_text(cfg, timeout=10):
    """location_line filled in with the BirdWeather ZIP's town, or "" (off,
    station mode, or the town couldn't be found)."""
    fmt = cfg.get("location_line")
    if not fmt or cfg.get("species_source") != "birdweather":
        return ""
    try:
        kind, value = birdweather_locator(cfg)
        if kind != "zip":
            return ""
        import birdweather
        town = birdweather.place(value, cfg.get("bw_country", "us"), timeout)
        return fmt.format(zip=value, **town) if town else ""
    except Exception as e:
        print(f"location line: {e}", file=sys.stderr)
        return ""


def stamp_reserve(fmt, opening, mat, px=0, offset=0, above="", pad=6):
    """How far the location line reaches up into the content box, plus `pad`:
    the room mat_and_center keeps clear so no bird can touch it."""
    if not (fmt and above):
        return 0
    probe = Image.new("L", (PANEL_W, PANEL_H), 0)
    draw_updated_stamp(probe, fmt, opening, mat, 0, px, offset, above, fill=255)
    top = probe.getbbox()[1]
    ow, oh = opening_size(opening)
    return max(0, round(PANEL_H / 2 + oh * (1 - mat) / 2 - top + pad))


def draw_updated_stamp(img, fmt, opening, mat, when, px=0, offset=0, above="", fill=(26, 26, 28)):
    """Write when the panel was last redrawn, small and centred in the mat
    margin under the content. Shows the refresh time, not the last detection:
    the frame redraws whenever the birds change and at least every heal_hours,
    so a stamp much older than that means the frame has stopped updating.
    `above` is an optional line (the location) set just over it."""
    if not fmt:
        return img
    from PIL import ImageFont
    text = time.strftime(fmt, time.localtime(when))
    ow, oh = opening_size(opening)
    margin = oh * max(mat, 0.04) / 2          # strip between the content and the opening edge
    px = int(px) or max(10, round(min(margin * 0.62, oh * 0.024)))
    path = None
    try:
        from fonts import _font_file          # not render_local: that would import numpy just for this
        path = _font_file("italic")
    except Exception:
        pass
    try:
        font = ImageFont.truetype(path, px) if path else ImageFont.load_default(px)
    except OSError:
        font = ImageFont.load_default(px)
    draw = ImageDraw.Draw(img)
    l, t, r, b = draw.textbbox((0, 0), text, font=font)
    y_mid = PANEL_H / 2 + oh / 2 - margin / 2 - offset
    # The panel's black ink, so small type stays solid instead of dithering.
    draw.text(((PANEL_W - (r - l)) / 2 - l, y_mid - (b - t) / 2 - t), text, font=font, fill=fill)
    if above:
        al, at, ar, ab = draw.textbbox((0, 0), above, font=font)
        gap = round(px * 0.35)
        bottom = y_mid - (b - t) / 2 - gap      # just over the stamp's tallest letter
        draw.text(((PANEL_W - (ar - al)) / 2 - al, bottom - ab), above, font=font, fill=fill)
    return img


def quantize_spectra6(img):
    pal = Image.new("P", (1, 1))
    flat = [c for ink in SPECTRA6 for c in ink]
    flat += list(SPECTRA6[0]) * ((768 - len(flat)) // 3)  # pad the 256-entry palette with paper
    pal.putpalette(flat[:768])
    return img.convert("RGB").quantize(palette=pal, dither=Image.Dither.FLOYDSTEINBERG).convert("RGB")


def _draw_mat_box(img, opening):
    """Dev aid: outline the configured mat opening."""
    ow, oh = opening_size(opening)
    x0, y0 = round((PANEL_W - ow) / 2), round((PANEL_H - oh) / 2)
    ImageDraw.Draw(img).rectangle((x0, y0, PANEL_W - x0 - 1, PANEL_H - y0 - 1),
                                  outline=(170, 60, 56), width=2)


# --- hardware ---------------------------------------------------------------
def push_panel(img, rotate, saturation, panel="", speed="", region=None):
    """Rotate to the panel's landscape buffer and push. Lazy import so this
    module still loads on a machine without the Inky library."""
    if rotate not in (90, 270):
        print(f"rotate must be 90 or 270, not {rotate}; using 90", file=sys.stderr)
        rotate = 90
    if panel == "el133uf1":
        from inky.inky_el133uf1 import Inky
        dev = Inky(resolution=(1600, 1200))
    elif panel == "e673":
        from inky.inky_e673 import Inky
        # The 2025 7.3" refreshes in ~32 s at NORMAL, ~24 s at MEDIUM and ~16 s at FAST;
        # the faster ones trade a little blue/green saturation.
        rate = getattr(Inky, str(speed).upper(), None) if speed else None
        dev = Inky(resolution=(800, 480), **({"speed": rate} if rate is not None else {}))
    elif panel == "ac073tc1a":
        from inky.inky_ac073tc1a import Inky
        dev = Inky(resolution=(800, 480))
    else:
        from inky.auto import auto
        dev = auto()
    buf = img.rotate(rotate, expand=True)
    if buf.size != (dev.width, dev.height):
        print(f"panel is {dev.width}x{dev.height} but the layout is {buf.width}x{buf.height}; "
              f"set panel in config.toml to match (e.g. panel = \"e673\" for the 7.3\")",
              file=sys.stderr)
        buf = buf.resize((dev.width, dev.height), Image.LANCZOS)
    kw = {"saturation": saturation} if "saturation" in inspect.signature(dev.set_image).parameters else {}
    dev.set_image(buf, **kw)
    if region and hasattr(dev, "set_region"):    # refresh only this (x, y, w, h) of the rotated image
        dev.set_region(*region)
    dev.show()


# --- state ------------------------------------------------------------------
def save_panel_copy(cfg, img):
    """Keep what's on the glass now, in its six inks, as cache/panel.png for
    remote checks."""
    try:
        shown = os.path.join(os.path.expanduser(cfg["cache"]), "panel.png")
        quantize_spectra6(img).save(shown + ".tmp", "PNG")
        fsutil.commit(shown + ".tmp", shown)
    except Exception as e:
        print(f"could not save panel.png: {e}", file=sys.stderr)


def load_state(path):
    try:
        with open(os.path.expanduser(path)) as f:
            return json.load(f)
    except Exception:
        return {"signature": None, "last_refresh": 0}


def save_state(path, sig, when, **extra):
    """Write the signature and refresh time, keeping any other saved keys
    (such as capture_key) unless `extra` replaces them."""
    path = os.path.expanduser(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    data = {k: v for k, v in load_state(path).items() if k not in ("signature", "last_refresh")}
    data.update(extra)
    data.update(signature=sig, last_refresh=when)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)  # atomic: a power cut can't leave a half-written file


# --- boot status ---------------------------------------------------------------
# With boot_status on, the timer's first run after each boot (OnBootSec) shows
# a "Starting up" card, waits for the internet and the clock, then redraws the
# birds even if they haven't changed. It has to fit the service's 300 s
# TimeoutStartSec: a card push is ~40 s and a render ~90 s on a Pi Zero W.
BOOT_ONLINE_WAIT = 150     # seconds to wait for the internet before "No internet yet"
BOOT_PROBE = "https://app.birdweather.com/"
BOOT_CARD_MARKER = "/run/birdframe/card-shown"   # boot_card.py already showed "Starting up" this boot
BOOT_FOOTER_CLAIM = "/run/birdframe/footer-claimed"  # boot_card.py will draw the connected footer
BOOT_FOOTER_BUSY = "/run/birdframe/footer-busy"  # boot_card.py is refreshing the connected footer
BOOT_FOOTER_SHOWN = "/run/birdframe/footer-shown"


def first_run_this_boot(cfg, boot_id_path="/proc/sys/kernel/random/boot_id"):
    """True once per boot: compares the kernel's boot ID with the last one seen."""
    try:
        with open(boot_id_path) as f:
            current = f.read().strip()
    except OSError:
        return False
    seen_path = os.path.join(os.path.expanduser(cfg["cache"]), "boot_id")
    try:
        with open(seen_path) as f:
            if f.read().strip() == current:
                return False
    except OSError:
        pass
    os.makedirs(os.path.dirname(seen_path), exist_ok=True)
    with open(seen_path, "w") as f:
        f.write(current + "\n")
    return True


def _have_route():
    """True once some interface carries the default route (cheap; no network I/O)."""
    try:
        with open("/proc/net/route") as f:
            return any(line.split()[1:2] == ["00000000"] for line in f.readlines()[1:])
    except OSError:
        return True                 # can't tell: let the probe decide


def _online(timeout=15):
    if not _have_route():
        return False
    try:
        urllib.request.urlopen(urllib.request.Request(BOOT_PROBE, method="HEAD"), timeout=timeout).close()
        return True
    except Exception:
        return False


def _clock_synced():
    try:
        import subprocess
        out = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                             capture_output=True, text=True, timeout=10).stdout.strip()
        return out != "no"          # "yes", or no timedatectl at all: don't wait
    except Exception:
        return True


def show_status(cfg, kind, title, body, push=None):
    """Put a status card on the panel. Clears the saved signature so the next
    successful check redraws the birds instead of leaving the card up."""
    from status_card import card
    img = card(kind, title, body, (PANEL_W, PANEL_H), opening_size(cfg["opening"]))
    try:
        (push or push_panel)(img, cfg["rotate"], cfg["saturation"], cfg.get("panel", ""),
                             speed=cfg.get("card_speed", "fast"))
    except Exception as e:
        print(f"status card failed: {e}", file=sys.stderr)
        return
    save_panel_copy(cfg, img)
    state = load_state(cfg["state"])
    save_state(cfg["state"], None, state.get("last_refresh", 0))


def changed_region(before, after, rotate, pad=6):
    """(x, y, w, h) of the pixels that differ, in the panel's rotated frame."""
    a, b = before.rotate(rotate, expand=True), after.rotate(rotate, expand=True)
    box = ImageChops.difference(a, b).getbbox()
    if not box:
        return None
    x0, y0 = max(0, box[0] - pad), max(0, box[1] - pad)
    x1, y1 = min(a.width, box[2] + pad), min(a.height, box[3] + pad)
    return x0, y0, x1 - x0, y1 - y0


def boot_connected(cfg, push=None, footer=None):
    """Once online, refresh just the start-up card's footer (Wi-Fi, Tailscale,
    "drawing today's birds") instead of the whole panel."""
    import boot_card
    from status_card import connected_footer
    before = boot_card.card_image(cfg)
    after = boot_card.card_image(cfg, footer=footer or connected_footer())
    region = changed_region(before, after, cfg["rotate"])
    if region is None:
        return
    print("connected footer: refreshing", flush=True)
    try:
        (push or push_panel)(after, cfg["rotate"], cfg["saturation"], cfg.get("panel", ""),
                             speed=cfg.get("card_speed", "fast"), region=region)
    except Exception as e:
        print(f"connected footer failed: {e}", file=sys.stderr)
        return
    print("connected footer: done", flush=True)
    save_panel_copy(cfg, after)


_pending = []       # a panel refresh still running in the background (the boot footer)


def finish_pending(markers=(BOOT_FOOTER_CLAIM, BOOT_FOOTER_BUSY), timeout=150.0):
    """Wait for a background panel refresh - ours, or boot_card.py's footer
    (claimed or under way) - before touching the panel again."""
    while _pending:
        _pending.pop().join()
    t0 = time.monotonic()
    while any(os.path.exists(m) for m in markers) and time.monotonic() - t0 < timeout:
        time.sleep(0.5)


def boot_sequence(cfg, *, online=_online, clock_synced=_clock_synced, sleep=time.sleep,
                  monotonic=time.monotonic, push=None, card_marker=BOOT_CARD_MARKER, background=False):
    """Returns True once online (go on and redraw), False if it gave up."""
    if os.path.exists(card_marker):    # the early card is up; just make sure the birds replace it
        state = load_state(cfg["state"])
        save_state(cfg["state"], None, state.get("last_refresh", 0))
    else:
        show_status(cfg, "info", "Starting up",
                    "Hello! The bird frame is starting up. Today's birds appear here in a few minutes.", push)
    t0 = monotonic()
    early_card = os.path.exists(card_marker)
    while not online():
        if monotonic() - t0 >= BOOT_ONLINE_WAIT:
            show_status(cfg, "error", "No internet yet",
                        "The frame can't get online. Check that the Wi-Fi router is on and has a 2.4 GHz "
                        "network. It keeps trying every 15 minutes and shows the birds once it's back.", push)
            return False
        sleep(0.5)
    footer_elsewhere = any(os.path.exists(m) for m in (BOOT_FOOTER_CLAIM, BOOT_FOOTER_BUSY, BOOT_FOOTER_SHOWN))
    if early_card and cfg.get("panel") == "e673" and not footer_elsewhere:
        if background:      # the refresh is ~16 s of waiting on the panel: fetch and render meanwhile
            import threading
            t = threading.Thread(target=boot_connected, args=(cfg, push), name="boot-footer")
            t.start()
            _pending.append(t)
        else:
            boot_connected(cfg, push)
    print("online", flush=True)
    cfg["_wait_clock"] = True       # wait for NTP only right before the "Updated" stamp
    return True


def wait_for_clock(clock_synced=_clock_synced, sleep=time.sleep):
    """No clock on a Pi: let NTP set it (up to ~60 s) before stamping the time."""
    for _ in range(120):
        if clock_synced():
            break
        sleep(0.5)
    print("clock set", flush=True)


def in_quiet_hours(cfg, hour):
    s, e = cfg["quiet_start"], cfg["quiet_end"]
    if s == e:
        return False
    return s <= hour < e if s < e else hour >= s or hour < e


def frame_url(url, bird_names):
    """Set the frame's label preference without disturbing other URL state."""
    import urllib.parse
    parts = urllib.parse.urlsplit(url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
             if k != "labels"]
    query.append(("labels", "1" if bird_names else "0"))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


# --- run --------------------------------------------------------------------
# Settings that change what the renderer draws (not where the panel puts it).
CAPTURE_KEYS = ("species_source", "renderer", "collage_box", "label_min_px", "bird_outline_px", "bird_names",
                "shoot_title", "shoot_subtitle", "shoot_mat", "shoot_small_floor", "shoot_count_exp")


def capture_key(cfg, sig):
    """Identifies a rendered collage: the birds (signature, which includes the
    bundle) plus the drawing settings. None when there's no signature."""
    if sig is None:
        return None
    material = json.dumps([sig, [cfg.get(k) for k in CAPTURE_KEYS]], sort_keys=True, default=str)
    return hashlib.sha256(material.encode()).hexdigest()[:16]


def reusable_capture(cfg, state, sig):
    """The saved collage if it was rendered from these birds and settings."""
    key = capture_key(cfg, sig)
    path = os.path.join(os.path.expanduser(cfg["cache"]), "frame.png")
    if key is None or state.get("capture_key") != key or not os.path.exists(path):
        return None
    try:
        with Image.open(path) as im:
            return im.convert("RGB")
    except Exception:
        return None


def obtain_image(cfg, species=None, bundle=None, *, capture=None):
    bundle_options = (
        {}
        if bundle is None
        else {
            "cutout_resolver": bundle.resolve,
            "dims_path": bundle.dims_path,
            "masks_path": bundle.masks_path,
            "bundle_assets": bundle.assets_response,
        }
    )
    if cfg.get("species_source") == "birdweather":
        if cfg.get("renderer", "browser") == "local":
            from render_local import render_birdweather
            box = cfg.get("collage_box", "tall")
            label_min_px = cfg.get("label_min_px", 11)
            outline_px = cfg.get("bird_outline_px", 0)

            def shoot_birdweather(*args, **kwargs):
                return render_birdweather(*args, box=box, label_min_px=label_min_px,
                                          outline_px=outline_px, **kwargs)
        else:
            from shoot import shoot_birdweather
        if species is None:  # gate skipped (--no-signature): fetch the list to render
            species = fetch_species(
                cfg,
                _auth(cfg),
                drawable=None if bundle is None else bundle.drawable_slugs,
            )
        out = os.path.join(os.path.expanduser(cfg["cache"]), "frame.png")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shoot_birdweather(out, species, title=cfg["shoot_title"], subtitle=cfg["shoot_subtitle"],
                          timeout_ms=cfg["timeout"] * 1000, bird_names=cfg["bird_names"],
                          capture=capture, **bundle_options)
        return Image.open(out).convert("RGB")
    if cfg.get("renderer", "browser") == "local":
        raise ValueError('renderer = "local" draws BirdWeather collages; set species_source = "birdweather"')
    if cfg["shoot"]:
        from shoot import shoot
        out = os.path.join(os.path.expanduser(cfg["cache"]), "shot.png")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shoot(cfg["base_url"], out, title=cfg["shoot_title"], subtitle=cfg["shoot_subtitle"],
              headline_px=cfg["shoot_headline_px"], eyebrow_px=cfg["shoot_eyebrow_px"],
              lowercase=cfg["shoot_lowercase"], mat=cfg["shoot_mat"],
              small_floor=cfg["shoot_small_floor"], count_exp=cfg["shoot_count_exp"], timeout_ms=cfg["timeout"] * 1000,
              user=cfg["basic_user"], password=cfg["basic_pass"], window_hours=cfg["hours"],
              bird_names=cfg["bird_names"], capture=capture, **bundle_options)
        return Image.open(out).convert("RGB")
    if bundle is not None:
        raise ValueError(
            "an active illustration bundle requires local or BirdWeather render mode"
        )
    src = cfg["image_url"] or cfg["image"]
    if not src:
        raise ValueError("set image, image_url, or shoot in config")
    # A pre-rendered frame is still someone's render, so ask it for names the
    # same way this Pi asks its own browser. A source that does not know the
    # parameter ignores it and sends what it always sent, so this is safe
    # against anything. URLs only: a local file path has no query string.
    if cfg["image_url"]:
        src = frame_url(src, cfg["bird_names"])
    return get_image(src, cfg["timeout"], _auth(cfg))


def run(cfg, preview=None, force=False, use_signature=True, mat_box=False):
    now = time.time()
    state = load_state(cfg["state"])
    sig = None
    species = None
    try:
        from bundle_runtime import active_bundle
        bundle = active_bundle(cfg.get("bundle_root"))
    except Exception as error:
        print(f"active bundle validation failed: {error}", file=sys.stderr)
        return False
    apply_auto_zip(cfg)
    if use_signature:
        try:
            if force:
                print("asking BirdWeather", flush=True)
            species = fetch_species(
                cfg,
                _auth(cfg),
                drawable=None if bundle is None else bundle.drawable_slugs,
            )
            scope = birdweather_signature_scope(cfg) if cfg.get("species_source") == "birdweather" else ""
            sig = signature(species, scope)
            if bundle is not None:
                sig = hashlib.sha256(
                    (sig + ":" + bundle.reference.get("selection_revision", bundle.reference["revision"])).encode()
                ).hexdigest()[:16]
        except Exception as e:
            print(f"signature fetch failed: {e}", file=sys.stderr)  # treat as no change
    heal_due = now - state.get("last_refresh", 0) >= cfg["heal_hours"] * 3600
    changed = (not use_signature) or (sig is not None and sig != state.get("signature"))
    if not force and not preview:
        if in_quiet_hours(cfg, datetime.now().hour):
            print("quiet hours; skip")
            return True
        if not changed and not heal_due:
            print("no change; skip")
            return True
        print("refresh:", "changed" if changed else "heal")

    reused = None if preview else reusable_capture(cfg, state, sig)
    try:
        capture = {}
        if reused is not None:      # same birds and drawing settings as the saved collage: skip the render
            print("same birds as the last render; reusing it")
            img = reused
        else:
            img = obtain_image(cfg, species, bundle, capture=capture)
        if "species" in capture:
            scope = birdweather_signature_scope(cfg) if cfg.get("species_source") == "birdweather" else ""
            sig = signature(capture["species"], scope)
            if bundle is not None:
                sig = hashlib.sha256(
                    (sig + ":" + bundle.reference.get("selection_revision", bundle.reference["revision"])).encode()
                ).hexdigest()[:16]
    except Exception as e:
        print(f"could not get image: {e}", file=sys.stderr)  # keep last panel image
        return False
    place = location_text(cfg)
    stamp = (cfg.get("updated_stamp", ""), cfg["opening"], cfg["mat"])
    stamp_size = (cfg.get("updated_stamp_px", 0), cfg.get("updated_stamp_offset", 0))
    img = mat_and_center(img, cfg["mat"], cfg["opening"], cfg["title_frac"],
                         cfg["collage_frac"], cfg["gap_frac"], cfg.get("content_align", "center"),
                         stamp_reserve(*stamp, *stamp_size, place))
    if cfg.pop("_wait_clock", False) and cfg.get("updated_stamp"):
        wait_for_clock()
        now = time.time()
    img = draw_updated_stamp(img, *stamp, now, *stamp_size, place)
    if preview:
        out = quantize_spectra6(img)
        if mat_box:
            _draw_mat_box(out, cfg["opening"])
        out.save(preview)
        print(f"wrote preview {preview}")
        return True
    if _pending or os.path.exists(BOOT_FOOTER_BUSY) or os.path.exists(BOOT_FOOTER_CLAIM):
        print("waiting for the footer refresh", flush=True)
    finish_pending()
    print("drawing the birds", flush=True)
    try:
        push_panel(img, cfg["rotate"], cfg["saturation"], cfg.get("panel", ""), speed=cfg.get("panel_speed", ""))
    except Exception as e:
        print(f"panel push failed: {e}", file=sys.stderr)
        return False
    extra = {}
    if reused is None and cfg.get("species_source") == "birdweather" and sig is not None:
        extra["capture_key"] = capture_key(cfg, sig)     # frame.png now holds this render
    save_state(cfg["state"], sig if sig is not None else state.get("signature"), now, **extra)
    save_panel_copy(cfg, img)
    print("panel updated")
    return True


def load_config(path):
    cfg = dict(DEFAULTS)
    if path:
        with open(os.path.expanduser(path), "rb") as f:
            cfg.update(tomllib.load(f))
    return cfg


def main():
    ap = argparse.ArgumentParser(description="Push the collage screenshot to the Inky panel.")
    ap.add_argument("--config")
    ap.add_argument("--base-url")
    ap.add_argument("--image")
    ap.add_argument("--image-url")
    ap.add_argument("--preview", help="write a 6-ink preview PNG instead of pushing")
    ap.add_argument("--rotate", type=int)
    ap.add_argument("--force", action="store_true", help="refresh even if unchanged")
    ap.add_argument("--no-signature", action="store_true", help="skip change detection")
    ap.add_argument("--mat-box", action="store_true", help="dev: outline the mat window on the preview")
    ap.add_argument("--wait-lock", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    cfg = load_config(args.config)
    configure_panel(cfg.get("panel", ""))
    if cfg.get("renderer", "browser") not in ("browser", "local"):
        print(f'renderer must be "browser" or "local", not {cfg["renderer"]!r}', file=sys.stderr)
        return 1
    for key in ("base_url", "image", "image_url"):
        val = getattr(args, key)
        if val:
            cfg[key] = val
    if args.rotate is not None:
        cfg["rotate"] = args.rotate
    # One render at a time. A manual --force colliding with the timer's run
    # pushes two refreshes into the panel mid-cycle; on the 13.3" (two
    # half-panel controllers) that shows a split image and can wedge one
    # controller until a full power cycle. The lock lives in the cache dir
    # and is dropped automatically on exit.
    lock_path = os.path.join(os.path.expanduser(cfg["cache"]), ".render.lock")
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    lock = open(lock_path, "w")
    try:
        flags = fcntl.LOCK_EX if args.wait_lock else fcntl.LOCK_EX | fcntl.LOCK_NB
        fcntl.flock(lock, flags)
    except OSError:
        print("another render is in progress; skipping")
        return 0
    force = args.force
    if cfg.get("boot_status") and not args.preview and first_run_this_boot(cfg):
        print("first run since boot: start-up card")
        if not boot_sequence(cfg, background=True):
            print("offline; showing the no-internet card")
            return 0
        force = True
    succeeded = run(
        cfg,
        preview=args.preview,
        force=force,
        use_signature=not args.no_signature,
        mat_box=args.mat_box,
    )
    finish_pending()                    # never exit mid-refresh
    if succeeded and cfg.get("boot_status") and not args.preview:
        try:                    # keep boot_card.py's ready-made start-up card current
            import boot_card
            if boot_card.ensure_built(cfg):
                print("saved the start-up card for the next boot")
        except Exception as e:
            print(f"could not save the start-up card: {e}", file=sys.stderr)
    return 0 if succeeded else 1


if __name__ == "__main__":
    raise SystemExit(main())
