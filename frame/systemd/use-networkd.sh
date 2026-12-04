#!/bin/bash
# Switch a frame from NetworkManager to systemd-networkd + wpa_supplicant +
# systemd-resolved. NetworkManager alone took 11-20 s of a Pi Zero W boot to
# start; networkd starts in about a second.
#
# The Wi-Fi networks (name, password, priority) are read from NetworkManager's
# saved profiles, so run this while those are current. A guard service then
# restores NetworkManager and reboots 8 minutes after each boot unless the
# switch is confirmed, so a mistake can't strand a headless frame:
#
#   sudo ./systemd/use-networkd.sh && sudo reboot
#   # once it's back online:
#   sudo touch /var/lib/birdframe/net-ok && sudo systemctl disable birdframe-net-guard
#
# To go back by hand: sudo /usr/local/sbin/birdframe-net-revert
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }
COUNTRY=${COUNTRY:-US}

if ! dpkg -s systemd-resolved >/dev/null 2>&1; then
  apt-get install -y --no-install-recommends systemd-resolved
fi

# wpa_supplicant networks from the NetworkManager keyfiles.
install -d -m 0755 /etc/wpa_supplicant
python3 - "$COUNTRY" > /etc/wpa_supplicant/wpa_supplicant-wlan0.conf.new <<'PY'
import configparser, glob, sys
nets = []
for path in sorted(glob.glob("/etc/NetworkManager/system-connections/*.nmconnection")):
    c = configparser.ConfigParser(interpolation=None)
    c.read(path, encoding="utf-8")
    if c.get("connection", "type", fallback="") not in ("wifi", "802-11-wireless"):
        continue
    ssid = c.get("wifi", "ssid", fallback="")
    if ssid and all(part.isdigit() for part in ssid.rstrip(";").split(";")) and ";" in ssid:
        ssid = bytes(int(b) for b in ssid.rstrip(";").split(";")).decode("utf-8", "replace")   # NM's byte-list form
    psk = c.get("wifi-security", "psk", fallback="")
    prio = c.getint("connection", "autoconnect-priority", fallback=0)
    if not ssid or not (8 <= len(psk) <= 63) or '"' in psk:
        print(f"# skipped {path}: unsupported ssid or password", file=sys.stderr)
        continue
    nets.append((prio, ssid, psk))
if not nets:
    sys.exit("no usable Wi-Fi profiles found")
print("ctrl_interface=DIR=/run/wpa_supplicant GROUP=netdev")
print("update_config=0")
print(f"country={sys.argv[1]}")
print("p2p_disabled=1")
for prio, ssid, psk in sorted(nets, reverse=True):
    print("\nnetwork={")
    print(f"    # {ssid}")
    print(f"    ssid={ssid.encode('utf-8').hex()}")      # hex: safe for any name, e.g. a curly apostrophe
    print(f'    psk="{psk}"')
    print("    key_mgmt=WPA-PSK")
    print("    ieee80211w=1")                              # PMF optional: WPA2/WPA3 transition networks
    print(f"    priority={prio}")
    print("}")
PY
chmod 0600 /etc/wpa_supplicant/wpa_supplicant-wlan0.conf.new
mv /etc/wpa_supplicant/wpa_supplicant-wlan0.conf.new /etc/wpa_supplicant/wpa_supplicant-wlan0.conf

# DHCP on wlan0. ClientIdentifier=mac keeps the lease (and IP) NetworkManager had.
install -d /etc/systemd/network
printf '%s\n' '[Match]' 'Name=wlan0' '' '[Network]' 'DHCP=ipv4' '' '[DHCPv4]' 'ClientIdentifier=mac' \
  'UseDomains=yes' > /etc/systemd/network/25-wlan0.network
# DNS: resolved uses the router's servers from DHCP, and these if none arrive.
install -d /etc/systemd/resolved.conf.d
printf '%s\n' '[Resolve]' 'FallbackDNS=1.1.1.1 8.8.8.8 9.9.9.9' > /etc/systemd/resolved.conf.d/birdframe.conf
# network-online.target = wlan0 has IPv4, not "every link fully configured"
# (waiting for IPv6 too added ~10 s).
install -d /etc/systemd/system/systemd-networkd-wait-online.service.d
printf '%s\n' '[Service]' 'ExecStart=' \
  'ExecStart=/usr/lib/systemd/systemd-networkd-wait-online --any --ipv4 --timeout=90' \
  > /etc/systemd/system/systemd-networkd-wait-online.service.d/birdframe.conf
# Unblock the radio before wpa_supplicant brings wlan0 up.
install -d /etc/systemd/system/rfkill-unblock-wifi.service.d
printf '%s\n' '[Unit]' 'Before=wpa_supplicant@wlan0.service' \
  > /etc/systemd/system/rfkill-unblock-wifi.service.d/networkd.conf

# The way back, and the guard that takes it unless the switch is confirmed.
cat > /usr/local/sbin/birdframe-net-revert <<'SH'
#!/bin/sh
# Restore NetworkManager (undo use-networkd.sh) and reboot.
systemctl disable systemd-networkd.service systemd-networkd.socket systemd-networkd-wait-online.service \
  wpa_supplicant@wlan0.service
systemctl unmask NetworkManager.service systemd-network-generator.service
systemctl enable NetworkManager.service NetworkManager-wait-online.service wpa_supplicant.service
systemctl disable birdframe-net-guard.service
sync
systemctl reboot
SH
chmod 0755 /usr/local/sbin/birdframe-net-revert
install -d /var/lib/birdframe
rm -f /var/lib/birdframe/net-ok
printf '%s\n' '[Unit]' 'Description=Restore NetworkManager unless the networkd switch is confirmed' \
  'ConditionPathExists=!/var/lib/birdframe/net-ok' '' '[Service]' 'Type=simple' \
  "ExecStart=/bin/sh -c 'sleep 480; test -e /var/lib/birdframe/net-ok || exec /usr/local/sbin/birdframe-net-revert'" \
  '' '[Install]' 'WantedBy=multi-user.target' > /etc/systemd/system/birdframe-net-guard.service

systemctl daemon-reload
systemctl reload dbus.service 2>/dev/null || true     # pick up resolved's D-Bus policy if just installed
systemctl restart systemd-resolved.service
systemctl enable birdframe-net-guard.service
systemctl disable NetworkManager.service NetworkManager-wait-online.service NetworkManager-dispatcher.service \
  wpa_supplicant.service
systemctl mask NetworkManager.service
# networkd's helper for network settings on the kernel command line (unused, ~4 s at boot)
systemctl mask systemd-network-generator.service
systemctl enable systemd-networkd.service systemd-networkd-wait-online.service systemd-resolved.service \
  wpa_supplicant@wlan0.service
echo "switched to systemd-networkd; reboot to apply, then confirm within 8 minutes (see the top of this script)"
