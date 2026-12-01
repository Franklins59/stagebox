# Changelog

## 2.0.0

First public release.

- One edition. Everything that used to be split between two editions is
  included.
- MIT license.
- Installation with `deploy/install.sh` on a plain Raspberry Pi OS Lite
  (64-bit), Raspberry Pi 4 or 5, SD card or any other boot medium.
- Updates come from the git repository: **Stagebox Update** in the admin area
  or `deploy/update.sh`. The former update server is gone.
- No telemetry.
- The fixed recovery PIN is gone. To reset the PIN, delete `data/admin.yaml`.
- The admin PIN is now checked on the server for building export and import,
  rename, delete, building settings and updates.
- Repository layout: `deploy/` (installer, services), `hardware/oled/`
  (optional OLED display), `scripts/building_scripts/`.
- Optional OLED status display: `deploy/install.sh --with-oled`. Notes on
  the Argon ONE V5 case and NVMe boot are in `hardware/README.md`.
