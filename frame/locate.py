"""Work out the frame's ZIP from the network it is on (auto_zip = true).

A frame given as a gift gets carried from the house it was set up in to the
one it hangs in. With auto_zip it looks up its public IP's location the first
time it meets a router, so on its new Wi-Fi it starts showing that town's
birds without anyone editing config.toml.

Each router (its MAC address, read from the kernel's ARP table, so nothing
is spawned) gets one lookup, cached for 30 days in ~/.birdframe/location.json.
A phone hotspot is never looked up, since a cellular IP can place a phone
hundreds of miles away: the frame keeps the last town it found instead (or
the configured zip). Any failure falls back the same way.
"""
import json
import os
import re
import socket
import struct
import time
import urllib.request

import fsutil

SERVICES = (
    ("https://ipinfo.io/json", "postal", "country"),
    ("https://ipapi.co/json/", "postal", "country_code"),
)
MAX_AGE = 30 * 86400
IPHONE_HOTSPOT = "172.20.10."        # iOS Personal Hotspot always hands out 172.20.10.x
ZIP_SHAPES = {"us": r"\d{5}"}


def gateway(route_path="/proc/net/route"):
    """The default route's gateway IPv4 address, or ""."""
    try:
        with open(route_path) as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if len(parts) > 2 and parts[1] == "00000000":
                    return socket.inet_ntoa(struct.pack("<L", int(parts[2], 16)))
    except (OSError, ValueError, struct.error):
        pass
    return ""


def gateway_mac(ip, arp_path="/proc/net/arp"):
    """The router's MAC address from the ARP table, or ""."""
    try:
        with open(arp_path) as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if len(parts) > 3 and parts[0] == ip and parts[3] != "00:00:00:00:00:00":
                    return parts[3].lower()
    except OSError:
        pass
    return ""


def network():
    """(key, is_hotspot) for the network the frame is on; key is "" if offline."""
    gw = gateway()
    if not gw:
        return "", False
    return gateway_mac(gw) or f"gw:{gw}", gw.startswith(IPHONE_HOTSPOT)


def lookup(timeout=8, services=SERVICES, opener=urllib.request.urlopen):
    """Ask keyless IP-geolocation services where this connection is:
    {"zip", "country", "place"}, or None."""
    for url, zip_field, country_field in services:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "AvianVisitors-frame/1.0",
                                                       "Accept": "application/json"})
            with opener(req, timeout=timeout) as r:
                data = json.loads(r.read(100_000))
            postal = str(data.get(zip_field) or "").strip()
            country = str(data.get(country_field) or "").strip().lower()
            if not postal or not country:
                continue
            if country in ZIP_SHAPES and not re.fullmatch(ZIP_SHAPES[country], postal):
                continue
            place = ", ".join(str(data[k]) for k in ("city", "region") if data.get(k))
            return {"zip": postal, "country": country, "place": place}
        except Exception:
            continue
    return None


def _load(path):
    try:
        with open(path) as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("networks"), dict):
            return data
    except Exception:
        pass
    return {"networks": {}, "last": ""}


def _save(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1)
        fsutil.commit(tmp, path)
    except OSError:
        pass


def _usable(entry):
    return isinstance(entry, dict) and entry.get("zip") and entry.get("country")


def resolve(path, fallback, *, net=network, find=lookup, now=time.time):
    """The {"zip", "country", "place", "how"} to use on this network.
    `fallback` is the configured (zip, country), used until something is found."""
    data = _load(path)
    nets = data["networks"]
    key, hotspot = net()
    entry = nets.get(key) if key else None
    if _usable(entry) and not hotspot and now() - entry.get("when", 0) < MAX_AGE:
        return {**entry, "how": "cached"}
    if key and not hotspot:
        found = find()
        if found:
            nets[key] = {**found, "when": now()}
            data["last"] = key
            _save(path, data)
            return {**found, "how": "looked up"}
        if _usable(entry):
            return {**entry, "how": "cached (stale)"}
    last = nets.get(data.get("last"))
    if _usable(last):
        return {**last, "how": "hotspot: last network" if hotspot else "last network"}
    zip_code, country = fallback
    return {"zip": zip_code, "country": country, "place": "", "how": "configured"}
