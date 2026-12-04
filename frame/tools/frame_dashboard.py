#!/usr/bin/env python3
"""Live terminal dashboard for a bird frame over SSH, with the panel image drawn
through the kitty graphics protocol (kitty, rex, WezTerm, Ghostty...).

    python3 frame_dashboard.py [bird@birdpic] [--every 10]

Left: what's on the glass now (the frame's ~/.birdframe/panel.png). Right:
uptime and boot timings, the last updates and the next check, Wi-Fi and
Tailscale, temperature, load and memory, and the frame's settings. One
multiplexed SSH connection; the image is re-sent only when it changes.
Ctrl-C to quit.
"""
import argparse
import base64
import datetime
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time

PROBE = r'''
up=$(cut -d" " -f1 /proc/uptime)
echo "uptime=$up"
echo "card=$(cat /run/birdframe/card-shown 2>/dev/null)"
echo "boot=$(systemd-analyze 2>/dev/null | head -1 | sed 's/^Startup finished in //')"
echo "load=$(cut -d" " -f1-3 /proc/loadavg)"
echo "temp=$(awk '{printf "%.1f", $1/1000}' /sys/class/thermal/thermal_zone0/temp 2>/dev/null)"
echo "mem=$(free -m | awk '/^Mem:/{print $3"/"$2" MB"}')"
echo "wifi=$(nmcli -t -f ACTIVE,SSID,SIGNAL dev wifi 2>/dev/null |
  awk -F: '$1=="yes"{print $2" ("$3"%)"; exit}')"
echo "ip=$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -v '^100\.' | grep '\.' | head -1)"
echo "ts=$(tailscale ip -4 2>/dev/null | head -1)"
echo "next=$(systemctl show birdframe.timer -p NextElapseUSecRealtime --value 2>/dev/null)"
echo "active=$(systemctl is-active birdframe.service 2>/dev/null)"
echo "state=$(cat ~/.birdframe/state.json 2>/dev/null)"
echo "panel=$(stat -c %Y ~/.birdframe/panel.png 2>/dev/null)"
echo "---config"
grep -E '^(zip|bw_days|bw_birds|opening|label_min_px|bird_outline_px|boot_status|collage_box|title_frac)\b' ~/.birdframe/config.toml 2>/dev/null
echo "---log"
journalctl -u birdframe.service -n 9 -o short --no-pager 2>/dev/null | cut -c8- | grep -vE 'Deactivated|Consumed'
'''

ESC = "\033"


def kitty_image(png, cols, rows, image_id=7):
    """Delete the previous copy and place this PNG over cols x rows cells."""
    out = [f"{ESC}_Ga=d,d=I,i={image_id},q=2{ESC}\\"]
    data = base64.standard_b64encode(png).decode()
    chunks = [data[i:i + 4096] for i in range(0, len(data), 4096)] or [""]
    for n, chunk in enumerate(chunks):
        more = 1 if n < len(chunks) - 1 else 0
        if n == 0:
            out.append(f"{ESC}_Ga=T,f=100,i={image_id},c={cols},r={rows},C=1,q=2,m={more};{chunk}{ESC}\\")
        else:
            out.append(f"{ESC}_Gm={more};{chunk}{ESC}\\")
    return "".join(out)


class Frame:
    def __init__(self, host):
        self.host = host
        self.sock = os.path.join(tempfile.gettempdir(), f"frame-dash-{os.getuid()}-{abs(hash(host))}.sock")
        self.base = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ControlMaster=auto",
                     "-o", f"ControlPath={self.sock}", "-o", "ControlPersist=120", host]

    def probe(self):
        r = subprocess.run(self.base + ["bash", "-s"], input=PROBE, capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or f"ssh exit {r.returncode}")
        info, config, log, section = {}, [], [], None
        for line in r.stdout.splitlines():
            if line == "---config":
                section = config
            elif line == "---log":
                section = log
            elif section is not None:
                section.append(line)
            elif "=" in line:
                k, v = line.split("=", 1)
                info[k] = v
        return info, config, log

    def panel(self):
        r = subprocess.run(self.base + ["cat", ".birdframe/panel.png"], capture_output=True, timeout=30)
        return r.stdout if r.returncode == 0 else b""


