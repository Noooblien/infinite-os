"""Automated unit and safety tests for Infinite OS PC."""

from __future__ import annotations

import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from infiniteos.catalog import (
    FEATURED_CATALOG,
    OsEntry,
    parse_simplestreams_catalog,
    resolve_latest_rootfs,
    validate_tar_member_safety,
)
from infiniteos.config import probe_host_health, validate_safe_id
from infiniteos.display import (
    build_guest_session_shell_command,
    build_nested_display_plan,
    get_x11_socket_path,
    supervise_display_and_guest,
)
from infiniteos.engine import IncusEngine, NspawnEngine, distro_family_for_entry
from infiniteos.freezer import current_process_in_slice, set_host_apps_sleep
from infiniteos.storage import (
    build_overlay_mount_options,
    check_start_disk_headroom,
    get_instance_paths,
    validate_allocation_gb,
)


SAMPLE_INDEX = {
    "products": {
        "kali:current:amd64:default": {
            "os": "Kali",
            "release": "current",
            "arch": "amd64",
            "variant": "default",
            "versions": {
                "20261230_17:14": {
                    "items": {
                        "rootfs.tar.xz": {
                            "path": "images/kali/current/amd64/default/20261230_17:14/rootfs.tar.xz",
                            "sha256": "a" * 64,
                            "size": 123456789,
                        }
                    }
                }
            },
        },
        "customos:rolling:amd64:default": {
            "os": "CustomOS",
            "release": "rolling",
            "arch": "amd64",
            "variant": "default",
            "versions": {},
        },
        "kali:current:arm64:default": {
            "os": "Kali",
            "release": "current",
            "arch": "arm64",
            "variant": "default",
            "versions": {},
        },
    }
}


class TestValidationAndStorage(unittest.TestCase):
    def test_validate_safe_id_accepts_valid(self) -> None:
        self.assertEqual(validate_safe_id("kali-current"), "kali-current")
        self.assertEqual(validate_safe_id("archlinux-2026"), "archlinux-2026")

    def test_validate_safe_id_rejects_traversal(self) -> None:
        for bad in ("../etc", "/root", "Kali", "a", "kali;rm", "a" * 60):
            with self.assertRaises(ValueError):
                validate_safe_id(bad)

    def test_allocation_enforces_bounds_and_host_buffer(self) -> None:
        self.assertFalse(validate_allocation_gb(4, host_free_gb=500).ok)
        self.assertTrue(validate_allocation_gb(30, host_free_gb=500).ok)
        self.assertFalse(validate_allocation_gb(30, host_free_gb=40).ok)  # leaves < 25 GB
        self.assertFalse(validate_allocation_gb(20, host_free_gb=28).ok)

    def test_start_disk_headroom_overcommit_guard(self) -> None:
        self.assertTrue(check_start_disk_headroom(host_free_gb=100.0).ok)
        self.assertFalse(check_start_disk_headroom(host_free_gb=18.5).ok)

    def test_overlay_paths_and_options(self) -> None:
        paths = get_instance_paths("kali-current", data_root=Path("/tmp/ios-test"))
        opts = build_overlay_mount_options(paths)
        self.assertIn("lowerdir=/tmp/ios-test/instances/kali-current/lower", opts)
        self.assertIn("upperdir=/tmp/ios-test/instances/kali-current/upper-mnt/upper", opts)
        self.assertIn("workdir=/tmp/ios-test/instances/kali-current/upper-mnt/work", opts)


class TestCatalogAndTarSafety(unittest.TestCase):
    def test_parse_simplestreams_filters_amd64_and_preserves_featured(self) -> None:
        items = parse_simplestreams_catalog(SAMPLE_INDEX)
        ids = {item.os_id for item in items}
        self.assertIn("kali-current", ids)
        self.assertIn("customos-rolling", ids)
        self.assertIn("android-waydroid", ids)
        self.assertGreaterEqual(len(items), len(FEATURED_CATALOG))

    def test_resolve_latest_rootfs(self) -> None:
        kali = next(e for e in FEATURED_CATALOG if e.os_id == "kali-current")
        resolved = resolve_latest_rootfs(SAMPLE_INDEX, kali)
        self.assertEqual(resolved.version, "20261230_17:14")
        self.assertEqual(resolved.sha256, "a" * 64)
        self.assertTrue(resolved.tarball_url.startswith("https://images.linuxcontainers.org/"))

    def test_tar_member_safety_blocks_traversal_and_escapes(self) -> None:
        safe = tarfile.TarInfo("usr/bin/bash")
        validate_tar_member_safety(safe)

        safe_link = tarfile.TarInfo("bin/sh")
        safe_link.type = tarfile.SYMTYPE
        safe_link.linkname = "/usr/bin/dash"
        validate_tar_member_safety(safe_link)

        for bad_name in ("../etc/passwd", "/etc/shadow", "a/../../escape"):
            bad = tarfile.TarInfo(bad_name)
            with self.assertRaises(ValueError):
                validate_tar_member_safety(bad)

        bad_hard = tarfile.TarInfo("evil")
        bad_hard.type = tarfile.LNKTYPE
        bad_hard.linkname = "../../etc/passwd"
        with self.assertRaises(ValueError):
            validate_tar_member_safety(bad_hard)


