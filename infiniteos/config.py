"""Configuration constants and host environment checks for Infinite OS."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

APP_ID = "com.zerokit.infiniteos"
APP_NAME = "Infinite OS"
TAGLINE = "Goodbye dual boots."

# Keep at least 25 GiB free on the host root filesystem at all times.
MIN_HOST_FREE_GB = 25
MIN_ALLOC_GB = 8
MAX_ALLOC_GB = 250
DEFAULT_ALLOC_GB = 25

# Shared system storage (managed by root helper or Incus) and user-local config/cache.
SYSTEM_DATA_ROOT = Path("/var/lib/infinite-os")
USER_CACHE_DIR = Path.home() / ".cache" / "infinite-os"
USER_STATE_DIR = Path.home() / ".local" / "share" / "infinite-os"

# Official Linux Containers SimpleStreams image index.
LXC_STREAMS_BASE = "https://images.linuxcontainers.org"
LXC_STREAMS_INDEX = f"{LXC_STREAMS_BASE}/streams/v1/images.json"

SAFE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}$")


@dataclass(frozen=True)
class HostHealth:
    """Snapshot of host kernel, hardware, and dependency readiness."""

    os_name: str
    kernel_release: str
    session_type: str
    free_disk_gb: float
    total_ram_gb: float
    available_ram_gb: float
    swap_total_gb: float
    has_overlay_module: bool
    has_binder_module: bool
    has_render_node: bool
    has_kvm: bool
    has_cgroup_freeze: bool
    has_incus: bool
    has_nspawn: bool
    has_nested_compositor: str | None
    has_waydroid: bool
    has_qemu: bool
    missing_host_tools: tuple[str, ...]
    helper_installed: bool


def validate_safe_id(value: str) -> str:
    """Ensure an OS or instance identifier cannot traverse paths."""
    if not SAFE_ID_RE.match(value):
        raise ValueError(
            f"Invalid identifier {value!r}; expected 2-49 lowercase alphanumeric/hyphen chars"
        )
    return value


def get_user_cgroup_base(uid: int | None = None) -> Path:
    """Return the systemd cgroup v2 directory for the given UID."""
    target_uid = os.getuid() if uid is None else uid
    return Path(f"/sys/fs/cgroup/user.slice/user-{target_uid}.slice/user@{target_uid}.service")


def read_meminfo_gb() -> tuple[float, float, float]:
    """Return (total_ram_gb, available_ram_gb, swap_total_gb) from /proc/meminfo."""
    total_kb = 0
    avail_kb = 0
    swap_kb = 0
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                total_kb = int(line.split()[1])
            elif line.startswith("MemAvailable:"):
                avail_kb = int(line.split()[1])
            elif line.startswith("SwapTotal:"):
                swap_kb = int(line.split()[1])
    except OSError:
        return 0.0, 0.0, 0.0
    gib = 1024 * 1024
    return round(total_kb / gib, 1), round(avail_kb / gib, 1), round(swap_kb / gib, 1)


def detect_nested_compositor() -> str | None:
    """Return the preferred installed nested display server for multi-window desktops."""
    for candidate in ("labwc", "sway", "kwin_wayland", "Xwayland"):
        if shutil.which(candidate) is not None:
            return candidate
    return None


def probe_host_health() -> HostHealth:
    """Collect verified host capabilities without modifying system state."""
    os_name = "Linux"
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                os_name = line.split("=", 1)[1].strip().strip('"')
                break
    except OSError:
        pass

    kernel_release = os.uname().release
    session_type = os.environ.get("XDG_SESSION_TYPE", "unknown")
    usage = shutil.disk_usage("/")
    free_disk_gb = round(usage.free / (1024**3), 1)
    total_ram_gb, available_ram_gb, swap_total_gb = read_meminfo_gb()

    mod_root = Path(f"/lib/modules/{kernel_release}/kernel")
    has_overlay = (
        (mod_root / "fs" / "overlayfs" / "overlay.ko.zst").exists()
        or Path("/sys/module/overlay").exists()
    )
    has_binder = (
        (mod_root / "drivers" / "android" / "binder_linux.ko.zst").exists()
        or Path("/dev/binder").exists()
    )
    has_render_node = Path("/dev/dri/renderD128").exists()
    has_kvm = Path("/dev/kvm").exists()
    cgroup_base = get_user_cgroup_base()
    has_cgroup_freeze = (cgroup_base / "app.slice" / "cgroup.freeze").exists()

    has_incus = shutil.which("incus") is not None
    has_nspawn = shutil.which("systemd-nspawn") is not None
    nested_compositor = detect_nested_compositor()
    has_waydroid = shutil.which("waydroid") is not None
    has_qemu = shutil.which("qemu-system-x86_64") is not None

    missing: list[str] = []
    if not has_incus and not has_nspawn:
        missing.append("incus (or systemd-container)")
    if nested_compositor is None:
        missing.append("labwc (or Xwayland)")
    for tool in ("mksquashfs", "curl"):
        if shutil.which(tool) is None:
            missing.append(tool)

    helper_installed = Path("/usr/local/libexec/infiniteosd-helper").exists()

    return HostHealth(
        os_name=os_name,
        kernel_release=kernel_release,
        session_type=session_type,
        free_disk_gb=free_disk_gb,
        total_ram_gb=total_ram_gb,
        available_ram_gb=available_ram_gb,
        swap_total_gb=swap_total_gb,
        has_overlay_module=has_overlay,
        has_binder_module=has_binder,
        has_render_node=has_render_node,
        has_kvm=has_kvm,
        has_cgroup_freeze=has_cgroup_freeze,
        has_incus=has_incus,
        has_nspawn=has_nspawn,
        has_nested_compositor=nested_compositor,
        has_waydroid=has_waydroid,
        has_qemu=has_qemu,
        missing_host_tools=tuple(missing),
        helper_installed=helper_installed,
    )