def _ago(seconds):
    seconds = int(seconds)
    if seconds < 90:
        return f"{seconds}s"
    if seconds < 5400:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h {seconds % 3600 // 60}m"


def text_lines(host, info, config, log, width):
    import json
    now = time.time()
    lines = [f"\033[1mbird frame\033[0m  {host}   {datetime.datetime.now():%H:%M:%S}", ""]
    up = float(info.get("uptime") or 0)
    lines.append(f"up {_ago(up)}   load {info.get('load', '?')}   {info.get('temp', '?')} °C   mem {info.get('mem', '?')}")
    card = info.get("card")
    lines.append(f"boot: {info.get('boot') or 'still starting'}")
    lines.append(f"start-up card on the glass at {float(card):.0f}s after power-on" if card else
                 "start-up card: not shown this boot")
    lines.append("")
    lines.append(f"wifi {info.get('wifi') or 'offline'}   {info.get('ip') or ''}")
    lines.append(f"tailscale {info.get('ts') or '-'}")
    lines.append("")
    try:
        st = json.loads(info.get("state") or "{}")
        last = st.get("last_refresh")
    except ValueError:
        last = None
    status = "drawing now" if info.get("active") in ("activating", "active") else "idle"
    lines.append(f"frame: {status}   last redraw {_ago(now - last) + ' ago' if last else '-'}")
    nxt = info.get("next") or ""
    lines.append(f"next check {nxt[4:-4] if len(nxt) > 8 else nxt or '-'}")
    lines.append("")
    lines.append("\033[1msettings\033[0m  " + "  ".join(c.split("#")[0].strip().replace(" = ", "=") for c in config))
    lines.append("")
    lines.append("\033[1mrecent\033[0m")
    for entry in log[-8:]:
        lines.extend(textwrap.wrap(entry, width, subsequent_indent="   ") or [""])
    return [ln if len(ln) <= width + 12 else ln[:width + 9] + "…" for ln in lines]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("host", nargs="?", default="bird@birdpic")
    ap.add_argument("--every", type=float, default=10.0)
    a = ap.parse_args()
    frame = Frame(a.host)
    shown_key = None
    sys.stdout.write(f"{ESC}[?25l{ESC}[2J")
    try:
        while True:
            cols, rows = shutil.get_terminal_size((120, 40))
            img_rows = max(10, rows - 2)
            img_cols = max(10, min(cols // 2, round(img_rows * 2 * 480 / 800)))   # cells are ~2:1
            try:
                info, config, log = frame.probe()
                error = None
            except Exception as e:
                info, config, log, error = {}, [], [], str(e)
            key = (info.get("panel"), cols, rows)
            out = [f"{ESC}[H"]
            if info.get("panel") and key != shown_key:
                png = frame.panel()
                if png:
                    out.append(f"{ESC}[2J{ESC}[1;1H" + kitty_image(png, img_cols, img_rows))
                    shown_key = key
            tx = img_cols + 3
            width = max(20, cols - tx - 1)
            body = [f"\033[31mcan't reach {a.host}: {error}\033[0m"] if error else \
                text_lines(a.host, info, config, log, width)
            for i in range(rows - 1):
                line = body[i] if i < len(body) else ""
                out.append(f"{ESC}[{i + 1};{tx}H{ESC}[K{line}")
            sys.stdout.write("".join(out))
            sys.stdout.flush()
            time.sleep(a.every)
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout.write(f"{ESC}_Ga=d,d=I,i=7,q=2{ESC}\\{ESC}[?25h{ESC}[2J{ESC}[H")
        subprocess.run(frame.base[:-1] + ["-O", "exit", a.host], capture_output=True)


if __name__ == "__main__":
    main()
