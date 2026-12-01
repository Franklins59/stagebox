# Installing Stagebox

Step-by-step instructions for a Raspberry Pi 4 or 5, from an empty SD card
to the running web interface. The short version is in the
[README](../README.md#installation).

Stagebox is installed on top of a plain Raspberry Pi OS. There is no
ready-made image.

## What you need

- Raspberry Pi 4 or 5 with power supply
- SD card, at least 8 GB, 16 GB or more recommended (Class 10 / A1 from a
  known brand; no-name cards cause trouble)
- SD card reader
- Network cable to your router or switch
- A computer with [Raspberry Pi Imager](https://www.raspberrypi.com/software/)
  (Windows, macOS or Linux)

Optional: a case, an SSD and an OLED status display, see
[hardware/README.md](../hardware/README.md).

## Step 1: Write Raspberry Pi OS to the card

Insert the SD card into your computer and start Raspberry Pi Imager. It
leads you through these steps:

1. **Device:** Raspberry Pi 4 or Raspberry Pi 5.
2. **Operating system:** Raspberry Pi OS Lite (64-bit). It is listed under
   "Raspberry Pi OS (other)". The desktop version works too but is not needed.
3. **Storage:** your SD card. Check twice, everything on it is erased.
4. **Customisation:** set the following.

| Setting | Value |
|---|---|
| Hostname | a name of your choice, for example `stagebox` |
| Localisation | your country and time zone. This also sets the Wi-Fi country, which Stagebox needs. |
| User | a user name and password of your choice |
| Wi-Fi | **leave empty.** Stagebox needs the Wi-Fi interface for itself. |
| Remote access | enable SSH |
| Raspberry Pi Connect | not needed |

5. **Write** and wait until Imager has finished and verified the card.

Older versions of Raspberry Pi Imager offer the same settings in a dialog
called "OS customisation" that appears after you click "Next".

Stagebox is developed and tested on Raspberry Pi OS based on Debian 13
("trixie").

## Step 2: First start

1. Insert the SD card into the Raspberry Pi.
2. Connect the network cable.
3. Connect power.

The first start takes a few minutes: the system expands the card and applies
your settings.

Then find the Pi in your network. Either look for the hostname in the device
list of your router, or use the name directly:

```bash
ssh <user>@<hostname>.local
```

Use the user name, password and hostname from step 1.

## Step 3: Install Stagebox

Run these commands on the Pi.

**Without display:**

```bash
sudo apt update && sudo apt install -y git
git clone https://github.com/Franklins59/stagebox.git
sudo stagebox/deploy/install.sh
```

**With the OLED status display** (for example in an Argon ONE V5 case):

```bash
sudo apt update && sudo apt install -y git
git clone https://github.com/Franklins59/stagebox.git
sudo stagebox/deploy/install.sh --with-oled
```

The installer shows what it is going to do and asks for confirmation. It
takes a few minutes. At the end it prints the address of the web interface.

Useful options:

| Option | Effect |
|---|---|
| `--dry-run` | show what would be done, change nothing |
| `--hostname` | set the hostname to `stagebox-` plus the last six digits of the MAC address |
| `--with-oled` | also set up the OLED display; can be added later by running the installer again |
| `--yes` | do not ask for confirmation |

Stagebox always runs as the user `coredev` in `/home/coredev/stagebox`. The
installer creates this user if it does not exist. If you log in as a
different user, the installer copies the repository there, and the folder you
cloned is no longer needed.

## Step 4: Open the web interface

1. Open `http://<ip-of-your-pi>:5000` in a browser.
2. Log in to the admin area. The factory PIN is `0000`. Change it right away.
3. Create a building and enter its Wi-Fi credentials and IP pool.

The manual is available in the web interface.

## Questions

### The web interface is not reachable

- Wait a minute after the installer has finished or after a restart.
- Check the service: `systemctl status stagebox` and
  `journalctl -u stagebox -n 50`.
- Check that you use port 5000 and `http://`, not `https://`.

### The installer warns that no Wi-Fi country is set

Set it and reboot:

```bash
sudo raspi-config nonint do_wifi_country CH   # your country code
sudo reboot
```

### The installer warns that the Pi reaches the network over Wi-Fi

Stage 1 takes over the Wi-Fi interface and would cut that connection.
Connect the Pi by cable and remove the Wi-Fi connection.

### The OLED display stays dark

See "Checking" in [hardware/README.md](../hardware/README.md#checking).

### Can I boot from an SSD instead of an SD card?

Yes. Write Raspberry Pi OS to the SSD the same way and install Stagebox as
described here. See
[hardware/README.md](../hardware/README.md#booting-from-an-nvme-ssd).

### How do I get updates?

In the web interface under **Stagebox Update** in the admin area, or with
`sudo /home/coredev/stagebox/deploy/update.sh`. See the
[README](../README.md#updating).

### Can I install Stagebox on several Raspberry Pis?

Yes. Every installation is independent. Two Stageboxes in the same network
must not use overlapping IP pools.
