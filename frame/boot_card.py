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
CARD_VERSION = 1           # bump when the card's text or layout changes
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
        json.dump({"key": key, "bytes": len(packed)}, f)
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
    if len(data) == FRAME_BYTES:                         # a short file (power cut) takes the slow path
        fast_show(data, cfg.get("card_speed", "fast"))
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
