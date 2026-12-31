"""Engine abstraction and Incus / systemd-nspawn backend command builders."""

from __future__ import annotations

import shutil
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from .catalog import OsEntry
from .config import validate_safe_id
from .display import build_guest_session_shell_command, get_x11_socket_path
from .storage import check_start_disk_headroom, get_instance_paths, validate_allocation_gb


def distro_family_for_entry(entry: OsEntry) -> str:
    """Map an OsEntry to the provisioning script distro family name."""
    prefix = entry.os_id.split("-", 1)[0]
    mapping = {
        "kali": "kali",
        "debian": "debian",
        "ubuntu": "ubuntu",
        "mint": "mint",
        "archlinux": "arch",
        "cachyos": "cachyos",
        "fedora": "fedora",
        "opensuse": "opensuse",
        "alpine": "alpine",
    }
    return mapping.get(prefix, "debian")


@dataclass(frozen=True)
class EngineResult:
    """Standardized response returned by all Infinite OS backend operations."""

    ok: bool
    message: str
    command: tuple[str, ...] = ()


class OsEngine(ABC):
    """Unified engine interface mirrored with the future infiniteosd Rust trait."""

    name: str

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if host dependencies for this engine are installed."""

    @abstractmethod
    def create_command(self, entry: OsEntry, quota_gb: int) -> list[str]:
        """Build the command to create and size-cap a guest instance."""

    @abstractmethod
    def start_command(self, os_id: str) -> list[str]:
        """Build the command to start/resume the guest instance."""

    @abstractmethod
    def freeze_command(self, os_id: str) -> list[str]:
        """Build the command to pause/freeze the guest instance."""

    @abstractmethod
    def reset_command(self, os_id: str) -> list[str]:
        """Build the command to reset the guest back to its clean snapshot."""

    @abstractmethod
    def delete_command(self, os_id: str) -> list[str]:
        """Build the command to delete the guest instance completely."""

    def validate_create(self, entry: OsEntry, quota_gb: int) -> EngineResult:
        """Validate safe ID and disk headroom before creating an instance."""
        validate_safe_id(entry.os_id)
        alloc = validate_allocation_gb(quota_gb)
        if not alloc.ok:
            return EngineResult(ok=False, message=alloc.reason)
        return EngineResult(ok=True, message="Allocation verified.")

    def validate_start(self) -> EngineResult:
        """Verify disk headroom on every start to prevent sparse overcommit."""
        check = check_start_disk_headroom()
        if not check.ok:
            return EngineResult(ok=False, message=check.reason)
        return EngineResult(ok=True, message="Disk headroom verified.")


class IncusEngine(OsEngine):
    """Primary engine using Incus containers/VMs, btrfs quotas, and snapshots."""

    name = "incus"
    pool_name = "infiniteos-pool"

    def is_available(self) -> bool:
        return shutil.which("incus") is not None

    @staticmethod
    def instance_name(os_id: str) -> str:
        return f"ios-{validate_safe_id(os_id)}"

    @staticmethod
    def upstream_image_ref(entry: OsEntry) -> str:
        if not entry.lxc_product_key:
            raise ValueError(f"{entry.name} does not use an LXC image reference.")
        os_part, rel_part, *_ = entry.lxc_product_key.split(":")
        return f"images:{os_part}/{rel_part}"

    def create_command(self, entry: OsEntry, quota_gb: int) -> list[str]:
        inst = self.instance_name(entry.os_id)
        img_ref = self.upstream_image_ref(entry)
        return [
            "incus",
            "init",
            img_ref,
            inst,
            "--storage",
            self.pool_name,
            "--device",
            f"root,size={quota_gb}GiB",
        ]

    def exists_command(self, os_id: str) -> list[str]:
        return ["incus", "info", self.instance_name(os_id)]

    def snapshot_exists_command(self, os_id: str, name: str = "clean") -> list[str]:
        return ["incus", "snapshot", "show", self.instance_name(os_id), name]

    def clean_snapshot_command(self, os_id: str) -> list[str]:
        return ["incus", "snapshot", "create", self.instance_name(os_id), "clean"]

    def device_remove_command(self, os_id: str, device_name: str) -> list[str]:
        return ["incus", "config", "device", "remove", self.instance_name(os_id), device_name]

    def gpu_device_command(self, os_id: str) -> list[str]:
        return [
            "incus",
            "config",
            "device",
            "add",
            self.instance_name(os_id),
            "gpu",
            "gpu",
            "mode=0666",
        ]

    def x11_proxy_device_command(self, os_id: str, display_num: str = ":42") -> list[str]:
        sock_path = str(get_x11_socket_path(display_num))
        clean_num = display_num.lstrip(":").split(".", 1)[0]
        return [
            "incus",
            "config",
            "device",
            "add",
            self.instance_name(os_id),
            f"x11-{clean_num}",
            "proxy",
            "bind=container",
            f"connect=unix:{sock_path}",
            f"listen=unix:{sock_path}",
            "mode=0666",
        ]

    def wait_ready_command(self, os_id: str) -> list[str]:
        return ["incus", "exec", self.instance_name(os_id), "--", "true"]

    def is_provisioned_command(self, os_id: str) -> list[str]:
        return [
            "incus",
            "exec",
            self.instance_name(os_id),
            "--",
            "test",
            "-f",
            "/etc/infiniteos-provisioned",
        ]

    def push_provision_script_command(self, os_id: str, script_path: Path) -> list[str]:
        return [
            "incus",
            "file",
            "push",
            str(script_path),
            f"{self.instance_name(os_id)}/tmp/infiniteos-provision.sh",
        ]

    def run_provision_command(
        self,
        os_id: str,
        distro_family: str,
        guest_user: str = "infinite",
    ) -> list[str]:
        if distro_family == "alpine":
            return [
                "incus",
                "exec",
                self.instance_name(os_id),
                "--",
                "sh",
                "-c",
                f"command -v bash >/dev/null 2>&1 || apk add --no-cache bash; exec bash /tmp/infiniteos-provision.sh {distro_family} {guest_user}",
            ]
        return [
            "incus",
            "exec",
            self.instance_name(os_id),
            "--",
            "bash",
            "/tmp/infiniteos-provision.sh",
            distro_family,
            guest_user,
        ]

    def guest_desktop_command(
        self,
        os_id: str,
        display_env: dict[str, str],
        desktop_profile: str = "xfce",
        guest_user: str = "infinite",
    ) -> list[str]:
        shell_cmd = build_guest_session_shell_command(display_env, desktop_profile)
        return [
            "incus",
            "exec",
            self.instance_name(os_id),
            "--",
            "su",
            "-",
            guest_user,
            "-c",
            shell_cmd,
        ]

    def start_command(self, os_id: str) -> list[str]:
        return ["incus", "start", self.instance_name(os_id)]

    def freeze_command(self, os_id: str) -> list[str]:
        return ["incus", "pause", self.instance_name(os_id)]

    def reset_command(self, os_id: str) -> list[str]:
        return ["incus", "snapshot", "restore", self.instance_name(os_id), "clean"]

    def delete_command(self, os_id: str) -> list[str]:
        return ["incus", "delete", "--force", self.instance_name(os_id)]


class NspawnEngine(OsEngine):
    """Fallback spike engine using infiniteosd-helper + systemd-nspawn + OverlayFS."""

    name = "nspawn"
    helper_path = Path("/usr/local/libexec/infiniteosd-helper")

    def is_available(self) -> bool:
        return shutil.which("systemd-nspawn") is not None and self.helper_path.exists()

    def _helper_cmd(self, *args: str) -> list[str]:
        return ["pkexec", str(self.helper_path), *args]

    def create_command(self, entry: OsEntry, quota_gb: int) -> list[str]:
        safe_id = validate_safe_id(entry.os_id)
        return self._helper_cmd("create-quota", safe_id, str(quota_gb))

    def start_command(self, os_id: str) -> list[str]:
        safe_id = validate_safe_id(os_id)
        return self._helper_cmd("start-container", safe_id)

    def freeze_command(self, os_id: str) -> list[str]:
        safe_id = validate_safe_id(os_id)
        return self._helper_cmd("stop-container", safe_id)

    def reset_command(self, os_id: str) -> list[str]:
        safe_id = validate_safe_id(os_id)
        return self._helper_cmd("reset-instance", safe_id)

    def delete_command(self, os_id: str) -> list[str]:
        safe_id = validate_safe_id(os_id)
        return self._helper_cmd("delete-instance", safe_id)


def select_best_engine(preferred: str = "auto") -> OsEngine:
    """Return the preferred engine if available, otherwise fallback cleanly."""
    incus = IncusEngine()
    nspawn = NspawnEngine()
    if preferred == "incus":
        return incus
    if preferred == "nspawn":
        return nspawn
    return incus if incus.is_available() else nspawn


def run_engine_command(cmd: list[str], *, dry_run: bool = False) -> EngineResult:
    """Execute a backend engine command safely and return structured feedback."""
    if dry_run:
        return EngineResult(ok=True, message="Dry-run validated.", command=tuple(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
        return EngineResult(ok=False, message=detail, command=tuple(cmd))
    return EngineResult(
        ok=True,
        message=proc.stdout.strip() or "Completed.",
        command=tuple(cmd),
    )


def instance_exists_on_disk(os_id: str) -> bool:
    """Return True if an nspawn instance quota image already exists locally."""
    paths = get_instance_paths(os_id)
    return paths.quota_img.exists()
