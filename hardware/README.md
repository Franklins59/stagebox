# Optional hardware

Stagebox runs on a bare Raspberry Pi 4 or 5 with an SD card. Nothing on this
page is required. It describes the extras the original Stagebox boxes were
built with and how to set them up.

| Part | What for | Needed? |
|---|---|---|
| Raspberry Pi 4 or 5 | runs Stagebox | yes |
| SD card | boot medium | yes, unless you boot from an SSD |
| Argon ONE V5 case (M.2 NVMe version) | case, cooling, room for an SSD | no |
| M.2 NVMe SSD | faster and more durable than an SD card | no |
| OLED module for the Argon ONE V5 | status display and a button | no |

Tested configuration: Raspberry Pi 5 in an Argon ONE V5 case with NVMe SSD
and OLED module, Raspberry Pi OS Lite (64-bit) based on Debian 13
("trixie"), booted from the SSD, installed with
`deploy/install.sh --with-oled`, without Argon's own script.

## OLED status display

The display shows the host name, IP address, the active building and its
device count, system status and the time. It runs as its own service
(`stagebox-oled`), separate from the web interface. Stagebox works the same
with or without it.

### Supported display

- Controller SSD1306, 128 x 64 pixels, I2C
- I2C bus 1, address `0x3C`
- Optional button on GPIO 4, switching to ground

This matches the OLED module that Argon sells for the ONE V5 case; it plugs
onto the first eight pins of the GPIO header. Any other SSD1306 module with
the same data works too:

| Display | Raspberry Pi header |
|---|---|
| VCC | pin 1 (3.3 V) |
| SDA | pin 3 (GPIO 2) |
| SCL | pin 5 (GPIO 3) |
| GND | pin 6 |
| Button (optional) | between pin 7 (GPIO 4) and GND |

### Setup

On a new installation:

```bash
sudo stagebox/deploy/install.sh --with-oled
```

On an existing installation:

```bash
sudo /home/coredev/stagebox/deploy/install.sh --with-oled
```

The option

- installs the packages listed under `apt_oled` in `dependencies.yaml`,
- switches on I2C with `raspi-config`,
- checks whether a display answers at address `0x3C`,
- installs and starts the service `stagebox-oled`.

You only need the option once. Later runs of the installer and all updates
notice the service and keep it up to date.

If the installer reports that I2C is not available yet, reboot the Pi.

### Button

| Press | Action |
|---|---|
| short | next screen |
| 2 to 10 seconds | display on / off |
| longer than 10 seconds | reset the admin PIN to `0000` |

The button needs the Python bindings of libgpiod version 2, which come with
Raspberry Pi OS based on Debian 13 ("trixie"). On older releases the display
works, the button does not.

### Checking

```bash
systemctl status stagebox-oled
journalctl -u stagebox-oled -n 30
i2cdetect -y 1            # the display shows up as 3c
```

Show every screen once and exit (stop the service first, otherwise both
write to the display):

```bash
sudo systemctl stop stagebox-oled
sudo python3 /home/coredev/stagebox/hardware/oled/stagebox-oled.py --test
sudo systemctl start stagebox-oled
```

### Your own screens

The screens are defined in `hardware/oled/screens.yaml`. Do not edit that
file in place: the update function refuses to run when files of the
repository were changed. Work on a copy instead:

```bash
sudo mkdir -p /etc/stagebox
sudo cp /home/coredev/stagebox/hardware/oled/screens.yaml /etc/stagebox/oled-screens.yaml
sudo systemctl edit stagebox-oled
```

Enter:

```ini
[Service]
ExecStart=
ExecStart=/usr/bin/python3 /home/coredev/stagebox/hardware/oled/stagebox-oled.py -c /etc/stagebox/oled-screens.yaml
```

Then `sudo systemctl restart stagebox-oled`.

### Removing

```bash
sudo systemctl disable --now stagebox-oled
sudo rm /etc/systemd/system/stagebox-oled.service
sudo systemctl daemon-reload
```

## Argon ONE V5 case

- **Fan:** controlled by Raspberry Pi OS itself. Nothing to install.
- **Front USB ports and audio jacks:** need one line at the end of
  `/boot/firmware/config.txt`, followed by a reboot:

  ```
  dtoverlay=dwc2,dr_mode=host
  ```

- **Argon's own script** (`argon1v5.sh`, see the
  [Argon ONE V5 guide](https://wiki.argon40.com/en/AssemblyGuides/V5/ArgonONEV5))
  is not needed for Stagebox. It sets the line above and installs Argon's
  own daemon, which can drive the OLED module as well. Two programs writing
  to one display do not go together: if the display flickers or alternates
  between two layouts, switch the OLED off in `argon-config` or remove the
  Argon script.

The installer does not change `config.txt` for the case.

## Booting from an NVMe SSD

Stagebox has no special handling for the boot medium. Write Raspberry Pi OS
Lite (64-bit) to the SSD with Raspberry Pi Imager, using a USB adapter or a
running system on an SD card, then install Stagebox as usual.

In the tested configuration (see above) the Pi started from the freshly
written SSD without any change to `config.txt`.

The boot order is stored in the bootloader of the Raspberry Pi, not on the
SSD. If your Pi does not start from the SSD:

- Remove the SD card, or put the SSD first in the boot order with
  `sudo raspi-config` (Advanced Options, Boot Order) or with
  `sudo rpi-eeprom-config --edit` and `BOOT_ORDER=0xf416`.
- Adapters that do not follow the HAT+ specification may also need
  `PCIE_PROBE=1` in the bootloader configuration.
- `dtparam=pciex1` in `/boot/firmware/config.txt` enables the PCIe connector
  for a system that was started from another medium.

See the Raspberry Pi documentation for details.