class TestFreezerAndDisplay(unittest.TestCase):
    def test_freezer_dry_run_defaults_to_app_slice_only(self) -> None:
        res = set_host_apps_sleep(True, dry_run=True)
        self.assertEqual(res.action, "freeze")
        self.assertEqual(res.slices, ("app.slice",))

    def test_freezer_blocks_self_freeze_inside_app_slice(self) -> None:
        with mock.patch("infiniteos.freezer.current_process_in_slice", return_value=True):
            res = set_host_apps_sleep(True, dry_run=False)
            self.assertIsNotNone(res.skipped_reason)
            self.assertIn("app.slice", res.skipped_reason or "")

    def test_freezer_writes_freeze_and_thaw_in_temp_cgroup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            app_dir = base / "app.slice"
            app_dir.mkdir()
            (app_dir / "cgroup.freeze").write_text("0\n", encoding="utf-8")
            (app_dir / "memory.current").write_text("104857600\n", encoding="utf-8")

            with mock.patch("infiniteos.freezer.current_process_in_slice", return_value=False):
                frozen = set_host_apps_sleep(True, cgroup_base=base, dry_run=False)
                self.assertIsNone(frozen.skipped_reason)
                self.assertEqual((app_dir / "cgroup.freeze").read_text(encoding="utf-8"), "1\n")

                thawed = set_host_apps_sleep(False, cgroup_base=base, dry_run=False)
                self.assertEqual(thawed.action, "thaw")
                self.assertEqual((app_dir / "cgroup.freeze").read_text(encoding="utf-8"), "0\n")

    def test_nested_display_plan_avoids_cage_and_uses_labwc_or_xwayland(self) -> None:
        xfce_plan = build_nested_display_plan("kali-current", "xfce", compositor="Xwayland")
        self.assertEqual(xfce_plan.compositor, "Xwayland")
        self.assertIn("-fullscreen", xfce_plan.launch_argv)
        self.assertNotIn("-noreset", xfce_plan.launch_argv)
        self.assertEqual(xfce_plan.socket_path, get_x11_socket_path(":42"))

        labwc_plan = build_nested_display_plan("archlinux-current", "plasma", compositor="labwc")
        self.assertEqual(labwc_plan.compositor, "labwc")
        self.assertEqual(labwc_plan.display_env["WAYLAND_DISPLAY"], "wayland-infinite-archlinux-current")

    def test_guest_session_shell_command_and_supervision(self) -> None:
        cmd = build_guest_session_shell_command({"DISPLAY": ":42", "XAUTHORITY": ""}, "xfce")
        self.assertIn("DISPLAY=:42", cmd)
        self.assertIn("dbus-run-session startxfce4", cmd)

        with tempfile.TemporaryDirectory() as tmp:
            sock = Path(tmp) / "X42"
            sock.write_text("", encoding="utf-8")
            # Guest exits immediately -> display sleep process gets terminated.
            out_guest = supervise_display_and_guest(
                ("sleep", "10"),
                ["true"],
                socket_path=sock,
                poll_s=0.05,
            )
            self.assertEqual(out_guest.ended_by, "guest")
            # Display exits immediately -> guest sleep process gets terminated.
            out_disp = supervise_display_and_guest(
                ("true",),
                ["sleep", "10"],
                socket_path=sock,
                poll_s=0.05,
            )
            self.assertEqual(out_disp.ended_by, "display")


class TestEnginesAndHostProbe(unittest.TestCase):
    def test_incus_commands(self) -> None:
        eng = IncusEngine()
        kali = next(e for e in FEATURED_CATALOG if e.os_id == "kali-current")
        self.assertEqual(
            eng.create_command(kali, 30),
            [
                "incus",
                "init",
                "images:kali/current",
                "ios-kali-current",
                "--storage",
                "infiniteos-pool",
                "--device",
                "root,size=30GiB",
            ],
        )
        self.assertEqual(eng.reset_command("kali-current"), ["incus", "snapshot", "restore", "ios-kali-current", "clean"])
        self.assertEqual(distro_family_for_entry(kali), "kali")
        self.assertEqual(
            eng.gpu_device_command("kali-current"),
            ["incus", "config", "device", "add", "ios-kali-current", "gpu", "gpu", "mode=0666"],
        )
        self.assertEqual(
            eng.x11_proxy_device_command("kali-current", ":42"),
            [
                "incus",
                "config",
                "device",
                "add",
                "ios-kali-current",
                "x11-42",
                "proxy",
                "bind=container",
                "connect=unix:/tmp/.X11-unix/X42",
                "listen=unix:/tmp/.X11-unix/X42",
                "mode=0666",
            ],
        )
        guest_cmd = eng.guest_desktop_command("kali-current", {"DISPLAY": ":42", "XAUTHORITY": ""}, "xfce")
        self.assertEqual(guest_cmd[:6], ["incus", "exec", "ios-kali-current", "--", "su", "-"])
        self.assertEqual(guest_cmd[6], "infinite")
        self.assertIn("startxfce4", guest_cmd[8])

    def test_nspawn_commands(self) -> None:
        eng = NspawnEngine()
        kali = next(e for e in FEATURED_CATALOG if e.os_id == "kali-current")
        self.assertEqual(
            eng.create_command(kali, 25),
            ["pkexec", "/usr/local/libexec/infiniteosd-helper", "create-quota", "kali-current", "25"],
        )
        self.assertEqual(
            eng.delete_command("kali-current"),
            ["pkexec", "/usr/local/libexec/infiniteosd-helper", "delete-instance", "kali-current"],
        )

    def test_host_health_probe_runs_cleanly(self) -> None:
        health = probe_host_health()
        self.assertGreater(health.free_disk_gb, 0.0)
        self.assertGreater(health.total_ram_gb, 0.0)
        self.assertIsInstance(current_process_in_slice("app.slice"), bool)


if __name__ == "__main__":
    unittest.main()
