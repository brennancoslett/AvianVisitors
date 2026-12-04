#!/usr/bin/env python3
"""Show the "Starting up" card as early in boot as possible.

birdframe-card.service runs this right after the file systems mount, before
the network or the frame's timer, so the panel says the frame is starting
within a minute of power-on. It leaves a marker in /run so display.py's
boot_status run doesn't push the same card again.

    sudo cp systemd/birdframe-card.service /etc/systemd/system/
    sudo systemctl enable birdframe-card.service
"""
import fcntl
import os
import socket
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
MARKER = "/run/birdframe/card-shown"


def main():
    config = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/.birdframe/config.toml")
    import display
    cfg = display.load_config(config)
    if not cfg.get("boot_status"):
        return 0
    display.configure_panel(cfg.get("panel", ""))
    from status_card import card
    img = card("info", "Starting up",
               "Hello! The bird frame is starting up and joining the Wi-Fi. Today's birds appear here "
               "in a few minutes.",
               (display.PANEL_W, display.PANEL_H), display.opening_size(cfg["opening"]),
               footer=[socket.gethostname()])          # no addresses or trustworthy clock yet
    for _ in range(60):                                 # the SPI node appears when udev loads the module
        if os.path.exists("/dev/spidev0.0"):
            break
        time.sleep(0.5)
    # Share display.py's render lock if it exists, without creating it: this
    # runs as root and a root-owned lock file would lock the frame user out.
    lock_path = os.path.join(os.path.expanduser(cfg["cache"]), ".render.lock")
    lock = open(lock_path) if os.path.exists(lock_path) else None
    if lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
    display.push_panel(img, cfg["rotate"], cfg["saturation"], cfg.get("panel", ""))
    os.makedirs(os.path.dirname(MARKER), mode=0o755, exist_ok=True)
    with open(MARKER, "w") as f:
        f.write(f"{time.monotonic():.1f}\n")
    os.chmod(MARKER, 0o644)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
