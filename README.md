# Stagebox

Bulk provisioning and configuration for Shelly Gen2+ devices, from a web
interface on a Raspberry Pi. No cloud, no SSH, no command line.

Stagebox takes Shelly devices from factory state to fully configured in four
stages.

> **Status:** hobby project, provided as is. There is no support and no
> warranty. Read the [security notes](#security-notes) before you install it.

> **Not affiliated with Shelly.** "Shelly" is a trademark of its respective
> owner. This project is independent and is not endorsed by the manufacturer.

---

## The four stages

| Stage | What happens |
|---|---|
| **1 – Onboard** | Stagebox finds Shellys that are still in access-point mode, connects to each one over Wi-Fi and hands over your Wi-Fi credentials. |
| **2 – Adopt** | Devices are found on the network and get a static IP from a pool you define. The MAC address is the key, so a device keeps its address. |
| **3 – Update and name** | Firmware is updated and each device gets a name, room and location. |
| **4 – Configure** | A YAML profile per device type sets inputs, outputs, scripts, KVS values and webhooks. |

| ![Dashboard](docs/images/dashboard.png) | ![Stage 1](docs/images/stage1-discovery.png) |
|:--:|:--:|
| Device list of a building | Stage 1 – onboarding from AP mode |

| ![Schedules](docs/images/schedules.png) | ![Scripts](docs/images/script-pool.png) |
|:--:|:--:|
| Schedules | Script pool |

## Features

- Four-stage provisioning with progress display, for one device or many
- Several buildings (projects) on one box, each with its own Wi-Fi, IP pool and profiles
- Device profiles for common models (1PM, 2PM, 4PM, Dimmer, i4, PM, Dual Cover)
- Script pool, KVS editor, webhooks with a URL builder, schedules
- Firmware updates for all devices of a building
- Snapshots, audit against a snapshot, PDF/Excel reports with QR codes
- Replace a defective device and keep its configuration
- Scout: scan an existing installation, identify all Shellys, find a free IP range
- Health check, Wi-Fi scan, switch Shelly Pro devices to Ethernet
- Label export (CSV) for label printers
- Export/import of buildings, backup to a USB stick
- Web UI in English, German, French, Italian and Dutch
- Runs entirely in your local network

## Hardware

Stagebox needs two network interfaces: Ethernet for your LAN and a free Wi-Fi
interface that it uses to reach Shellys in access-point mode.

- Raspberry Pi 4 or 5
- Raspberry Pi OS Lite (64-bit) on an SD card or any other boot medium
- Ethernet connection to your network

That is all. A case, an SSD and a display are optional. The original boxes
use an Argon ONE V5 case with an NVMe SSD and an OLED status display; see
[hardware/README.md](hardware/README.md).

## Installation

Stagebox is installed on top of a plain Raspberry Pi OS. The detailed
step-by-step instructions, including the settings in Raspberry Pi Imager,
are in [docs/INSTALL.md](docs/INSTALL.md). In short:

1. Write Raspberry Pi OS Lite (64-bit) to the SD card with Raspberry Pi
   Imager. Set a user, your country and enable SSH. Do **not** enter a Wi-Fi
   network: Stagebox needs the Wi-Fi interface for itself.
2. Connect the Pi to your network by cable and log in over SSH.
3. Run:

```bash
sudo apt update && sudo apt install -y git
git clone https://github.com/Franklins59/stagebox.git
sudo stagebox/deploy/install.sh
```

With the OLED status display, use this as the last line instead:

```bash
sudo stagebox/deploy/install.sh --with-oled
```

The installer

- installs the packages listed in `dependencies.yaml`,
- creates the user `coredev` and copies the repository to
  `/home/coredev/stagebox` (the paths are fixed),
- installs the services `stagebox` and `wlan0-up`,
- allows `coredev` to control NetworkManager and to run commands as root,
- with `--with-oled`: switches on I2C and installs the service
  `stagebox-oled`.

It can be run again at any time and does not touch your buildings or
settings. `sudo stagebox/deploy/install.sh --help` lists the options, among
them `--dry-run` and `--hostname`.

Stagebox is developed and tested on Raspberry Pi OS based on Debian 13
("trixie").

## Updating

In the web interface: log in to the admin area and choose **Stagebox
Update**. From the command line:

```bash
sudo /home/coredev/stagebox/deploy/update.sh
```

Both do the same: pull the latest version with git, refresh packages and
system files, restart the service. Your buildings and settings are not
changed.

An update is offered when the `VERSION` file on the `main` branch of this
repository is newer than the installed one. To see this, the start page asks
GitHub at most once a day (a plain `git fetch`).

## First steps

1. Open `http://<ip-of-your-pi>:5000` in a browser.
2. Log in to the admin area. The factory PIN is `0000`. Change it right away.
3. Create a building and enter its Wi-Fi credentials and IP pool.
4. Power up your Shellys and start Stage 1.

Shelly firmware 2.0 and newer keeps the open access point available for
15 minutes after power-up. A device that was not onboarded in time opens it
again after a power cycle.

## Security notes

Stagebox is built for a trusted local network. Do not expose it to the
internet.

- The web interface has no TLS and runs on Flask's built-in server.
- The admin area is protected by a PIN only. Change the factory PIN.
- The service user may run any command as root without a password. Stagebox
  needs this for network setup, system updates, USB backups and reboot.
- Wi-Fi passwords are stored in plain text in each building's
  `secrets.yaml`. Exported building backups contain them too.

Forgot the PIN? Delete `data/admin.yaml` and restart the service. The factory
PIN is active again.

## Network connections

Stagebox has no telemetry, no licence check and no account. Once installed,
it works without an internet connection. It contacts the internet only for
the following functions:

| When | Where | What for |
|---|---|---|
| Start page, at most once a day, and **Stagebox Update** in the admin area | github.com (this repository) | `git fetch` to see whether a newer version exists |
| Script pool, when you choose the source "GitHub" | raw.githubusercontent.com (`ALLTERCO/shelly-script-examples`) | list and download Shelly's example scripts |
| **System Updates** in the admin area | the package sources of your operating system | `apt` |
| `scripts/update_oui.py`, run by hand | standards-oui.ieee.org | refresh the vendor list used by Scout |

Nothing about your installation is transmitted beyond what such a request
reveals by itself (your IP address). The web interface loads no fonts,
scripts or images from the internet.

Everything else stays in your local network: Stagebox talks to your Shellys
directly. The Shellys themselves contact Shelly's servers when they check
for or install firmware, and they use the Shelly cloud if it is enabled in
their configuration.

## Documentation

- User manual: [docs/manual/](docs/manual/) (DE, EN, FR, IT, NL)
- Runbooks for the command-line tools: [docs/runbooks/](docs/runbooks/)

## License

[MIT](LICENSE)

The "Shelly Library" source in the script pool downloads examples from
[ALLTERCO/shelly-script-examples](https://github.com/ALLTERCO/shelly-script-examples)
at runtime. They are not part of this repository and have their own license.
Scout uses the public IEEE OUI registry for vendor lookup.
