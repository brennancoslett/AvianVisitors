#!/usr/bin/env python3
"""Live dashboard for a bird frame over SSH, drawn as one image with the kitty
graphics protocol (kitty, rex, WezTerm, Ghostty...).

    python3 frame_dashboard.py [bird@birdpic] [--every 10]

The whole screen is a single picture laid out at the window's pixel size and
redrawn each refresh: what's on the glass now (the frame's
~/.birdframe/panel.png), a status line, tiles for uptime, temperature, load,
memory, Wi-Fi, Tailscale, the next check and boot timing, the settings, and
the recent updates in plain words. One multiplexed SSH connection. Ctrl-C to
quit. Needs Pillow on the machine running it.
"""
import argparse
import base64
import datetime
import fcntl
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import time

from PIL import Image, ImageDraw, ImageFont

PROBE = r'''
echo "uptime=$(cut -d" " -f1 /proc/uptime)"
echo "card=$(cat /run/birdframe/card-shown 2>/dev/null)"
echo "boot=$(systemd-analyze 2>/dev/null | head -1 | sed -n 's/.*= //p')"
echo "load=$(cut -d" " -f1 /proc/loadavg)"
echo "temp=$(awk '{printf "%.0f", $1/1000}' /sys/class/thermal/thermal_zone0/temp 2>/dev/null)"
echo "mem=$(free -m | awk '/^Mem:/{print $3"/"$2}')"
echo "wifi=$(nmcli -t -f ACTIVE,SSID,SIGNAL dev wifi 2>/dev/null | awk -F: '$1=="yes"{print $2":"$3; exit}')"
echo "ip=$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -v '^100\.' | grep '\.' | head -1)"
echo "ts=$(tailscale ip -4 2>/dev/null | head -1)"
echo "timer=$(systemctl list-timers birdframe.timer --no-legend 2>/dev/null | head -1)"
echo "active=$(systemctl is-active birdframe.service 2>/dev/null)"
echo "state=$(cat ~/.birdframe/state.json 2>/dev/null)"
echo "panel=$(stat -c %Y ~/.birdframe/panel.png 2>/dev/null)"
echo "---config"
grep -E '^(zip|bw_days|bw_birds|opening|label_min_px|bird_outline_px|boot_status)\b' ~/.birdframe/config.toml
echo "---log"
journalctl -u birdframe.service -n 40 -o short-unix --no-pager 2>/dev/null
'''

ESC = "\033"
BG, CARD, INK, MUTED, LINE = (246, 244, 239), (255, 255, 255), (29, 29, 31), (110, 108, 102), (226, 222, 212)
GOOD, WARN, BAD = (47, 125, 70), (176, 118, 20), (178, 58, 52)
FONT_DIRS = ["/usr/share/fonts/TTF", "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu"]


def font(px, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for d in FONT_DIRS:
        if os.path.isfile(os.path.join(d, name)):
            return ImageFont.truetype(os.path.join(d, name), px)
    return ImageFont.load_default(px)


def window_pixels():
    """(cols, rows, width_px, height_px) of the terminal, guessing 10x20 px cells if unknown."""
    cols, rows = shutil.get_terminal_size((120, 40))
    try:
        r, c, w, h = struct.unpack("HHHH", fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b"\0" * 8))
        if w and h:
            return c, r, w, h
    except OSError:
        pass
    return cols, rows, cols * 10, rows * 20


class Frame:
    def __init__(self, host):
        self.host = host
        self.sock = os.path.join(tempfile.gettempdir(), f"frame-dash-{os.getuid()}-{abs(hash(host))}.sock")
        self.base = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ControlMaster=auto",
                     "-o", f"ControlPath={self.sock}", "-o", "ControlPersist=120", host]
        self.panel_mtime, self.panel_img = None, None

    def probe(self):
        r = subprocess.run(self.base + ["bash", "-s"], input=PROBE, capture_output=True, text=True, timeout=40)
        if r.returncode != 0:
            raise RuntimeError((r.stderr.strip().splitlines() or [f"ssh exited {r.returncode}"])[-1])
        info, config, log, section = {}, [], [], None
        for line in r.stdout.splitlines():
            if line in ("---config", "---log"):
                section = config if line == "---config" else log
            elif section is not None:
                section.append(line)
            elif "=" in line:
                k, v = line.split("=", 1)
                info[k] = v.strip()
        if info.get("panel") and info["panel"] != self.panel_mtime:
            p = subprocess.run(self.base + ["cat", ".birdframe/panel.png"], capture_output=True, timeout=40)
            if p.returncode == 0 and p.stdout:
                self.panel_img = Image.open(io.BytesIO(p.stdout)).convert("RGB")
                self.panel_mtime = info["panel"]
        return info, config, log


