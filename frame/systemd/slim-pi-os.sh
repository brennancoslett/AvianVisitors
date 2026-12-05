#!/bin/bash
# Trim Raspberry Pi OS Lite down to what a headless bird frame needs, so it
# boots fast and its start-up card shows within seconds. Run once with sudo
# on the frame (safe to re-run). Keeps: systemd core, D-Bus, NetworkManager +
# wpa_supplicant, time sync, SSH, Tailscale, log rotation, swap and the
# frame's own units. Everything else here is something the frame never uses.
#
# Undo a service with `systemctl unmask NAME && systemctl enable NAME`, and
# the firmware changes by restoring /boot/firmware/{config,cmdline}.txt.bak.
#
#   sudo ./systemd/slim-pi-os.sh && sudo reboot
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
FW=/boot/firmware

# Services, sockets and timers the frame never uses.
mask=(
  cloud-init-local.service cloud-init-main.service cloud-init-network.service
  cloud-config.service cloud-final.service cloud-init-hotplugd.socket
  bluetooth.service hciuart.service
  avahi-daemon.service avahi-daemon.socket
  cron.service e2scrub_reap.service e2scrub_all.timer
  getty@tty1.service serial-getty@ttyS0.service serial-getty@ttyAMA0.service
  udisks2.service apparmor.service rpi-eeprom-update.service
  systemd-pstore.service sshswitch.service systemd-binfmt.service
  keyboard-setup.service console-setup.service
  rpi-resize-swap-file.service polkit.service modprobe@drm.service
  apt-daily.timer apt-daily-upgrade.timer man-db.timer dpkg-db-backup.timer
)
for unit in "${mask[@]}"; do
  systemctl disable --now "$unit" >/dev/null 2>&1 || true
  systemctl mask "$unit" >/dev/null 2>&1 || true
done
touch /etc/cloud/cloud-init.disabled 2>/dev/null || true

# Generators run before any unit on every boot; on a Pi Zero W these cost
# seconds (rpi-swap-generator alone ~3 s) for swap, cloud-init, netplan,
# serial gettys and the like that this frame doesn't use. Masking one is a
# /dev/null symlink of the same name; fstab is kept.
for gen in rpi-swap-generator zram-generator cloud-init-generator netplan dpkg-limit \
           systemd-getty-generator systemd-tpm2-generator systemd-hibernate-resume-generator \
           systemd-gpt-auto-generator systemd-system-update-generator systemd-ssh-generator \
           systemd-debug-generator systemd-sysv-generator systemd-rc-local-generator systemd-run-generator; do
  mkdir -p /etc/systemd/system-generators
  ln -sfn /dev/null "/etc/systemd/system-generators/$gen"
done

# NetworkManager: keyfiles only (no ifupdown plugin), no polkit (only root
# manages the network here), no connectivity probe, quieter logging. Its
# start-up was ~11 s of a Pi Zero W boot.
mkdir -p /etc/NetworkManager/conf.d
printf '%s\n' '[main]' 'plugins=keyfile' 'auth-polkit=false' '' '[connectivity]' 'enabled=false' '' \
  '[logging]' 'level=WARN' > /etc/NetworkManager/conf.d/90-birdframe.conf
# Tailscale isn't needed to show the birds: let the frame have the CPU at boot.
mkdir -p /etc/systemd/system/tailscaled.service.d
printf '%s\n' '[Service]' 'Nice=10' 'CPUWeight=20' > /etc/systemd/system/tailscaled.service.d/birdframe.conf

# The FAT boot partition only holds firmware and config: mount it on first
# use instead of making local-fs.target (and so the network) wait for it and
# its fsck (~4.5 s).
sed -i -E '/x-systemd\.automount/! s#^([^[:space:]]+[[:space:]]+/boot/firmware[[:space:]]+vfat[[:space:]]+)([^[:space:]]+)([[:space:]]+[0-9]+[[:space:]]+)[0-9]+#\1\2,noauto,x-systemd.automount\30#' /etc/fstab

# Kernel modules for the camera, video codecs and audio: no hardware for them.
cat > /etc/modprobe.d/birdframe-unused.conf <<'EOF'
# Bird frame: hardware this frame doesn't have or use.
blacklist bcm2835_codec
blacklist bcm2835_isp
blacklist bcm2835_v4l2
blacklist bcm2835_mmal_vchiq
blacklist snd_bcm2835
EOF
# Load spidev with the other early modules, so /dev/spidev0.0 exists as soon
# as the root file system is up instead of whenever udev gets to it.
printf 'spi_bcm2835\nspidev\n' > /etc/modules-load.d/birdframe-spidev.conf
# Same for the Wi-Fi driver: left to udev it loads ~30 s into a Pi Zero W
# boot, and nothing can join the network until wlan0 exists.
printf 'brcmfmac\n' > /etc/modules-load.d/birdframe-wifi.conf

# Frame units: the early card, sooner first check, priorities.
install -m 0644 "$HERE/birdframe-card.service" /etc/systemd/system/birdframe-card.service
install -m 0644 "$HERE/birdframe-boot.service" /etc/systemd/system/birdframe-boot.service
install -D -m 0644 "$HERE/birdframe-timer-boot.conf" /etc/systemd/system/birdframe.timer.d/boot.conf
install -D -m 0644 "$HERE/birdframe-service-priority.conf" /etc/systemd/system/birdframe.service.d/priority.conf
systemctl daemon-reload
systemctl enable birdframe-card.service birdframe-boot.service >/dev/null

# Firmware: no GPU desktop driver, audio, camera/display probing or Bluetooth;
# minimum GPU memory; no initramfs (this kernel has the SD card and ext4
# drivers built in, so it can mount root by itself).
[ -f "$FW/config.txt.bak" ] || cp "$FW/config.txt" "$FW/config.txt.bak"
[ -f "$FW/cmdline.txt.bak" ] || cp "$FW/cmdline.txt" "$FW/cmdline.txt.bak"
if zcat /proc/config.gz 2>/dev/null | grep -q '^CONFIG_EXT4_FS=y' \
   || grep -q '^CONFIG_EXT4_FS=y' "/boot/config-$(uname -r)" 2>/dev/null; then
  sed -i 's/^auto_initramfs=1/auto_initramfs=0/' "$FW/config.txt"
fi
sed -i -e 's/^dtparam=audio=on/dtparam=audio=off/' \
       -e 's/^camera_auto_detect=1/camera_auto_detect=0/' \
       -e 's/^display_auto_detect=1/display_auto_detect=0/' \
       -e 's/^dtoverlay=vc4-kms-v3d/#dtoverlay=vc4-kms-v3d/' \
       -e 's/^max_framebuffers=2/#max_framebuffers=2/' "$FW/config.txt"
for line in "dtoverlay=disable-bt" "gpu_mem=16" "disable_splash=1" "boot_delay=0"; do
  grep -q "^$line" "$FW/config.txt" || printf '%s\n' "$line" >> "$FW/config.txt"
done
sed -i -e 's/ modules-load=dwc2,g_ether//' -e 's/ \?console=serial0,115200//' -e 's/ \?console=tty1//' "$FW/cmdline.txt"
grep -q ' quiet' "$FW/cmdline.txt" || sed -i '1 s/$/ quiet/' "$FW/cmdline.txt"
echo "slimmed; reboot to apply"
