#!/usr/bin/env bash
set -euo pipefail

# Provision a non-root desktop user and lightweight desktop environment inside a guest container.
DISTRO_FAMILY="${1:-debian}"
GUEST_USER="${2:-infinite}"
MARKER_FILE="/etc/infiniteos-provisioned"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run inside the guest container as root."
  exit 1
fi

if [[ -f "${MARKER_FILE}" ]]; then
  echo "Guest desktop already provisioned (${MARKER_FILE} exists)."
  exit 0
fi

case "${DISTRO_FAMILY}" in
  kali)
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y --no-install-recommends kali-desktop-xfce xauth mesa-vulkan-drivers dbus-x11 sudo psmisc
    apt-mark hold linux-image-* initramfs-tools || true
    ;;
  debian|ubuntu|mint)
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y --no-install-recommends xfce4 xfce4-terminal xauth mesa-vulkan-drivers dbus-x11 sudo psmisc
    apt-mark hold linux-image-* initramfs-tools || true
    ;;
  arch|cachyos)
    pacman -Syu --noconfirm --needed xfce4 xfce4-terminal mesa vulkan-intel sudo xorg-xauth dbus psmisc
    ;;
  fedora)
    dnf install -y @xfce-desktop-environment mesa-dri-drivers mesa-vulkan-drivers xorg-x11-xauth sudo psmisc
    ;;
  opensuse)
    zypper --non-interactive install -t pattern xfce
    zypper --non-interactive install Mesa-vulkan-device-select xauth dbus-1-x11 sudo psmisc
    ;;
  alpine)
    apk add --no-cache xfce4 xfce4-terminal dbus dbus-x11 xauth mesa-dri-gallium sudo bash shadow font-dejavu adwaita-icon-theme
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

for grp in video render; do
  if getent group "${grp}" >/dev/null 2>&1; then
    usermod -aG "${grp}" "${GUEST_USER}" || true
  fi
done

cat >/usr/local/bin/back-to-ubuntu <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
if command -v xfce4-session-logout >/dev/null 2>&1; then
  exec xfce4-session-logout --logout --fast
fi
exec pkill -TERM -u "${USER}" -f "xfce4-session|startxfce4|startplasma"
EOF
chmod 0755 /usr/local/bin/back-to-ubuntu

GUEST_HOME="$(getent passwd "${GUEST_USER}" | cut -d: -f6)"
install -d -m 0755 -o "${GUEST_USER}" -g "${GUEST_USER}" "${GUEST_HOME}/Desktop"
cat >"${GUEST_HOME}/Desktop/Back-to-Ubuntu.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Back to Ubuntu
Comment=Exit this desktop and wake your Ubuntu apps
Exec=/usr/local/bin/back-to-ubuntu
Icon=system-log-out
Terminal=false
Categories=System;
EOF
chown "${GUEST_USER}:${GUEST_USER}" "${GUEST_HOME}/Desktop/Back-to-Ubuntu.desktop"
chmod 0755 "${GUEST_HOME}/Desktop/Back-to-Ubuntu.desktop"
cp "${GUEST_HOME}/Desktop/Back-to-Ubuntu.desktop" /usr/share/applications/Back-to-Ubuntu.desktop
chmod 0644 /usr/share/applications/Back-to-Ubuntu.desktop

touch "${MARKER_FILE}"
echo "Provisioned non-root desktop user '${GUEST_USER}' for '${DISTRO_FAMILY}'."
