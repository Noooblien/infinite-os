# Infinite OS — Technical Architecture

> **Tagline:** *Goodbye dual boots.*
> **Scope:** Zero-partition, zero-reboot instant OS switcher for Linux desktops (`Ubuntu 24.04.4 LTS` verified baseline).

---

## 1. Core Principles

1. **Zero dual-boot logic:** Never resize partitions, never touch `/boot/efi`, never modify GRUB or UEFI boot entries, and never reboot to switch Linux OSes.
2. **Container-first execution:** Linux guests share the host Linux kernel and use `/dev/dri/renderD128` directly for near-native CPU and GPU performance.
3. **Strict per-OS GB quotas:** Users allocate an explicit storage cap (`8..=250 GB`) while preserving a mandatory `25 GB` host free-space safety floor, rechecked on every start.
4. **Host app Deep Sleep (`cgroups v2`):** Switching to a guest OS freezes `app.slice` to `0%` CPU (keeping `session.slice` and `infiniteos.slice` running so GNOME, Wayland, audio, and Wi-Fi never drop) and thaws cleanly on return.
5. **Reversible & clean:** Every image, quota, snapshot, helper, and rule can be removed cleanly with `scripts/uninstall-host-deps.sh`.

---

## 2. Verified Host Environment (`Ubuntu 24.04.4 LTS`)

| Subsystem | Host Baseline | Design Choice |
| --- | --- | --- |
| **OS & Init** | `Ubuntu 24.04.4 LTS`, `systemd 255` (`unified` cgroups v2) | Isolate switcher in `infiniteos.slice`; freeze `app.slice` only |
| **Kernel** | `7.0.0-44-generic` (`x86_64`) | `overlay.ko.zst` and `binder_linux.ko.zst` available natively |
| **Display & GPU** | `GNOME Wayland` (`gdm3`), `/dev/dri/renderD128` (`Intel Iris Xe`) | Nested fullscreen `labwc` or rootful `Xwayland` window |
| **Virtualization** | `/dev/kvm` active | Optional non-reboot Windows VM slot via `Incus` / `qemu` |
| **AppArmor** | `kernel.apparmor_restrict_unprivileged_userns = 1` | Use `Incus` (`6.0.0`) or `polkit`-gated `systemd-nspawn` |
| **UI Stack** | `Python 3` + `GTK 4.0` + `Libadwaita 1` | Native GNOME prototype (`P0`), portable to Rust/Tauri (`P1+`) |

---

## 3. Dual-Engine Abstraction (`OsEngine`)

Both backends implement the same lifecycle contract (`validate_create`, `validate_start`, `create_command`, `start_command`, `freeze_command`, `reset_command`, `delete_command`):

1. **`IncusEngine` (Primary):**
   - Uses `incus` (`6.0.0-1ubuntu0.3` in Ubuntu `noble` apt) with an `infiniteos-pool` (`btrfs`) storage pool.
   - Built-in SimpleStreams image pulling, per-instance disk quotas (`--device root,size=<N>GiB`), `< 1s` Btrfs snapshot resets (`clean`), `incus pause/start` cgroup freezing, and optional VM support.
2. **`NspawnEngine` (Spike / Fallback):**
   - Uses `bin/infiniteosd-helper` (`polkit`) + `systemd-nspawn --private-users=pick --private-users-ownership=auto` + `OverlayFS` backed by a sparse `quota.ext4.img` (`truncate -s <N>G` + `mkfs.ext4`) and read-only `rootfs.squashfs`.

---

## 4. Nested Fullscreen Display & Resource Handoff

* **Why nested compositors instead of `cage` or raw `TTY`:** `cage` is single-app kiosk mode, whereas `labwc` (nested Wayland) or rootful `Xwayland` (`:42 -fullscreen`) runs full multi-window desktops (like Kali XFCE) inside one host window without exposing GNOME's `$WAYLAND_DISPLAY` socket directly or risking `card1` DRM master black screens.
* **Non-root guest desktop:** `scripts/provision-guest-desktop.sh` creates a normal `infinite` user inside the guest and holds guest kernel/initramfs updates cleanly.
* **Audio, GPU & Network:** Binds `/dev/dri/renderD128`, host PipeWire socket, and shares host networking in v1 (`NetworkManager` compatibility).

---

## 5. Host Sleep (`cgroups v2`) Safety Rules

* Freeze **only `app.slice`** by default (`background.slice` stays unfrozen to avoid stalling GNOME Shell on portals).
* Launch the UI and guest session via `systemd-run --user --scope --slice=infiniteos.slice`; `freezer.py` verifies `/proc/self/cgroup` is outside `app.slice` before writing `1` to `cgroup.freeze`.
* Keep `memory.reclaim` as an **opt-in Max-RAM toggle** (`reclaim_ram=False` default) to keep wake-up instantaneous and minimize SSD swap wear.

---

## 6. Image Security & Integrity

* Every OS identifier must match `^[a-z0-9][a-z0-9-]{1,48}$`.
* Upstream `rootfs.tar.xz` downloads from `images.linuxcontainers.org` are verified against SHA-256 digests before preparation.
* Tar extraction rejects absolute paths, `..` traversal, unsafe hardlinks, and symlink escapes outside the rootfs boundary.

---

## 7. Honest Hardware & Software Boundaries

* **Kali Wi-Fi monitor mode:** Normal network & scanning tools work over shared host Wi-Fi; raw Wi-Fi packet injection requires handing over the adapter or plugging in a separate USB Wi-Fi dongle.
* **Android (`Waydroid`):** Runs directly on the host via `modprobe binder_linux`, not nested inside another Linux container.
* **Windows & Anti-Cheat:** Optional Windows runs via `/dev/kvm` (virtual display on single-GPU laptops); kernel anti-cheat games like `Valorant` (`Riot Vanguard`) block virtual machines and Linux containers.
* **Excluded:** `macOS` (missing `Iris Xe` / `RTX` drivers and Apple hardware license restrictions) and `ARM64` mobile OEM ROMs (`ColorOS`, `HyperOS`, `Nothing OS`).
