"""Official Linux Containers catalog loader, SHA-256 verification, and safe tar checks."""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import tarfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import LXC_STREAMS_BASE, LXC_STREAMS_INDEX, USER_CACHE_DIR, validate_safe_id


@dataclass(frozen=True)
class OsEntry:
    """Metadata describing a switchable OS entry in the Infinite OS catalog."""

    os_id: str
    name: str
    release: str
    category: str
    engine: str  # "container" | "waydroid" | "kvm"
    desktop_profile: str
    description: str
    lxc_product_key: str | None = None
    recommended_gb: int = 25
    supports_native_gpu: bool = True
    supports_reset: bool = True
    notes: str = ""


@dataclass(frozen=True)
class ResolvedImage:
    """Resolved upstream tarball URL and expected SHA-256 digest."""

    os_id: str
    version: str
    tarball_url: str
    sha256: str
    size_bytes: int


FEATURED_CATALOG: tuple[OsEntry, ...] = (
    OsEntry(
        os_id="kali-current",
        name="Kali Linux",
        release="current",
        category="Security",
        engine="container",
        desktop_profile="xfce",
        description="Full pentesting and security toolkit with native Iris Xe graphics.",
        lxc_product_key="kali:current:amd64:default",
        recommended_gb=30,
        notes="Raw Wi-Fi monitor mode requires handing over the adapter or using a USB Wi-Fi dongle.",
    ),
    OsEntry(
        os_id="archlinux-current",
        name="Arch Linux",
        release="current",
        category="Rolling",
        engine="container",
        desktop_profile="plasma",
        description="Clean rolling-release Linux with pacman, AUR access, and native speed.",
        lxc_product_key="archlinux:current:amd64:default",
        recommended_gb=25,
    ),
    OsEntry(
        os_id="cachyos-current",
        name="CachyOS",
        release="current",
        category="Rolling",
        engine="container",
        desktop_profile="plasma",
        description="Performance-tuned Arch derivative built for snappy desktop responsiveness.",
        lxc_product_key="cachyos:current:amd64:default",
        recommended_gb=25,
    ),
    OsEntry(
        os_id="fedora-43",
        name="Fedora Workstation",
        release="43",
        category="Desktop",
        engine="container",
        desktop_profile="xfce",
        description="Modern upstream Linux desktop with DNF and fresh toolchains.",
        lxc_product_key="fedora:43:amd64:default",
        recommended_gb=25,
    ),
    OsEntry(
        os_id="debian-trixie",
        name="Debian",
        release="trixie",
        category="Desktop",
        engine="container",
        desktop_profile="xfce",
        description="Rock-solid Debian base ideal for clean dev and client workspaces.",
        lxc_product_key="debian:trixie:amd64:default",
        recommended_gb=20,
    ),
    OsEntry(
        os_id="mint-xia",
        name="Linux Mint",
        release="xia",
        category="Desktop",
        engine="container",
        desktop_profile="xfce",
        description="Familiar desktop layout ready for everyday browsing and office work.",
        lxc_product_key="mint:xia:amd64:default",
        recommended_gb=25,
    ),
    OsEntry(
        os_id="ubuntu-noble",
        name="Ubuntu Clean Workspace",
        release="noble",
        category="Desktop",
        engine="container",
        desktop_profile="xfce",
        description="Throwaway Ubuntu 24.04 sandbox you can reset without touching your host.",
        lxc_product_key="ubuntu:noble:amd64:default",
        recommended_gb=20,
    ),
    OsEntry(
        os_id="opensuse-tumbleweed",
        name="openSUSE Tumbleweed",
        release="tumbleweed",
        category="Rolling",
        engine="container",
        desktop_profile="xfce",
        description="Rolling SUSE distro with zypper and clean desktop snapshots.",
        lxc_product_key="opensuse:tumbleweed:amd64:default",
        recommended_gb=25,
    ),
    OsEntry(
        os_id="alpine-edge",
        name="Alpine Linux",
        release="edge",
        category="Lightweight",
        engine="container",
        desktop_profile="xfce",
        description="Tiny musl-based Linux environment that boots in moments.",
        lxc_product_key="alpine:edge:amd64:default",
        recommended_gb=10,
    ),
    OsEntry(
        os_id="voidlinux-current",
        name="Void Linux",
        release="current",
        category="Lightweight",
        engine="container",
        desktop_profile="xfce",
        description="Independent rolling distro powered by runit and XBPS.",
        lxc_product_key="voidlinux:current:amd64:default",
        recommended_gb=15,
    ),
    OsEntry(
        os_id="nixos-unstable",
        name="NixOS",
        release="unstable",
        category="Developer",
        engine="container",
        desktop_profile="xfce",
        description="Reproducible declarative Linux workspace.",
        lxc_product_key="nixos:unstable:amd64:default",
        recommended_gb=30,
    ),
    OsEntry(
        os_id="android-waydroid",
        name="Android (Waydroid)",
        release="LineageOS x86_64",
        category="Mobile",
        engine="waydroid",
        desktop_profile="waydroid",
        description="Runs full Android directly on the host kernel using binder_linux.",
        lxc_product_key=None,
        recommended_gb=20,
        notes="Runs on the host via Waydroid with binder_linux loaded.",
    ),
    OsEntry(
        os_id="windows-11-kvm",
        name="Windows 11 (KVM Slot)",
        release="x86_64 ISO",
        category="KVM",
        engine="kvm",
        desktop_profile="rdp",
        description="Optional non-reboot Windows workspace via /dev/kvm and qcow2 snapshots.",
        lxc_product_key=None,
        recommended_gb=60,
        supports_native_gpu=False,
        notes="Uses virtual display on single-GPU laptops; kernel anti-cheat games (Valorant) do not run inside VMs.",
    ),
)


