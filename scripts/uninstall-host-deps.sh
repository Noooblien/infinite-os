#!/usr/bin/env bash
set -euo pipefail

# Clean uninstaller for Infinite OS: reverts helper, polkit rules, desktop files, and data.
if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run with sudo: sudo $0"
  exit 1
fi

echo "[1/4] Stopping any running Infinite OS guests..."
if command -v machinectl >/dev/null 2>&1; then
  for m in $(machinectl list --no-legend 2>/dev/null | awk '/^ios-/{print $1}'); do
    machinectl poweroff "$m" || true
  done
fi

if command -v incus >/dev/null 2>&1; then
  for c in $(incus list --format csv -c n 2>/dev/null | grep '^ios-' || true); do
    incus delete --force "$c" || true
  done
  incus storage delete infiniteos-pool >/dev/null 2>&1 || true
fi

echo "[2/4] Unmounting any active OverlayFS or loop mounts under /var/lib/infinite-os..."
if [[ -d /var/lib/infinite-os/instances ]]; then
  while read -r mp; do
    umount -lf "$mp" || true
  done < <(mount | awk '$3 ~ /^\/var\/lib\/infinite-os\// {print $3}' | sort -r)
fi

echo "[3/4] Removing installed files, polkit rules, and storage..."
rm -f /usr/local/libexec/infiniteosd-helper
rm -f /usr/local/bin/infiniteos-app
rm -rf /usr/local/lib/infinite-os
rm -f /usr/share/polkit-1/actions/com.zerokit.infiniteos.policy
rm -f /usr/share/applications/com.zerokit.infiniteos.desktop
rm -rf /var/lib/infinite-os

echo "[4/4] Unloading binder_linux if loaded..."
if lsmod | grep -q '^binder_linux'; then
  rmmod binder_linux || true
fi

echo "Infinite OS cleanly removed. Host packages (incus, labwc, etc.) can be removed via apt if desired."
