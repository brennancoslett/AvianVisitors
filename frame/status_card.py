"""Plain status cards for the frame's panel ("Starting up", "No internet yet").

display.py shows these on the first run after a boot when boot_status is on,
so a frame that was unplugged or moved says what it is doing instead of
quietly showing old birds. Everything is drawn inside the mat window that
`opening` describes, in the panel's solid inks.
"""
import datetime
import os
import socket
import subprocess

from PIL import Image, ImageDraw, ImageFont

INK = {"info": (49, 71, 130), "error": (165, 60, 56), "ok": (58, 110, 72)}   # Spectra 6 blue / red / green
BLACK, PAPER = (26, 26, 28), (252, 252, 251)
SANS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/TTF/DejaVuSans.ttf"]
SANS_BOLD = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"]


def _font(paths, px):
    for path in paths:
        if os.path.isfile(path):
            return ImageFont.truetype(path, px)
    return ImageFont.load_default(px)


def _wrap(draw, text, font, width):
    lines = []
    for para in text.split("\n"):
        line = ""
        for word in para.split():
            trial = f"{line} {word}".strip()
            if draw.textlength(trial, font=font) <= width or not line:
                line = trial
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines


TAILSCALE_SOCKET = "/run/tailscale/tailscaled.sock"


def addresses(ts_timeout=5):
    """The frame's Wi-Fi and Tailscale IPv4 addresses, for reaching it remotely.
    Tailscale is skipped while its daemon isn't running: the CLI would block."""
    out = []
    try:
        ips = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=5).stdout.split()
        lan = [ip for ip in ips if "." in ip and not ip.startswith("100.")]
        if lan:
            out.append(f"Wi-Fi {lan[0]}")
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        if not os.path.exists(TAILSCALE_SOCKET):
            return out
        ts = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=ts_timeout)
        if ts.returncode == 0 and ts.stdout.strip():
            out.append(f"Tailscale {ts.stdout.split()[0]}")
    except (OSError, subprocess.SubprocessError):
        pass
    return out


def wifi_name():
    """The connected network's name, from NetworkManager or (systemd-networkd
    frames) wpa_supplicant."""
    try:
        out = subprocess.run(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"],
                             capture_output=True, text=True, timeout=10).stdout
        for line in out.splitlines():
            active, _, ssid = line.partition(":")
            if active == "yes":
                return ssid.replace("\\:", ":")
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        out = subprocess.run(["wpa_cli", "-i", "wlan0", "status"], capture_output=True, text=True, timeout=10).stdout
        for line in out.splitlines():
            if line.startswith("ssid="):
                return line[5:]
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def connected_footer(ts_timeout=5):
    """The start-up card's footer once the frame is online."""
    lines = [socket.gethostname()]
    ssid, addrs = wifi_name(), addresses(ts_timeout)
    wifi = next((a for a in addrs if a.startswith("Wi-Fi")), "")
    if ssid or wifi:
        lines.append(f"Wi-Fi {ssid} · {wifi[6:]}" if wifi else f"Wi-Fi {ssid}")
    lines += [a for a in addrs if a.startswith("Tailscale")]
    lines.append("Online. Drawing today's birds…")
    return lines


def card(kind, title, body, size, window, footer=None):
    """A portrait card `size` (w, h) with its text inside `window` (w, h), centred."""
    w, h = size
    ww, wh = window
    img = Image.new("RGB", size, PAPER)
    d = ImageDraw.Draw(img)
    pad = max(16, round(ww * 0.06))
    left, top = (w - ww) / 2 + pad, (h - wh) / 2 + pad
    text_w = ww - 2 * pad
    unit = wh / 600                                  # scale type with the window
    y = top
    d.text((left, y), "AVIAN VISITORS", font=_font(SANS_BOLD, round(16 * unit)), fill=BLACK)
    y += round(34 * unit)
    d.rectangle((left, y, left + round(60 * unit), y + max(3, round(5 * unit))), fill=INK.get(kind, BLACK))
    y += round(26 * unit)
    tf = _font(SANS_BOLD, round(34 * unit))
    for line in _wrap(d, title, tf, text_w):
        d.text((left, y), line, font=tf, fill=BLACK)
        y += round(44 * unit)
    y += round(12 * unit)
    bf = _font(SANS, round(21 * unit))
    for line in _wrap(d, body, bf, text_w):
        d.text((left, y), line, font=bf, fill=BLACK)
        y += round(30 * unit)
    if footer is None:
        footer = [socket.gethostname(), *addresses(), datetime.datetime.now().strftime("%b %-d, %-I:%M %p")]
    sf = _font(SANS, round(16 * unit))
    step = round(23 * unit)
    fy = (h + wh) / 2 - pad - step * len(footer)
    for line in footer:
        d.text((left, fy), line, font=sf, fill=BLACK)
        fy += step
    return img
