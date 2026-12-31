"""Storage quota validation, sparse disk images, and OverlayFS helpers."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from .config import (
    MAX_ALLOC_GB,
    MIN_ALLOC_GB,
    MIN_HOST_FREE_GB,
    SYSTEM_DATA_ROOT,
    validate_safe_id,
)


@dataclass(frozen=True)
class AllocationCheck:
    """Result of validating a requested GB quota against host disk free space."""

    ok: bool
    requested_gb: int
    max_safe_gb: int
    host_free_gb: float
    reason: str = ""


@dataclass(frozen=True)
class InstancePaths:
    """On-disk layout for a single installed guest OS instance."""

    os_id: str
    root: Path
    base_squashfs: Path
    quota_img: Path
    lower_dir: Path
    upper_mnt: Path
    work_dir: Path
    delta_dir: Path
    merged_dir: Path
    meta_json: Path


def get_host_free_gb() -> float:
    """Return available GiB on the root filesystem."""
    return round(shutil.disk_usage("/").free / (1024**3), 1)


def get_max_safe_alloc_gb(host_free_gb: float | None = None) -> int:
    """Return the maximum GB safe to allocate while keeping the host buffer intact."""
    free_gb = get_host_free_gb() if host_free_gb is None else host_free_gb
    available = int(free_gb) - MIN_HOST_FREE_GB
    return max(0, min(MAX_ALLOC_GB, available))


def validate_allocation_gb(
    requested_gb: int, host_free_gb: float | None = None
) -> AllocationCheck:
    """Ensure the requested GB allocation leaves enough host headroom."""
    free_gb = get_host_free_gb() if host_free_gb is None else round(host_free_gb, 1)
    max_safe = get_max_safe_alloc_gb(free_gb)

    if requested_gb < MIN_ALLOC_GB:
        return AllocationCheck(
            ok=False,
            requested_gb=requested_gb,
            max_safe_gb=max_safe,
            host_free_gb=free_gb,
            reason=f"Minimum allocation is {MIN_ALLOC_GB} GB.",
        )

    if max_safe < MIN_ALLOC_GB:
        return AllocationCheck(
            ok=False,
            requested_gb=requested_gb,
            max_safe_gb=max_safe,
            host_free_gb=free_gb,
            reason=(
                f"Host disk only has {free_gb} GB free; at least "
                f"{MIN_HOST_FREE_GB + MIN_ALLOC_GB} GB free is required."
            ),
        )

    if requested_gb > max_safe:
        return AllocationCheck(
            ok=False,
            requested_gb=requested_gb,
            max_safe_gb=max_safe,
            host_free_gb=free_gb,
            reason=(
                f"Requested {requested_gb} GB exceeds safe limit ({max_safe} GB) "
                f"preserving {MIN_HOST_FREE_GB} GB for the host OS."
            ),
        )

    return AllocationCheck(
        ok=True,
        requested_gb=requested_gb,
        max_safe_gb=max_safe,
        host_free_gb=free_gb,
    )


def check_start_disk_headroom(host_free_gb: float | None = None) -> AllocationCheck:
    """Recheck host free disk before every guest start to guard sparse overcommit."""
    free_gb = get_host_free_gb() if host_free_gb is None else round(host_free_gb, 1)
    if free_gb < MIN_HOST_FREE_GB:
        return AllocationCheck(
            ok=False,
            requested_gb=0,
            max_safe_gb=0,
            host_free_gb=free_gb,
            reason=(
                f"Host free space ({free_gb} GB) dropped below the "
                f"{MIN_HOST_FREE_GB} GB safety floor. Free space or reset an unused guest."
            ),
        )
    return AllocationCheck(
        ok=True,
        requested_gb=0,
        max_safe_gb=get_max_safe_alloc_gb(free_gb),
        host_free_gb=free_gb,
    )


def get_instance_paths(os_id: str, data_root: Path = SYSTEM_DATA_ROOT) -> InstancePaths:
    """Build verified paths for a guest OS image and its GB-capped overlay."""
    safe_id = validate_safe_id(os_id)
    image_dir = data_root / "images" / safe_id
    inst_dir = data_root / "instances" / safe_id
    upper_mnt = inst_dir / "upper-mnt"
    return InstancePaths(
        os_id=safe_id,
        root=inst_dir,
        base_squashfs=image_dir / "rootfs.squashfs",
        quota_img=inst_dir / "quota.ext4.img",
        lower_dir=inst_dir / "lower",
        upper_mnt=upper_mnt,
        work_dir=upper_mnt / "work",
        delta_dir=upper_mnt / "upper",
        merged_dir=inst_dir / "merged",
        meta_json=inst_dir / "instance.json",
    )


def build_overlay_mount_options(paths: InstancePaths) -> str:
    """Return the kernel OverlayFS mount option string for a guest instance."""
    return (
        f"lowerdir={paths.lower_dir},"
        f"upperdir={paths.delta_dir},"
        f"workdir={paths.work_dir}"
    )
