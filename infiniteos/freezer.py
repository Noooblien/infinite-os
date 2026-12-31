"""Systemd cgroups v2 freeze/thaw and optional memory reclaim for host app sleep."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import get_user_cgroup_base

# Freeze only app.slice by default; freezing background.slice can hang GNOME portals.
DEFAULT_SLEEP_SLICES = ("app.slice",)


@dataclass(frozen=True)
class SleepResult:
    """Outcome of freezing or thawing host application slices."""

    action: str
    slices: tuple[str, ...]
    reclaimed_bytes: int
    skipped_reason: str | None = None


def current_process_in_slice(slice_name: str) -> bool:
    """Return True if the current process belongs to the given systemd slice."""
    try:
        cgroup_text = Path("/proc/self/cgroup").read_text(encoding="utf-8")
    except OSError:
        return False
    return f"/{slice_name}/" in cgroup_text or cgroup_text.strip().endswith(f"/{slice_name}")


def read_slice_memory_bytes(slice_name: str, cgroup_base: Path | None = None) -> int:
    """Return current RAM bytes used by a user systemd slice."""
    base = get_user_cgroup_base() if cgroup_base is None else cgroup_base
    mem_file = base / slice_name / "memory.current"
    try:
        return int(mem_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def set_host_apps_sleep(
    freeze: bool,
    *,
    reclaim_ram: bool = False,
    reclaim_target_mb: int = 4096,
    slices: tuple[str, ...] = DEFAULT_SLEEP_SLICES,
    cgroup_base: Path | None = None,
    dry_run: bool = False,
) -> SleepResult:
    """Freeze or thaw host user application slices cleanly via cgroups v2.

    Refuses to freeze a slice that contains the current process unless dry_run=True,
    preventing the switcher from freezing itself.
    """
    base = get_user_cgroup_base() if cgroup_base is None else cgroup_base
    action = "freeze" if freeze else "thaw"

    if freeze and not dry_run:
        for slice_name in slices:
            if current_process_in_slice(slice_name):
                return SleepResult(
                    action=action,
                    slices=slices,
                    reclaimed_bytes=0,
                    skipped_reason=(
                        f"Switcher is running inside {slice_name}; launch via "
                        "infiniteos.slice to enable auto-sleep safely."
                    ),
                )

    before_bytes = sum(read_slice_memory_bytes(s, base) for s in slices)

    if dry_run:
        return SleepResult(action=action, slices=slices, reclaimed_bytes=0)

    state_value = "1\n" if freeze else "0\n"
    for slice_name in slices:
        freeze_file = base / slice_name / "cgroup.freeze"
        if freeze_file.exists():
            freeze_file.write_text(state_value, encoding="utf-8")

    reclaimed = 0
    if freeze and reclaim_ram:
        reclaim_bytes = f"{max(128, reclaim_target_mb) * 1024 * 1024}\n"
        for slice_name in slices:
            reclaim_file = base / slice_name / "memory.reclaim"
            if reclaim_file.exists():
                try:
                    reclaim_file.write_text(reclaim_bytes, encoding="utf-8")
                except OSError:
                    pass
        after_bytes = sum(read_slice_memory_bytes(s, base) for s in slices)
        reclaimed = max(0, before_bytes - after_bytes)

    return SleepResult(action=action, slices=slices, reclaimed_bytes=reclaimed)
