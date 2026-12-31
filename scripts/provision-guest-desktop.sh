#!/usr/bin/env bash
set -euo pipefail

# Provision a non-root desktop user and lightweight desktop environment inside a guest container.
DISTRO_FAMILY="${1:-debian}"
GUEST_USER="${2:-infinite}"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run inside the guest container as root."
  exit 1
fi

case "${DISTRO_FAMILY}" in
  kali)
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y --no-install-recommends kali-desktop-xfce xauth mesa-vulkan-drivers dbus-x11 sudo
    apt-mark hold linux-image-* initramfs-tools || true
    ;;
  debian|ubuntu|mint)
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y --no-install-recommends xfce4 xfce4-terminal xauth mesa-vulkan-drivers dbus-x11 sudo
    apt-mark hold linux-image-* initramfs-tools || true
    ;;
  arch|cachyos)
    pacman -Syu --noconfirm --needed xfce4 xfce4-terminal mesa vulkan-intel sudo xorg-xauth dbus
    ;;
  fedora)
    dnf install -y @xfce-desktop-environment mesa-dri-drivers mesa-vulkan-drivers xorg-x11-xauth sudo
    ;;
  *)
    echo "Unsupported distro family: ${DISTRO_FAMILY}" >&2
    exit 1
    ;;
esac

if ! id "${GUEST_USER}" >/dev/null 2>&1; then
  useradd -m -s /bin/bash "${GUEST_USER}"
  echo "${GUEST_USER} ALL=(ALL) NOPASSWD:ALL" > "/etc/sudoers.d/90-${GUEST_USER}"
  chmod 0440 "/etc/sudoers.d/90-${GUEST_USER}"
fi

echo "Provisioned non-root desktop user '${GUEST_USER}' for '${DISTRO_FAMILY}'."