def ago(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    if seconds < 86400:
        return f"{seconds // 3600} h {seconds % 3600 // 60} min"
    return f"{seconds // 86400} d {seconds % 86400 // 3600} h"


def next_check(line):
    """The LEFT column of `systemctl list-timers` ("11min", "1min 3s", "45s")."""
    m = re.search(r"\b[A-Z]{2,5} (\d[\w.]*(?: \d[\w.]*)?) ", line)
    return f"in {m.group(1)}" if m else "–"


def events(log):
    """The service journal as (time, sentence, colour), newest last."""
    out = []
    for line in log:
        m = re.match(r"(\d+)\.\d+ \S+ (\S+?)(?:\[\d+\])?: (.*)", line)
        if not m:
            continue
        t, who, msg = datetime.datetime.fromtimestamp(int(m.group(1))), m.group(2), m.group(3)
        if who == "systemd":
            if msg.startswith("Starting"):
                out.append((t, "Checking BirdWeather", MUTED))
            elif msg.startswith("Failed") or "failed" in msg:
                out.append((t, "Update failed", BAD))
            continue
        r = re.match(r"local render: (\d+) birds.* total ([\d.]+)s", msg)
        if r:
            out.append((t, f"Drew {r.group(1)} birds in {float(r.group(2)):.0f} s", INK))
        elif msg == "panel updated":
            out.append((t, "Panel updated", GOOD))
        elif msg.startswith("no change"):
            out.append((t, "Same birds, nothing to redraw", MUTED))
        elif msg.startswith("refresh: changed"):
            out.append((t, "New birds heard", INK))
        elif msg.startswith("refresh: heal"):
            out.append((t, "Daily refresh", INK))
        elif msg.startswith("first run since boot"):
            out.append((t, "Booted: start-up card", INK))
        elif msg.startswith("offline"):
            out.append((t, "No internet at boot", BAD))
        elif "failed" in msg or "could not" in msg:
            out.append((t, msg[:60], BAD))
        elif msg.startswith("saved the start-up card"):
            out.append((t, "Saved start-up card", MUTED))
    return out


def render(size, host, info, config, log, panel, error):
    W, H = size
    img = Image.new("RGB", size, BG)
    d = ImageDraw.Draw(img)
    s = max(0.6, min(W / 1400, H / 820))                  # type scale with the window
    pad = round(24 * s)

    # Left: the panel as it looks on the glass.
    ph = H - 2 * pad
    pw = round(ph * 480 / 800)
    if pw > W * 0.42:
        pw = round(W * 0.42)
        ph = round(pw * 800 / 480)
    d.rounded_rectangle((pad - 6, pad - 6, pad + pw + 6, pad + ph + 6), radius=10, fill=(92, 68, 48))
    if panel is not None:
        img.paste(panel.resize((pw, ph), Image.LANCZOS), (pad, pad))
    else:
        d.rectangle((pad, pad, pad + pw, pad + ph), fill=(236, 234, 223))
        d.text((pad + pw / 2, pad + ph / 2), "no picture yet", font=font(round(18 * s)), fill=MUTED, anchor="mm")

    x0 = pad + pw + 2 * pad
    cw = W - x0 - pad
    y = pad
    now = time.time()
    try:
        last = json.loads(info.get("state") or "{}").get("last_refresh")
    except ValueError:
        last = None
    if error:
        status, colour = "Can't reach the frame", BAD
        detail = error[:90]
    elif info.get("active") in ("activating", "active"):
        status, colour, detail = "Drawing now…", WARN, "rendering today's birds"
    else:
        status, colour = "Showing birds", GOOD
        detail = f"updated {ago(now - last)} ago" if last else "not updated yet"
    d.ellipse((x0, y + round(10 * s), x0 + round(18 * s), y + round(28 * s)), fill=colour)
    d.text((x0 + round(30 * s), y), status, font=font(round(32 * s), True), fill=INK)
    y += round(44 * s)
    d.text((x0 + round(30 * s), y), f"{detail}   ·   {host}   ·   {datetime.datetime.now():%-I:%M:%S %p}",
           font=font(round(17 * s)), fill=MUTED)
    y += round(42 * s)

    # Tiles.
    wifi = info.get("wifi", "")
    ssid, _, signal = wifi.rpartition(":")
    temp = info.get("temp") or "?"
    card = info.get("card")
    tiles = [
        ("Uptime", ago(float(info.get("uptime") or 0)) if not error else "–", None),
        ("CPU temperature", f"{temp} °C", BAD if temp.isdigit() and int(temp) >= 70 else None),
        ("Load", info.get("load") or "–", None),
        ("Memory", f"{info.get('mem', '–')} MB", None),
        ("Wi-Fi", ssid or "offline", BAD if not ssid and not error else None),
        ("Signal", f"{signal}%" if signal else "–", WARN if signal.isdigit() and int(signal) < 40 else None),
        ("Tailscale", info.get("ts") or "–", None),
        ("Next check", next_check(info.get("timer", "")), None),
        ("Start-up card", (f"{float(card.split()[0]):.0f} s after boot" if card else "–"), None),
        ("Boot finished", info.get("boot") or "still starting", None),
    ]
    per_row = 2 if cw < 760 * s else 3
    gap = round(12 * s)
    tw = (cw - gap * (per_row - 1)) / per_row
    th = round(74 * s)
    for i, (label, value, tint) in enumerate(tiles):
        tx = x0 + (i % per_row) * (tw + gap)
        ty = y + (i // per_row) * (th + gap)
        d.rounded_rectangle((tx, ty, tx + tw, ty + th), radius=round(10 * s), fill=CARD, outline=LINE)
        d.text((tx + round(14 * s), ty + round(12 * s)), label.upper(), font=font(round(12 * s), True), fill=MUTED)
        vf = font(round(22 * s), True)
        while d.textlength(value, font=vf) > tw - round(28 * s) and len(value) > 4:
            value = value[:-2] + "…" if not value.endswith("…") else value[:-2] + "…"
        d.text((tx + round(14 * s), ty + round(34 * s)), value, font=vf, fill=tint or INK)
    y += ((len(tiles) + per_row - 1) // per_row) * (th + gap) + round(14 * s)

    # Settings chips.
    cf = font(round(14 * s))
    cx = x0
    for c in config:
        text = c.split("#")[0].strip().replace(" = ", " ").replace('"', "")
        w = d.textlength(text, font=cf) + round(20 * s)
        if cx + w > x0 + cw:
            cx = x0
            y += round(34 * s)
        d.rounded_rectangle((cx, y, cx + w, y + round(26 * s)), radius=round(13 * s), fill=(233, 230, 222))
        d.text((cx + round(10 * s), y + round(13 * s)), text, font=cf, fill=INK, anchor="lm")
        cx += w + round(8 * s)
    y += round(46 * s)

    # Recent events.
    d.text((x0, y), "RECENT", font=font(round(13 * s), True), fill=MUTED)
    y += round(26 * s)
    ef, tf = font(round(18 * s)), font(round(16 * s))
    row = round(30 * s)
    room = max(0, (H - pad - y) // row)
    for t, text, tint in list(reversed(events(log)))[:room]:
        d.text((x0, y), f"{t:%-I:%M %p}", font=tf, fill=MUTED)
        d.text((x0 + round(96 * s), y), text, font=ef, fill=tint)
        y += row
    return img


def kitty_place(png, cols, rows, image_id=7):
    out = [f"{ESC}[H{ESC}_Ga=d,d=I,i={image_id},q=2{ESC}\\"]
    data = base64.standard_b64encode(png).decode()
    chunks = [data[i:i + 4096] for i in range(0, len(data), 4096)]
    for n, chunk in enumerate(chunks):
        more = int(n < len(chunks) - 1)
        head = f"a=T,f=100,i={image_id},c={cols},r={rows},C=1,q=2," if n == 0 else ""
        out.append(f"{ESC}_G{head}m={more};{chunk}{ESC}\\")
    return "".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("host", nargs="?", default="bird@birdpic")
    ap.add_argument("--every", type=float, default=10.0)
    ap.add_argument("--png", help="write one frame of the dashboard to this file and exit")
    a = ap.parse_args()
    frame = Frame(a.host)
    if not a.png:
        sys.stdout.write(f"{ESC}[?25l{ESC}[2J")
    try:
        while True:
            cols, rows, wpx, hpx = window_pixels()
            try:
                info, config, log = frame.probe()
                error = None
            except Exception as e:
                info, config, log, error = {}, [], [], str(e)
            img = render((wpx, hpx), a.host, info, config, log, frame.panel_img, error)
            if a.png:
                img.save(a.png)
                return
            buf = io.BytesIO()
            img.save(buf, "PNG", compress_level=1)
            sys.stdout.write(f"{ESC}[2J" + kitty_place(buf.getvalue(), cols, rows - 1))
            sys.stdout.flush()
            time.sleep(a.every)
    except KeyboardInterrupt:
        pass
    finally:
        if not a.png:
            sys.stdout.write(f"{ESC}_Ga=d,d=I,i=7,q=2{ESC}\\{ESC}[?25h{ESC}[2J{ESC}[H")
        subprocess.run(frame.base[:-1] + ["-O", "exit", a.host], capture_output=True)


if __name__ == "__main__":
    main()