def parse_simplestreams_catalog(index_data: dict) -> list[OsEntry]:
    """Parse all amd64 container entries from a SimpleStreams images.json dictionary."""
    featured_by_key = {
        entry.lxc_product_key: entry
        for entry in FEATURED_CATALOG
        if entry.lxc_product_key
    }
    results: list[OsEntry] = []
    seen_ids: set[str] = set()

    products = index_data.get("products", {})
    for key, prod in sorted(products.items()):
        if prod.get("arch") != "amd64" or prod.get("variant", "default") != "default":
            continue
        if key in featured_by_key:
            entry = featured_by_key[key]
            results.append(entry)
            seen_ids.add(entry.os_id)
            continue

        os_raw = str(prod.get("os", "")).lower().replace("_", "-")
        rel_raw = str(prod.get("release", "")).lower().replace("_", "-").replace(".", "-")
        candidate_id = f"{os_raw}-{rel_raw}".strip("-")
        try:
            validate_safe_id(candidate_id)
        except ValueError:
            continue
        if candidate_id in seen_ids:
            continue
        seen_ids.add(candidate_id)
        results.append(
            OsEntry(
                os_id=candidate_id,
                name=str(prod.get("os", os_raw)).title(),
                release=str(prod.get("release", rel_raw)),
                category="Community LXC",
                engine="container",
                desktop_profile="xfce",
                description=f"Upstream Linux Containers rootfs ({prod.get('os')} {prod.get('release')}).",
                lxc_product_key=key,
                recommended_gb=20,
            )
        )

    for entry in FEATURED_CATALOG:
        if entry.os_id not in seen_ids:
            results.append(entry)
            seen_ids.add(entry.os_id)

    return results


