# Infinite OS

**Goodbye dual boots.**

Infinite OS is an open-source Linux desktop switcher that lets you download, quota-cap, launch, freeze, and reset dozens of Linux operating systems right on your running Ubuntu desktop with **zero disk partitioning**, **zero dual-boot menus**, and **zero reboots**.

## Why Infinite OS

* **Zero dual-boot logic:** Never shrink partitions, never edit GRUB or `/boot/efi`, and never restart your laptop to switch between Linux environments.
* **Near-native hardware speed:** Guest Linux OSes (Kali, Arch, Fedora, Debian, Mint, CachyOS, openSUSE, Alpine, NixOS, Void) share your live host Linux kernel and use your real GPU render node (`/dev/dri/renderD128`) directly.
* **Strict per-OS GB quotas:** Pick an exact storage limit (`8 GB` to `250 GB` while enforcing a `25 GB` host safety floor) backed by Incus `btrfs` pool quotas or sparse `ext4` OverlayFS loops.
* **Host app Deep Sleep (`cgroups v2`):** Switching to a guest OS automatically freezes `app.slice` to `0%` CPU (with optional RAM reclaim to swap) and thaws everything cleanly when you return to your original OS.
* **One-click clean reset:** Throw away broken experiments or test workspaces in under a second by restoring the clean snapshot or resetting the writable overlay layer.

## Architecture

```mermaid
flowchart TB
    UI["GTK4 + Libadwaita App (infiniteos.slice)"] --> Catalog["LXC SimpleStreams Catalog + SHA-256 Verify"]
    UI --> Freezer["cgroups v2 Host Sleep (app.slice freeze/thaw)"]
    UI --> Engine["Engine Interface (IncusEngine / NspawnEngine)"]
    Engine --> Storage["Per-OS GB Quota + Clean Snapshot Layer"]
    Engine --> Display["Nested Fullscreen Wayland (labwc / Xwayland) + renderD128 GPU"]
```

For full technical details, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Supported Operating Systems

| Category | Examples | Mode |
| --- | --- | --- |
| **Security** | Kali Linux, Parrot OS | Native container (`renderD128` GPU) |
| **Rolling** | Arch Linux, CachyOS, openSUSE Tumbleweed, Void | Native container (`renderD128` GPU) |
| **Desktop** | Fedora, Debian, Linux Mint, Ubuntu | Native container (`renderD128` GPU) |
| **Lightweight / Dev** | Alpine Linux, NixOS | Native container (`renderD128` GPU) |
| **Android (Host)** | LineageOS x86_64 (`Waydroid` + `binder_linux`) | Host LXC container |
| **Windows (Optional)** | Windows 10 / 11 (`/dev/kvm` slot) | Non-reboot VM fallback (virtual display) |

**Honest hardware boundaries:**
* **Kernel anti-cheat games (e.g., Valorant):** Do not run inside Linux containers or KVM virtual machines.
* **macOS & ARM64 phone ROMs:** Excluded (no Intel Iris Xe / NVIDIA RTX macOS drivers, Apple hardware license limits, and ARM64-only mobile ROM binaries).

## Quickstart (Ubuntu 24.04+)

1. Clone the repository:
   ```bash
   git clone https://github.com/Noooblien/infinite-os.git
   cd infinite-os
   ```
2. Run the one-time host setup (installs `incus`, `btrfs-progs`, `labwc`, `xwayland`, `systemd-container`, `squashfs-tools`, polkit policy, and desktop entry):
   ```bash
   sudo ./scripts/install-host-deps.sh
   ```
3. Log out and back in once (for `incus-admin` group membership), then launch:
   ```bash
   infiniteos-app
   ```

## Clean Uninstall

Remove all Infinite OS containers, quotas, helpers, polkit policies, and `/var/lib/infinite-os` cleanly with:
```bash
sudo ./scripts/uninstall-host-deps.sh
```

## Contributing & Security

* Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.
* Read [SECURITY.md](SECURITY.md) for reporting vulnerabilities in the privileged helper or image verification pipeline.
