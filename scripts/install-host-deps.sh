#!/usr/bin/env bash
set -euo pipefail

# One-time host setup for Infinite OS on Ubuntu 24.04+.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run with sudo: sudo $0"
  exit 1
fi

if [[ -n "${SUDO_USER:-}" ]]; then
  TARGET_USER="${SUDO_USER}"
elif [[ -n "${PKEXEC_UID:-}" ]]; then
  TARGET_USER="$(id -un "${PKEXEC_UID}")"
else
  TARGET_USER="${USER}"
fi

echo "[1/5] Installing host container, filesystem, and nested display packages..."
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y \
  incus \
  btrfs-progs \
  systemd-container \
  labwc \
  xwayland \
  squashfs-tools \
  debootstrap \
  curl \
  python3-gi \
  gir1.2-gtk-4.0 \
  gir1.2-adw-1

echo "[2/5] Installing Infinite OS binaries and polkit rule..."
install -d -m 0755 /var/lib/infinite-os/{cache,images,instances} /usr/local/libexec /usr/local/lib/infinite-os/scripts
install -m 0755 "${REPO_ROOT}/bin/infiniteosd-helper" /usr/local/libexec/infiniteosd-helper
install -m 0755 "${REPO_ROOT}/bin/infiniteos-app" /usr/local/bin/infiniteos-app
install -m 0755 "${REPO_ROOT}/scripts/provision-guest-desktop.sh" /usr/local/lib/infinite-os/scripts/provision-guest-desktop.sh
install -m 0644 "${REPO_ROOT}/data/com.zerokit.infiniteos.policy" /usr/share/polkit-1/actions/com.zerokit.infiniteos.policy
install -m 0644 "${REPO_ROOT}/data/com.zerokit.infiniteos.desktop" /usr/share/applications/com.zerokit.infiniteos.desktop

echo "[3/5] Installing Python package..."
install -d -m 0755 /usr/local/lib/infinite-os
rm -rf /usr/local/lib/infinite-os/infiniteos
cp -r "${REPO_ROOT}/infiniteos" /usr/local/lib/infinite-os/infiniteos
if python3 -m pip --version >/dev/null 2>&1; then
  python3 -m pip install --break-system-packages --no-deps --no-build-isolation "${REPO_ROOT}" >/dev/null 2>&1 || true
fi

echo "[4/5] Initializing Incus storage pool if not already configured..."
if command -v incus >/dev/null 2>&1; then
  usermod -aG incus-admin "${TARGET_USER}" || true
  if ! incus storage show infiniteos-pool >/dev/null 2>&1; then
    incus admin init --minimal || true
    incus storage create infiniteos-pool btrfs size=100GiB || true
  fi
fi

echo "[5/5] Done. Log out and back in once (for incus-admin group), then launch 'Infinite OS' or run: infiniteos-app"
