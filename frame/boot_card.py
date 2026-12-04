#!/usr/bin/env python3
"""Show the "Starting up" card as early in boot as possible.

birdframe-card.service runs this as soon as the root file system is writable,
before the network or the frame's timer, and leaves a marker in /run so
display.py's boot_status run doesn't push the same card again.

On a Pi Zero W most of a normal panel push is Python start-up (numpy alone
takes ~4.5 s), and at boot it competes with everything else for one core. So
display.py prepares the card ahead of time (ensure_built): the exact bytes the
panel's frame memory takes, saved in the cache. At boot this script loads
only Pimoroni's E673 driver module, with numpy and Pillow stubbed out since
nothing here touches them, and sends those bytes through the driver's own
setup() and _update(), so the panel's power sequence is exactly the library's.

    sudo cp systemd/birdframe-card.service /etc/systemd/system/
    sudo systemctl enable birdframe-card.service
"""
import fcntl
import hashlib
import json
import os
import socket
import sys
import time
import types

import fsutil

HERE = os.path.dirname(os.path.abspath(__file__))
MARKER = "/run/birdframe/card-shown"
CARD_VERSION = 2           # bump when the card's text or layout (or what the meta records) changes
FOOTER_CLAIM = "/run/birdframe/footer-claimed"  # this process will draw the connected footer
FOOTER_BUSY = "/run/birdframe/footer-busy"     # the connected footer is refreshing right now
FOOTER_SHOWN = "/run/birdframe/footer-shown"   # ...and has been shown this boot
FRAME_BYTES = 800 * 480 // 2   # the E673's frame memory: two 4-bit pixels per byte
TITLE = "Starting up"
BODY = ("Hello! The bird frame is starting up and joining the Wi-Fi. Today's birds appear here "
        "in a few minutes.")


def _paths(cache):
    cache = os.path.expanduser(cache)
    return os.path.join(cache, "boot-card.bin"), os.path.join(cache, "boot-card.json")


def _key(cfg):
    parts = [CARD_VERSION, cfg.get("panel", ""), cfg["opening"], cfg["rotate"], cfg["saturation"],
             socket.gethostname(), TITLE, BODY]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]


def card_image(cfg, footer=None):
    """The start-up card as display.py lays it out (portrait, before rotation).
    The default footer is just the hostname: at boot there are no addresses or
    a trustworthy clock yet."""
    import display
    from status_card import card
    # display.py may be running as __main__, making this a second, unconfigured
    # copy of the module: set its panel size here rather than rely on the caller.
    display.configure_panel(cfg.get("panel", ""))
    return card("info", TITLE, BODY, (display.PANEL_W, display.PANEL_H), display.opening_size(cfg["opening"]),
                footer=footer or [socket.gethostname()])


def ensure_built(cfg):
    """Render the card into the panel's packed frame-memory bytes if the saved
    copy is missing or out of date. Run from display.py, where numpy and the
    Inky library are loaded anyway."""
    bin_path, meta_path = _paths(cfg["cache"])
    key = _key(cfg)
    try:
        with open(meta_path) as f:
            if (json.load(f).get("key") == key and os.path.exists(bin_path)
                    and os.path.getsize(bin_path) == FRAME_BYTES):
                return False
    except (OSError, ValueError):
        pass
    if cfg.get("panel") != "e673":
        return False                    # the fast path speaks the 7.3" Spectra 6 (E673) only
    img = card_image(cfg)
    from inky.inky_e673 import Inky
    dev = Inky(resolution=(800, 480))
    dev.set_image(img.rotate(cfg["rotate"], expand=True), saturation=cfg["saturation"])
    panel = dev._transform(dev.buf).flatten()          # what Inky.show() does before _update()
    packed = (((panel[::2] << 4) & 0xF0) | (panel[1::2] & 0x0F)).astype("uint8").tobytes()
    tmp = bin_path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(packed)
    fsutil.commit(tmp, bin_path)
    with open(meta_path + ".tmp", "w") as f:
        # What the numpy-free footer needs to quantize exactly like Inky.set_image.
        json.dump({"key": key, "bytes": len(packed), "palette": list(dev._palette_blend(cfg["saturation"])),
                   "remap": [0, 1, 2, 3, 5, 6], "rotation": dev.rotation, "h_flip": bool(dev.h_flip),
                   "v_flip": bool(dev.v_flip), "cols": dev.cols, "rows": dev.rows}, f)
    fsutil.commit(meta_path + ".tmp", meta_path)
    return True


