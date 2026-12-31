# Contributing to Infinite OS

Thank you for helping build **Infinite OS** (*Goodbye dual boots.*).

## Scope Rules
1. **No dual-boot or partition-shrinking logic:** Keep all guest OS storage strictly inside `/var/lib/infinite-os` or Incus storage pools. Never touch host partitions or UEFI/GRUB bootloaders.
2. **Safety first:** All storage operations must enforce the `25 GB` host free-space buffer and validate OS identifiers against `^[a-z0-9][a-z0-9-]{1,48}$`.
3. **Never freeze the switcher:** Any launcher path must isolate the UI and guest session inside `infiniteos.slice`, never inside `app.slice`.

## Development Setup

Run tests locally without modifying host state:
```bash
python3 -m unittest discover -s tests -v
bash -n bin/infiniteos-app scripts/*.sh
```
