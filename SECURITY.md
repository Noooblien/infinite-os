# Security Policy

## Reporting a Vulnerability

Because Infinite OS includes a `polkit`-gated privileged helper (`bin/infiniteosd-helper`) and unpacks upstream rootfs archives, please report security issues responsibly via GitHub Security Advisories on `Noooblien/infinite-os`.

## Hardening Boundaries
* Every OS and instance identifier is validated strictly against `^[a-z0-9][a-z0-9-]{1,48}$`.
* Tarball extraction rejects absolute paths, `..` traversal, unsafe hardlinks, and symlink escapes outside the target rootfs.
* Guest desktops are designed to run as mapped non-root users (`--private-users=pick` / Incus idmap) rather than host root.
* Downloaded rootfs tarballs must match upstream SHA-256 digests before preparation.
