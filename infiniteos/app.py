"""Native GTK4 + Libadwaita desktop interface for Infinite OS."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from .catalog import (  # noqa: E402
    OsEntry,
    download_and_verify_rootfs,
    fetch_live_catalog,
    load_cached_or_featured_catalog,
    resolve_latest_rootfs,
)
from .config import (  # noqa: E402
    APP_ID,
    APP_NAME,
    DEFAULT_ALLOC_GB,
    MIN_ALLOC_GB,
    TAGLINE,
    USER_CACHE_DIR,
    HostHealth,
    probe_host_health,
)
from .display import build_nested_display_plan, supervise_display_and_guest  # noqa: E402
from .engine import (  # noqa: E402
    IncusEngine,
    NspawnEngine,
    distro_family_for_entry,
    run_engine_command,
    select_best_engine,
)
from .freezer import set_host_apps_sleep  # noqa: E402
from .storage import get_max_safe_alloc_gb, validate_allocation_gb  # noqa: E402


class InfiniteOsWindow(Adw.ApplicationWindow):
    """Main desktop switcher window."""

    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title=APP_NAME)
        self.set_default_size(1040, 700)

        self.health: HostHealth = probe_host_health()
        self.catalog: list[OsEntry] = load_cached_or_featured_catalog()
        self.filtered_catalog: list[OsEntry] = list(self.catalog)
        self.selected_os: OsEntry = self.catalog[0]
        self.preferred_engine: str = "auto"

        self._build_ui()
        self._populate_list()
        self._select_entry(self.selected_os)

    def _build_ui(self) -> None:
        root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        header = Adw.HeaderBar()
        title_widget = Adw.WindowTitle(title=APP_NAME, subtitle=TAGLINE)
        header.set_title_widget(title_widget)

        refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh OS Catalog")
        refresh_btn.connect("clicked", self._on_refresh_catalog)
        header.pack_start(refresh_btn)

        thaw_btn = Gtk.Button(label="Wake OG Apps", tooltip_text="Thaw all sleeping Ubuntu apps")
        thaw_btn.connect("clicked", self._on_wake_host_clicked)
        header.pack_end(thaw_btn)

        health_btn = Gtk.Button(icon_name="dialog-information-symbolic", tooltip_text="Host Readiness")
        health_btn.connect("clicked", self._on_show_health)
        header.pack_end(health_btn)

        root_box.append(header)

        self.banner = Adw.Banner()
        self.banner.set_button_label("Setup Info")
        self.banner.connect("button-clicked", self._on_show_health)
        if self.health.missing_host_tools:
            missing_str = ", ".join(self.health.missing_host_tools)
            self.banner.set_title(
                f"Host setup needed before live launch: missing {missing_str}"
            )
            self.banner.set_revealed(True)
        root_box.append(self.banner)

        split = Adw.OverlaySplitView()
        split.set_min_sidebar_width(290)
        split.set_max_sidebar_width(360)

        # Sidebar: Search + OS list
        sidebar_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        sidebar_box.set_margin_top(10)
        sidebar_box.set_margin_bottom(10)
        sidebar_box.set_margin_start(10)
        sidebar_box.set_margin_end(10)

        self.search_entry = Gtk.SearchEntry(placeholder_text="Search 60+ OSes (Kali, Arch, Fedora)...")
        self.search_entry.connect("search-changed", self._on_search_changed)
        sidebar_box.append(self.search_entry)

        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.add_css_class("navigation-sidebar")
        self.listbox.connect("row-selected", self._on_row_selected)
        scroll.set_child(self.listbox)
        sidebar_box.append(scroll)

        split.set_sidebar(sidebar_box)

        # Detail panel
        detail_scroll = Gtk.ScrolledWindow()
        detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        detail_box.set_margin_top(24)
        detail_box.set_margin_bottom(24)
        detail_box.set_margin_start(28)
        detail_box.set_margin_end(28)

        self.os_title_label = Gtk.Label(xalign=0)
        self.os_title_label.add_css_class("title-1")
        detail_box.append(self.os_title_label)

        self.os_subtitle_label = Gtk.Label(xalign=0, wrap=True)
        self.os_subtitle_label.add_css_class("dim-label")
        detail_box.append(self.os_subtitle_label)

        self.os_notes_label = Gtk.Label(xalign=0, wrap=True)
        self.os_notes_label.add_css_class("caption")
        detail_box.append(self.os_notes_label)

        # Configuration group
        prefs_group = Adw.PreferencesGroup(title="Launch Configuration")

        # GB allocation row
        max_safe = max(MIN_ALLOC_GB, get_max_safe_alloc_gb(self.health.free_disk_gb))
        self.gb_adjustment = Gtk.Adjustment(
            value=min(DEFAULT_ALLOC_GB, max_safe),
            lower=MIN_ALLOC_GB,
            upper=max_safe,
            step_increment=1,
            page_increment=5,
        )
        self.gb_row = Adw.SpinRow(
            title="Storage Quota (GB)",
            subtitle=f"Sparse hard-cap on disk ({self.health.free_disk_gb} GB free on host)",
            adjustment=self.gb_adjustment,
        )
        prefs_group.add(self.gb_row)

        # Auto-sleep toggle
        self.sleep_row = Adw.SwitchRow(
            title="Deep Sleep Host Apps on Switch",
            subtitle="Freezes Ubuntu app.slice to 0% CPU and thaws cleanly on exit",
            active=True,
        )
        prefs_group.add(self.sleep_row)

        self.reclaim_row = Adw.SwitchRow(
            title="Reclaim Frozen RAM to Swap",
            subtitle="Optional max-RAM mode; pushes paused Ubuntu pages to swap",
            active=False,
        )
        prefs_group.add(self.reclaim_row)

        # Engine selector row
        engine_model = Gtk.StringList.new(["Auto (Incus preferred)", "Incus", "systemd-nspawn"])
        self.engine_row = Adw.ComboRow(
            title="Container Engine",
            subtitle="Zero-VM kernel sharing for Linux guests",
            model=engine_model,
        )
        self.engine_row.connect("notify::selected", self._on_engine_changed)
        prefs_group.add(self.engine_row)

        detail_box.append(prefs_group)

        # Action bar
        actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.launch_btn = Gtk.Button(label="Download & Switch Now")
        self.launch_btn.add_css_class("suggested-action")
        self.launch_btn.add_css_class("pill")
        self.launch_btn.connect("clicked", self._on_launch_clicked)
        actions_box.append(self.launch_btn)

        self.reset_btn = Gtk.Button(label="Reset to Clean")
        self.reset_btn.add_css_class("pill")
        self.reset_btn.connect("clicked", self._on_reset_clicked)
        actions_box.append(self.reset_btn)

        self.delete_btn = Gtk.Button(label="Delete OS")
        self.delete_btn.add_css_class("destructive-action")
        self.delete_btn.add_css_class("pill")
        self.delete_btn.connect("clicked", self._on_delete_clicked)
        actions_box.append(self.delete_btn)

        detail_box.append(actions_box)

        self.progress_bar = Gtk.ProgressBar()
        self.progress_bar.set_visible(False)
        detail_box.append(self.progress_bar)

        self.status_label = Gtk.Label(xalign=0, wrap=True)
        self.status_label.add_css_class("monospace")
        detail_box.append(self.status_label)

        detail_scroll.set_child(detail_box)
        split.set_content(detail_scroll)

        root_box.append(split)
        self.set_content(root_box)

    def _populate_list(self) -> None:
        while True:
            row = self.listbox.get_row_at_index(0)
            if row is None:
                break
            self.listbox.remove(row)

        for entry in self.filtered_catalog:
            row = Gtk.ListBoxRow()
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.set_margin_top(6)
            box.set_margin_bottom(6)
            box.set_margin_start(8)
            box.set_margin_end(8)

            name_lbl = Gtk.Label(label=f"{entry.name} ({entry.release})", xalign=0)
            name_lbl.add_css_class("heading")
            meta_lbl = Gtk.Label(
                label=f"{entry.category} • {entry.engine}",
                xalign=0,
            )
            meta_lbl.add_css_class("caption")
            meta_lbl.add_css_class("dim-label")
            box.append(name_lbl)
            box.append(meta_lbl)
            row.set_child(box)
            row.entry = entry  # type: ignore[attr-defined]
            self.listbox.append(row)

        first = self.listbox.get_row_at_index(0)
        if first is not None:
            self.listbox.select_row(first)

    def _select_entry(self, entry: OsEntry) -> None:
        self.selected_os = entry
        self.os_title_label.set_label(f"{entry.name} ({entry.release})")
        gpu_note = "Native Intel GPU (renderD128)" if entry.supports_native_gpu else "Virtual Display"
        self.os_subtitle_label.set_label(
            f"{entry.description}\nEngine: {entry.engine} • {gpu_note} • Desktop: {entry.desktop_profile}"
        )
        self.os_notes_label.set_label(entry.notes)
        max_safe = max(MIN_ALLOC_GB, get_max_safe_alloc_gb(self.health.free_disk_gb))
        self.gb_adjustment.set_value(min(entry.recommended_gb, max_safe))

        display_plan = build_nested_display_plan(entry.os_id, entry.desktop_profile)
        self.status_label.set_label(
            f"Ready • Display plan: {display_plan.compositor} ({display_plan.notes})"
        )

    def _on_search_changed(self, entry_widget: Gtk.SearchEntry) -> None:
        query = entry_widget.get_text().strip().lower()
        if not query:
            self.filtered_catalog = list(self.catalog)
        else:
            self.filtered_catalog = [
                item
                for item in self.catalog
                if query in item.name.lower()
                or query in item.os_id.lower()
                or query in item.category.lower()
            ]
        self._populate_list()

    def _on_row_selected(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is not None and hasattr(row, "entry"):
            self._select_entry(row.entry)  # type: ignore[attr-defined]

    def _on_engine_changed(self, combo: Adw.ComboRow, _pspec: object) -> None:
        idx = combo.get_selected()
        self.preferred_engine = ("auto", "incus", "nspawn")[idx]

    def _set_status(self, message: str, fraction: float | None = None) -> None:
        def _apply() -> bool:
            self.status_label.set_label(message)
            if fraction is None:
                self.progress_bar.set_visible(False)
            else:
                self.progress_bar.set_visible(True)
                self.progress_bar.set_fraction(max(0.0, min(1.0, fraction)))
            return False

        GLib.idle_add(_apply)

    def _on_refresh_catalog(self, _btn: Gtk.Button) -> None:
        self._set_status("Fetching live catalog from images.linuxcontainers.org...", 0.2)

        def _worker() -> None:
            try:
                items = fetch_live_catalog()
                GLib.idle_add(self._apply_refreshed_catalog, items)
            except Exception as exc:  # noqa: BLE001
                self._set_status(f"Catalog refresh failed: {exc}")

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_refreshed_catalog(self, items: list[OsEntry]) -> bool:
        self.catalog = items
        self.filtered_catalog = items
        self._populate_list()
        self._set_status(f"Catalog updated: {len(items)} operating systems available.")
        return False

    def _on_launch_clicked(self, _btn: Gtk.Button) -> None:
        entry = self.selected_os
        quota_gb = int(self.gb_adjustment.get_value())

        alloc = validate_allocation_gb(quota_gb, self.health.free_disk_gb)
        if not alloc.ok:
            self._set_status(f"Blocked: {alloc.reason}")
            return

        if self.health.missing_host_tools:
            tools = ", ".join(self.health.missing_host_tools)
            self._set_status(
                f"Cannot launch yet: missing host packages ({tools}). "
                "Run scripts/install-host-deps.sh once first."
            )
            return

        engine = select_best_engine(self.preferred_engine)
        if not engine.is_available():
            self._set_status(
                f"Selected engine ({engine.name}) is not ready on host. "
                "Run scripts/install-host-deps.sh first."
            )
            return

        freeze_apps = self.sleep_row.get_active()
        reclaim = self.reclaim_row.get_active()

        def _find_provision_script() -> Path | None:
            for candidate in (
                Path(__file__).resolve().parent.parent / "scripts" / "provision-guest-desktop.sh",
                Path("/usr/local/lib/infinite-os/scripts/provision-guest-desktop.sh"),
                Path.home() / ".local" / "lib" / "infinite-os" / "scripts" / "provision-guest-desktop.sh",
            ):
                if candidate.is_file():
                    return candidate
            return None

        def _format_incus_error(msg: str) -> str:
            low = msg.lower()
            if "permission denied" in low and "unix.socket" in low:
                return (
                    "Incus access denied for this session. Log out and back in once "
                    "so your 'incus-admin' group takes effect, then click Launch again."
                )
            return msg

        def _worker() -> None:
            display_plan = build_nested_display_plan(entry.os_id, entry.desktop_profile)
            x11_device_added = False
            clean_num = display_plan.display_env.get("DISPLAY", ":42").lstrip(":").split(".", 1)[0]
            x11_dev_name = f"x11-{clean_num}"
            outcome_note = f"Returned safely to {self.health.os_name}."

            try:
                if entry.engine == "container" and isinstance(engine, NspawnEngine):
                    self._set_status(f"Resolving official {entry.name} image...", 0.1)
                    cached_index = USER_CACHE_DIR / "images.json"
                    if not cached_index.exists():
                        fetch_live_catalog()
                    index_data = json.loads(cached_index.read_text(encoding="utf-8"))
                    resolved = resolve_latest_rootfs(index_data, entry)

                    def _prog(done: int, total: int) -> None:
                        pct = (done / total) if total else 0.3
                        self._set_status(
                            f"Downloading {entry.name} ({done // (1024 * 1024)} MB)...",
                            0.1 + 0.5 * pct,
                        )

                    tarball = download_and_verify_rootfs(resolved, USER_CACHE_DIR, _prog)
                    self._set_status(f"Verified SHA-256 ({resolved.sha256[:12]}...). Preparing disk...", 0.7)
                    prep = run_engine_command(
                        ["pkexec", str(engine.helper_path), "prepare-image", entry.os_id, str(tarball)]
                    )
                    if not prep.ok:
                        outcome_note = f"Image prep failed: {prep.message}"
                        return

                create_res = engine.validate_create(entry, quota_gb)
                if not create_res.ok:
                    outcome_note = create_res.message
                    return

                start_ok = engine.validate_start()
                if not start_ok.ok:
                    outcome_note = start_ok.message
                    return

                if isinstance(engine, IncusEngine):
                    exists_res = run_engine_command(engine.exists_command(entry.os_id))
                    if not exists_res.ok:
                        if "permission denied" in exists_res.message.lower():
                            outcome_note = _format_incus_error(exists_res.message)
                            return
                        self._set_status(f"Downloading & creating {quota_gb} GB {entry.name}...", 0.3)
                        res_create = run_engine_command(engine.create_command(entry, quota_gb))
                        if not res_create.ok:
                            outcome_note = f"Create failed: {_format_incus_error(res_create.message)}"
                            return

                    self._set_status(f"Starting {entry.name} container...", 0.55)
                    res_start = run_engine_command(engine.start_command(entry.os_id))
                    if not res_start.ok and "already running" not in res_start.message.lower():
                        outcome_note = f"Start failed: {_format_incus_error(res_start.message)}"
                        return

                    # Wait briefly until systemd/exec inside the container is ready.
                    ready = False
                    for _ in range(30):
                        if run_engine_command(engine.wait_ready_command(entry.os_id)).ok:
                            ready = True
                            break
                        import time as _time
                        _time.sleep(0.5)
                    if not ready:
                        outcome_note = f"{entry.name} container did not become ready in time."
                        return

                    # Attach Intel GPU render node idempotently.
                    if entry.supports_native_gpu and Path("/dev/dri/renderD128").exists():
                        run_engine_command(engine.device_remove_command(entry.os_id, "gpu"))
                        run_engine_command(engine.gpu_device_command(entry.os_id))

                    # Auto-provision desktop environment once on first launch.
                    if not run_engine_command(engine.is_provisioned_command(entry.os_id)).ok:
                        script_path = _find_provision_script()
                        if script_path is None:
                            outcome_note = "Missing provision-guest-desktop.sh script."
                            return
                        family = distro_family_for_entry(entry)
                        self._set_status(
                            f"Waiting for network inside {entry.name}...",
                            0.65,
                        )
                        for _ in range(20):
                            dns_ok = run_engine_command(
                                [
                                    "incus",
                                    "exec",
                                    engine.instance_name(entry.os_id),
                                    "--",
                                    "sh",
                                    "-c",
                                    "getent hosts dl-cdn.alpinelinux.org >/dev/null 2>&1 || getent hosts deb.debian.org >/dev/null 2>&1 || getent hosts http.kali.org >/dev/null 2>&1",
                                ]
                            ).ok
                            if dns_ok:
                                break
                            import time as _time
                            _time.sleep(0.5)
                        self._set_status(
                            f"First-time setup: installing {entry.name} desktop (2-5 min)...",
                            0.72,
                        )
                        push_res = run_engine_command(
                            engine.push_provision_script_command(entry.os_id, script_path)
                        )
                        if not push_res.ok:
                            outcome_note = f"Failed to copy setup script: {push_res.message}"
                            return
                        prov_res = run_engine_command(
                            engine.run_provision_command(entry.os_id, family, "infinite")
                        )
                        if not prov_res.ok:
                            outcome_note = f"Desktop install failed: {prov_res.message}"
                            return

                    # Save a clean snapshot of the freshly provisioned desktop if none exists yet.
                    if not run_engine_command(engine.snapshot_exists_command(entry.os_id, "clean")).ok:
                        self._set_status(f"Saving clean reset snapshot for {entry.name}...", 0.88)
                        run_engine_command(engine.clean_snapshot_command(entry.os_id))

                    def _attach_x11_proxy() -> None:
                        nonlocal x11_device_added
                        display_num = display_plan.display_env.get("DISPLAY")
                        if display_num:
                            run_engine_command(engine.device_remove_command(entry.os_id, x11_dev_name))
                            proxy_res = run_engine_command(
                                engine.x11_proxy_device_command(entry.os_id, display_num)
                            )
                            if not proxy_res.ok:
                                raise RuntimeError(f"Display socket attach failed: {proxy_res.message}")
                            x11_device_added = True
                        if freeze_apps:
                            sleep_res = set_host_apps_sleep(True, reclaim_ram=reclaim)
                            if sleep_res.skipped_reason:
                                self._set_status(f"Auto-sleep skipped: {sleep_res.skipped_reason}", 0.94)

                    guest_cmd = engine.guest_desktop_command(
                        entry.os_id,
                        display_plan.display_env,
                        entry.desktop_profile,
                        "infinite",
                    )
                    self._set_status(f"Opening {entry.name} fullscreen...", 0.96)
                    outcome = supervise_display_and_guest(
                        display_plan.launch_argv,
                        guest_cmd,
                        socket_path=display_plan.socket_path,
                        before_guest_start=_attach_x11_proxy,
                    )
                    if outcome.ended_by == "error":
                        outcome_note = f"{entry.name} display failed: {outcome.error}"
                else:
                    self._set_status(f"Creating {quota_gb} GB workspace for {entry.name}...", 0.75)
                    res_create = run_engine_command(engine.create_command(entry, quota_gb))
                    if not res_create.ok and "already exists" not in res_create.message.lower():
                        outcome_note = f"Create failed: {res_create.message}"
                        return
                    if freeze_apps:
                        sleep_res = set_host_apps_sleep(True, reclaim_ram=reclaim)
                        if sleep_res.skipped_reason:
                            self._set_status(f"Auto-sleep skipped: {sleep_res.skipped_reason}", 0.85)
                    self._set_status(f"Launching {entry.name} fullscreen...", 0.95)
                    res_start = run_engine_command(engine.start_command(entry.os_id))
                    if not res_start.ok:
                        outcome_note = f"Start failed: {res_start.message}"
                        return
                    subprocess.run(display_plan.launch_argv, check=False)
            except Exception as exc:  # noqa: BLE001
                outcome_note = f"Launch error: {exc}"
            finally:
                if x11_device_added and isinstance(engine, IncusEngine):
                    run_engine_command(engine.device_remove_command(entry.os_id, x11_dev_name))
                if freeze_apps:
                    set_host_apps_sleep(False)
                self._set_status(outcome_note)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_reset_clicked(self, _btn: Gtk.Button) -> None:
        engine = select_best_engine(self.preferred_engine)
        if not engine.is_available():
            self._set_status("Host engine not installed yet; nothing to reset.")
            return
        res = run_engine_command(engine.reset_command(self.selected_os.os_id))
        self._set_status(
            f"Reset {self.selected_os.name}: {res.message}"
        )

    def _on_delete_clicked(self, _btn: Gtk.Button) -> None:
        engine = select_best_engine(self.preferred_engine)
        if not engine.is_available():
            self._set_status("Host engine not installed yet; nothing to delete.")
            return
        res = run_engine_command(engine.delete_command(self.selected_os.os_id))
        self._set_status(
            f"Delete {self.selected_os.name}: {res.message}"
        )

    def _on_wake_host_clicked(self, _btn: Gtk.Button) -> None:
        res = set_host_apps_sleep(False)
        self._set_status(f"Thawed host slices ({', '.join(res.slices)}).")

    def _on_show_health(self, _btn: object) -> None:
        self.health = probe_host_health()
        missing = ", ".join(self.health.missing_host_tools) or "None (Ready)"
        body = (
            f"Host OS: {self.health.os_name}\n"
            f"Kernel: {self.health.kernel_release}\n"
            f"Display Session: {self.health.session_type}\n"
            f"Free Disk: {self.health.free_disk_gb} GB (25 GB safety floor)\n"
            f"RAM: {self.health.available_ram_gb} GB free / {self.health.total_ram_gb} GB total\n"
            f"Swap: {self.health.swap_total_gb} GB\n"
            f"OverlayFS: {self.health.has_overlay_module} | Binder: {self.health.has_binder_module}\n"
            f"GPU renderD128: {self.health.has_render_node} | KVM: {self.health.has_kvm}\n"
            f"Cgroup freeze: {self.health.has_cgroup_freeze}\n"
            f"Incus: {self.health.has_incus} | systemd-nspawn: {self.health.has_nspawn}\n"
            f"Nested compositor: {self.health.has_nested_compositor or 'None'}\n"
            f"Missing host packages: {missing}"
        )
        dialog = Adw.AlertDialog(heading="Host Readiness Check", body=body)
        dialog.add_response("close", "Close")
        dialog.present(self)


class InfiniteOsApp(Adw.Application):
    """Application entrypoint."""

    def __init__(self) -> None:
        super().__init__(application_id=APP_ID)

    def do_activate(self) -> None:  # noqa: D401
        win = self.props.active_window
        if win is None:
            win = InfiniteOsWindow(self)
        win.present()


def main(argv: list[str] | None = None) -> int:
    """Run the Infinite OS desktop GUI."""
    app = InfiniteOsApp()
    return app.run(sys.argv if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