def _driver():
    """inky.inky_e673 without numpy, Pillow or the package's __init__."""
    import importlib.util
    for name in ("numpy", "PIL", "PIL.Image"):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules["PIL"].Image = sys.modules["PIL.Image"]
    root = None
    for base in sys.path:
        if os.path.isfile(os.path.join(base, "inky", "inky_e673.py")):
            root = os.path.join(base, "inky")
            break
    if root is None:
        raise ImportError("inky not found")
    pkg = types.ModuleType("inky")
    pkg.__path__ = [root]
    sys.modules["inky"] = pkg
    spec = importlib.util.spec_from_file_location("inky.inky_e673", os.path.join(root, "inky_e673.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["inky.inky_e673"] = mod
    spec.loader.exec_module(mod)
    return mod


def fast_show(data, speed_name="fast"):
    mod = _driver()
    import inspect
    dev = mod.Inky.__new__(mod.Inky)                    # skip __init__: it reads the EEPROM and allocates with numpy
    speed = getattr(mod.Inky, str(speed_name).upper(), None)    # FAST: ~16 s instead of ~32 s on this panel
    if speed is None:
        speed = inspect.signature(mod.Inky.__init__).parameters["speed"].default
    dev._spi_bus = None
    dev._gpio = None
    dev._gpio_setup = False
    dev.cs_pin, dev.dc_pin, dev.reset_pin, dev.busy_pin = mod.CS0_PIN, mod.DC_PIN, mod.RESET_PIN, mod.BUSY_PIN
    dev.cs_channel = 0
    dev.speed = speed
    dev.border_colour = mod.WHITE
    dev.region = None
    dev._update(list(data))
    return mod, dev


def _drop_stubs():
    """Take the numpy/Pillow stand-ins back out so the real Pillow can load."""
    for name in ("PIL.Image", "PIL", "numpy"):
        mod = sys.modules.get(name)
        if mod is not None and getattr(mod, "__file__", None) is None and not hasattr(mod, "__path__"):
            del sys.modules[name]


def _have_route(iface="wlan0"):
    """True once iface carries the default route (a cheap read, no NetworkManager)."""
    try:
        with open("/proc/net/route") as f:
            return any(line.split()[:2] == [iface, "00000000"] for line in f.readlines()[1:])
    except OSError:
        return False


def pack_region(index_bytes, width, x, y, w, h):
    """Inky E673 _update_region() for an unrotated, unflipped panel, without
    numpy: the window's 4-bit pixels two to a byte, and its PTLW window.
    Columns snap outward to multiples of 4, as the driver does."""
    r0, r1, c0, c1 = y, y + h - 1, x & ~3, (x + w - 1) | 3
    n = c1 - c0 + 1
    hi_tab = bytes(((i & 0x0F) << 4) for i in range(256))
    lo_tab = bytes((i & 0x0F) for i in range(256))
    out = bytearray()
    for r in range(r0, r1 + 1):
        row = index_bytes[r * width + c0:r * width + c1 + 1]
        hi, lo = row[0::2].translate(hi_tab), row[1::2].translate(lo_tab)
        # disjoint nibbles: adding the two byte strings as big integers is a bytewise OR
        out += (int.from_bytes(hi, "big") + int.from_bytes(lo, "big")).to_bytes(n // 2, "big")
    be16 = lambda v: [(v >> 8) & 0xFF, v & 0xFF]  # noqa: E731
    return bytes(out), be16(c0) + be16(c1) + be16(r0) + be16(r1) + [0x01]


def quantize_indices(img, meta):
    """Inky.set_image() palette indices for an RGB image, without numpy."""
    from PIL import Image
    pal = Image.new("P", (1, 1))
    pal.putpalette(meta["palette"])
    q = img.convert("RGB").quantize(6, palette=pal, dither=Image.Dither.FLOYDSTEINBERG)
    table = bytes(meta["remap"][i] if i < len(meta["remap"]) else 0 for i in range(256))
    return q.tobytes().translate(table)


def connected_footer_push(config, mod, dev, wait=120.0):
    """After the start-up card: once online, refresh just the card's footer
    (Wi-Fi, Tailscale, "drawing today's birds") through the fast driver."""
    t0 = time.monotonic()
    while not _have_route():
        if time.monotonic() - t0 > wait:
            return False                     # display.py shows "No internet yet" itself
        time.sleep(0.5)
    _drop_stubs()
    sys.path.insert(0, HERE)
    import display
    from status_card import connected_footer
    full = display.load_config(config)
    _, meta_path = _paths(full["cache"])
    with open(meta_path) as f:
        meta = json.load(f)
    if (meta.get("rotation"), meta.get("h_flip"), meta.get("v_flip"), meta.get("cols")) != (0, False, False, 800):
        return False
    footer = connected_footer(ts_timeout=2)  # Tailscale only if it's already up: don't hold the footer for it
    before, after = card_image(full), card_image(full, footer=footer)
    region = display.changed_region(before, after, full["rotate"])
    if region is None:
        return False
    land = after.rotate(full["rotate"], expand=True)
    data, window = pack_region(quantize_indices(land, meta), meta["cols"], *region)
    open(FOOTER_BUSY, "w").close()
    os.chmod(FOOTER_BUSY, 0o644)
    try:
        dev._update(list(data), window)
    finally:
        os.unlink(FOOTER_BUSY)
    open(FOOTER_SHOWN, "w").close()
    os.chmod(FOOTER_SHOWN, 0o644)
    return True


def _config(path):
    import tomllib
    cfg = {"cache": "~/.birdframe", "boot_status": False, "card_speed": "fast"}
    with open(path, "rb") as f:
        cfg.update(tomllib.load(f))
    return cfg


def main():
    config = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/.birdframe/config.toml")
    cfg = _config(config)
    if not cfg.get("boot_status"):
        return 0
    bin_path, _ = _paths(cfg["cache"])
    if not os.path.exists("/dev/spidev0.0"):           # don't wait for udev or systemd-modules-load:
        import subprocess                               # the SPI controller and spidev are both modules
        subprocess.run(["/usr/sbin/modprobe", "-a", "spi_bcm2835", "spidev"], capture_output=True)
    for _ in range(100):
        if os.path.exists("/dev/spidev0.0"):
            break
        time.sleep(0.1)
    # Share display.py's render lock if it exists, without creating it: this
    # runs as root and a root-owned lock file would lock the frame user out.
    lock_path = os.path.join(os.path.expanduser(cfg["cache"]), ".render.lock")
    lock = open(lock_path) if os.path.exists(lock_path) else None
    if lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
    pushed = time.monotonic()
    data = b""
    if os.path.exists(bin_path):
        with open(bin_path, "rb") as f:
            data = f.read()
    fast = None
    if len(data) == FRAME_BYTES:                         # a short file (power cut) takes the slow path
        fast = fast_show(data, cfg.get("card_speed", "fast"))
    else:                                               # first boot: no saved card yet, take the slow path
        sys.path.insert(0, HERE)
        import display
        full = display.load_config(config)
        display.configure_panel(full.get("panel", ""))
        display.push_panel(card_image(full), full["rotate"], full["saturation"], full.get("panel", ""),
                           speed=full.get("card_speed", "fast"))
    os.makedirs(os.path.dirname(MARKER), mode=0o755, exist_ok=True)
    with open(MARKER, "w") as f:                        # push started, then refresh finished (s since boot)
        f.write(f"{pushed:.1f} {time.monotonic():.1f}\n")
    os.chmod(MARKER, 0o644)
    if lock:
        lock.close()
    try:                                     # real-time was for the card; the footer shares the CPU fairly
        os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))
        os.setpriority(os.PRIO_PROCESS, 0, 0)
    except (AttributeError, OSError):
        pass
    if fast is not None:
        # Claim the footer now, before waiting for the network, so display.py's
        # boot run never drives the panel at the same time.
        open(FOOTER_CLAIM, "w").close()
        os.chmod(FOOTER_CLAIM, 0o644)
        try:
            connected_footer_push(config, *fast)
        except Exception as e:
            print(f"connected footer failed: {e}", file=sys.stderr)
        finally:
            os.unlink(FOOTER_CLAIM)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