def fetch_live_catalog(timeout_sec: int = 15) -> list[OsEntry]:
    """Fetch and parse the live SimpleStreams catalog, caching a copy locally."""
    req = urllib.request.Request(
        LXC_STREAMS_INDEX,
        headers={"User-Agent": "InfiniteOS-PC/0.1"},
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        raw = resp.read().decode("utf-8")
    data = json.loads(raw)

    USER_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    (USER_CACHE_DIR / "images.json").write_text(raw, encoding="utf-8")
    return parse_simplestreams_catalog(data)


def load_cached_or_featured_catalog() -> list[OsEntry]:
    """Return cached SimpleStreams catalog if present, otherwise built-in featured list."""
    cached = USER_CACHE_DIR / "images.json"
    if cached.exists():
        try:
            return parse_simplestreams_catalog(json.loads(cached.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass
    return list(FEATURED_CATALOG)


def resolve_latest_rootfs(index_data: dict, entry: OsEntry) -> ResolvedImage:
    """Resolve the newest rootfs.tar.xz URL and SHA-256 checksum for an entry."""
    if not entry.lxc_product_key:
        raise ValueError(f"{entry.name} is not an LXC rootfs entry.")
    product = index_data.get("products", {}).get(entry.lxc_product_key)
    if not product:
        raise KeyError(f"Product {entry.lxc_product_key} not found in upstream catalog.")
    versions = product.get("versions", {})
    if not versions:
        raise ValueError(f"No published versions for {entry.lxc_product_key}.")

    latest_ver = sorted(versions.keys())[-1]
    items = versions[latest_ver].get("items", {})
    rootfs_item = items.get("rootfs.tar.xz")
    if not rootfs_item:
        # Fallback to any rootfs tarball item if naming differs.
        for item_key, item_val in items.items():
            if "rootfs.tar" in item_key and item_val.get("path"):
                rootfs_item = item_val
                break
    if not rootfs_item or not rootfs_item.get("path") or not rootfs_item.get("sha256"):
        raise ValueError(f"No rootfs.tar.xz with SHA-256 found for {entry.lxc_product_key}.")

    rel_path = str(rootfs_item["path"]).lstrip("/")
    return ResolvedImage(
        os_id=entry.os_id,
        version=latest_ver,
        tarball_url=f"{LXC_STREAMS_BASE}/{rel_path}",
        sha256=str(rootfs_item["sha256"]).lower(),
        size_bytes=int(rootfs_item.get("size", 0)),
    )


def download_and_verify_rootfs(
    resolved: ResolvedImage,
    dest_dir: Path,
    progress_cb: Callable[[int, int], None] | None = None,
) -> Path:
    """Download rootfs tarball to dest_dir and verify its SHA-256 checksum."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / f"{resolved.os_id}-{resolved.version}-rootfs.tar.xz"
    tmp_path = target.with_suffix(".part")

    req = urllib.request.Request(
        resolved.tarball_url,
        headers={"User-Agent": "InfiniteOS-PC/0.1"},
    )
    digest = hashlib.sha256()
    downloaded = 0
    with urllib.request.urlopen(req, timeout=60) as resp, tmp_path.open("wb") as out:
        total = int(resp.headers.get("Content-Length") or resolved.size_bytes or 0)
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            digest.update(chunk)
            downloaded += len(chunk)
            if progress_cb:
                progress_cb(downloaded, total)

    actual_sha = digest.hexdigest().lower()
    if actual_sha != resolved.sha256:
        tmp_path.unlink(missing_ok=True)
        raise ValueError(
            f"SHA-256 mismatch for {resolved.os_id}: expected {resolved.sha256}, got {actual_sha}"
        )

    tmp_path.replace(target)
    return target


def validate_tar_member_safety(member: tarfile.TarInfo) -> None:
    """Reject path traversal, absolute paths, and unsafe link escapes in tar archives."""
    norm = posixpath.normpath(member.name)
    if norm.startswith("/") or norm == ".." or norm.startswith("../"):
        raise ValueError(f"Unsafe tar member path: {member.name!r}")

    if member.issym() or member.islnk():
        link = member.linkname
        if member.islnk():
            norm_link = posixpath.normpath(link)
            if norm_link.startswith("/") or norm_link == ".." or norm_link.startswith("../"):
                raise ValueError(f"Unsafe hardlink target {link!r} in {member.name!r}")
        else:
            # Symlinks inside a rootfs may be relative or rootfs-rooted; resolve inside '/'.
            parent_dir = posixpath.dirname("/" + norm)
            resolved_target = (
                posixpath.normpath(link)
                if link.startswith("/")
                else posixpath.normpath(posixpath.join(parent_dir, link))
            )
            if not resolved_target.startswith("/"):
                raise ValueError(f"Unsafe symlink escape {link!r} in {member.name!r}")
