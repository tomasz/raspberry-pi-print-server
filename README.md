# raspberry-pi-print-server

Declarative AirPrint print server for a USB-connected HP LaserJet Pro P1102w on a Raspberry Pi 3B+ powered over Ethernet (PoE).

- **Bootstrap (cloud-init):** hostname, user, SSH key, wired network. Applied once on first boot.
- **Configuration (Ansible):** CUPS + Avahi (AirPrint), open-source `foo2zjs` driver, LAN-only firewall, SSH hardening, automatic security updates, hardware watchdog, persistent logs. Idempotent; re-run anytime.

## Hardware

- Raspberry Pi 3B+ with the official **Raspberry Pi PoE+ HAT** (fits the 40-pin header and the 4-pin PoE header).
- An **802.3af/at** PoE injector or PoE switch port. Not passive PoE.
- One Ethernet cable from the injector to the Pi; no USB power supply (never both).
- microSD card, 16 GB or larger, and the printer's USB cable.

Wi-Fi and Bluetooth are switched off; the PoE+ HAT fan only spins up above 65 °C.

## Prerequisites (on your Mac)

```bash
brew install ansible             # only for `make apply` later; not needed to build the image
ssh-keygen -t ed25519            # skip if ~/.ssh/id_ed25519.pub exists
```

Fill in the two bootstrap files and commit them: they hold only your SSH public key and a DHCP setting, and with them in git this repository is everything needed to rebuild the Pi. (Add them to `.gitignore` instead if you intend to publish this repository as a template.)

```bash
cp bootstrap/user-data.example bootstrap/user-data              # paste your key: cat ~/.ssh/id_ed25519.pub
cp bootstrap/network-config.example bootstrap/network-config    # wired DHCP; edit only for a static IP
```

The user in `bootstrap/user-data` must match `admin_user` in `ansible/group_vars/all.yml`; `make image` refuses to build otherwise, because sshd will only admit that user.

## 1. Build and flash the image

```bash
make image    # ~5 min; needs Docker. Native on Apple Silicon; on x86 first run:
              #   docker run --privileged --rm tonistiigi/binfmt --install arm64
```

1. Raspberry Pi Imager → Device **Raspberry Pi 3** → OS **Use custom** → `build/printsrv.img` → your SD card.
2. When asked about OS customisation, choose **No**. Your settings are already in the image.
3. Insert into the Pi, plug in the printer, connect the PoE cable.
4. `make forget` so your Mac accepts the Pi's new SSH host key (needed after every reflash).

First boot configures everything by itself (a few minutes). If the printer is off or unplugged, it retries every 5 minutes and also as soon as the printer is plugged in. Check progress with `ssh printsrv.local journalctl -fu printsrv-firstboot`.

`build/printsrv.img` contains your SSH public key and settings, no secrets.

`PIOS_URL` in the Makefile selects the Raspberry Pi OS release. The default follows the newest release; set it to a dated release URL (pattern in the Makefile) to make every build identical, and bump it deliberately.

<details>
<summary>Without the image (stock Raspberry Pi OS)</summary>

1. Raspberry Pi Imager → **Raspberry Pi OS Lite (64-bit)** (Trixie), OS customisation **No**.
2. Copy `bootstrap/user-data` and `bootstrap/network-config` onto the card's `bootfs` volume, replacing the ones there.
3. Boot the Pi, wait 2–5 minutes, then `make deps` (once) and `make apply`. The first run reboots the Pi once to apply the boot configuration.

</details>

## 2. Change settings later

```bash
make deps     # first checkout and after a vendored collection update
make ping     # SSH reachable?
make plan     # dry run, shows diffs
make apply    # configure everything
```

Edit `ansible/group_vars/all.yml` (LAN range, printer name, driver, print defaults) and `make apply` again for any change. `make apply` does not upgrade packages; unattended-upgrades does that nightly. `make upgrade` upgrades everything right now.

### Ansible collections

`make deps` verifies the checksums in [ansible/vendor](ansible/vendor/) and uses `ansible-galaxy collection install --offline` to install both bundled collections into `ansible/.ansible/collections/`. Run it once after switching to this version, even if you have the collections installed globally. Use Ansible Core 2.19 or newer.

The Mac, CI, ARM64 tests and Pi image build all use the same archives. First boot uses the copies installed in the image. No collection downloads are required. Building an image still requires internet access for Raspberry Pi OS and Debian packages.

### P1102w settings

Edit [ansible/group_vars/all.yml](ansible/group_vars/all.yml), run `make plan`, then `make apply`. The playbook installs `python3-cups` on the Pi. Use the full apply on an existing Pi before running the queue tag by itself.

The queue matches both `P1102w` and the USB spelling `P%201102w`. If two printers match, set `printer_serial` to the serial in `lpinfo -v`. The driver must be the P1102w Foomatic `foo2zjs-z2` model with `-z2 -P -L0`. The playbook checks the installed driver's choices, prepares a private copy of its PPD and reads back the live queue after changes.

| Setting | Default | What it controls |
| --- | --- | --- |
| `printer_options.PageSize` | `A4` | Default sheet. Examples include A5, A6, Letter, Legal and EnvDL. Load matching stock. |
| `printer_options.MediaType` | `Standard` | Paper handling. Use `Labels` for compatible adhesive media or `Envelope` for envelopes. |
| `printer_options.InputSlot` | `Auto` | Driver feed selection. The printer has a main tray and a priority slot. |
| `printer_options.Density` | `Density5` | Darkness from `Density1` to `Density5`. The earlier direct USB jobs used `Density3`. |
| `printer_options.Quality` | `normal` | `draft` enables toner saving. AirPrint receives a 600 dpi capability. The encoder uses 1200 × 600 monochrome dots with two horizontal samples per pixel. |
| `printer_margins_mm` | 4.1 on each edge | Set `left`, `bottom`, `right` and `top` independently in millimetres. This changes the advertised printable area. |
| `printer_scaling` | `auto` | CUPS scaling policy. Choose `none` for actual size, `fit` to fit the complete page, `auto-fit` for conditional scaling or `fill` to fill the area with possible cropping. |

**Margins and labels.** The A4 encoder removes 192 horizontal and 96 vertical dots per edge, about 4.06 mm. The minimum configured margin is 4.1 mm. For an existing PDF that must stay inside larger margins, select `fit`. Matching-size PDFs can retain their original positions under `auto` or `none`. For barcodes that must remain at 100%, place all ink inside the printable area in the source PDF and choose `none`. The generic `page-left` and `page-top` options alone had no effect on a fixed-layout PDF in the test. A client can override queue defaults or lay out a page before transmission.

Use `ssh printsrv.local lpoptions -p LaserJet -l` to see driver choices. iOS and macOS expose a subset. AirPrint clients can cache capabilities, so rediscover the printer after changing defaults. The [HP specifications](https://support.hp.com/ca-en/product/product-specs/hp/5149432) give the priority slot range of 76 × 127 to 216 × 356 mm. Use the priority slot for small media. The upstream driver selects thick stock for custom dimensions. Prefer a named paper size where possible. The queue corrects duplicate size definitions in the packaged driver so CUPS can distinguish Legal from 13-inch fanfold, JIS B5 from ISO B5, and single from double postcards.

Jam recovery is disabled by the driver. Auto-Off is a device setting outside CUPS.

## 3. Use it

- **iPhone/iPad** — Share → Print → select the HP LaserJet advertised by `printsrv`.
- **Mac** — System Settings → Printers & Scanners → Add → select the HP LaserJet → Use AirPrint. The direct commands below also work without adding a Mac queue.
- **Windows** — Add printer by address `http://printsrv.local:631/printers/LaserJet` with the Microsoft IPP Class Driver.
- **Queue status** — [CUPS on printsrv](http://printsrv.local:631).

### Per-job overrides

For the stock hostname and queue, run one of these commands. Each sends a real job.

```bash
lp -h printsrv.local -d LaserJet -o media=A4 -o print-scaling=none label.pdf
lp -h printsrv.local -d LaserJet -o media=A5 -o print-scaling=fit document.pdf
lp -h printsrv.local -d LaserJet -n 2 -o Density=Density3 -o Quality=draft document.pdf
```

See the [CUPS printing options](https://openprinting.github.io/cups/doc/options.html) for page ranges, orientation, scaling and copy controls.

### Check margins and scaling on paper

Load plain A4 paper and run `make calibrate` from the repository on your Mac. It sends one single-sided copy of the [calibration PDF](tests/HP-P1102w-A4-calibration.pdf) at actual size to the Pi's AirPrint queue over IPP. No local printer setup or SSH access is needed.

The target reads the host and queue from the Ansible configuration. To override them, use `make calibrate HOST=192.168.1.60 QUEUE=LaserJet` with your Pi's address and queue name.

Lay the sheet flat and measure to the centre of each line. The frame should be 10 mm from each edge and the square should measure 100 × 100 mm. Check for five bars at each edge, starting 4.5 mm from the edge. The command leaves the queue defaults unchanged.

### Manual double-sided printing

The P1102w has **manual duplex only**. AirPrint correctly offers one-sided output. The two targets below send separate simplex jobs and never send the second pass automatically. Use a portrait PDF with numbered pages and ordinary paper to check your refeed orientation first.

1. Run `make fronts PDF="/path/to/document.pdf"`. For four pages this prints 1, 3.
2. Wait until printing finishes. For an odd page count, set aside the last unpaired sheet. Reload the remaining sheets with the blank side facing the print side of the feed. The front for page 3 should feed first for the default reverse order. Keep other jobs out of the tray during this step.
3. Run `make backs PDF="/path/to/document.pdf"`. The default prints 4, 2. If the front for page 1 feeds first, use `BACK_ORDER=normal` for 2, 4. Add `BINDING=short` to rotate the backs 180° for short-edge binding. `BINDING=long` keeps the original orientation.
4. Check the first sheet before a large run. A manual flip and the order in which the printer picks up the stack determine the final pairing.

### Verify without using paper

Every push runs `make test` on a native ARM64 GitHub Actions runner alongside the separate lint workflow. The [AirPrint integration runs](https://github.com/tomasz/raspberry-pi-print-server/actions/workflows/integration.yml) show the decoded measurements for each print job.

- `make check` sends a read-only IPP request to the configured host. It checks PDF and Apple Raster support, 600 dpi, one-sided output, standard media and fit support. Use `make check HOST=192.168.1.60` with the actual address if local DNS is unavailable. The same `HOST` and `QUEUE` overrides work for both manual passes.
- `make test` runs a disposable Debian Trixie ARM64 container using Docker, with internet access for package downloads. It starts real CUPS and Avahi, applies the queue tasks and substitutes a capture backend for USB. It uses no printer, host mount, published port or privileged mode. Run it on ARM64 or with Docker ARM64 emulation enabled.
- The suite decodes the captured ZjStream with `zjsdecode` and measures test marks against the direct USB pipeline. It checks discovery, IPP, PDF, Apple Raster, sizes, media, scaling, margins, copies, toner controls, both manual passes, invalid configuration, recovery and repeat application. It cannot verify physical paper feed, toner, USB transport, the Pi firewall or discovery on your home LAN.

## 4. When something is wrong

Work down the list. Run `make help` for all targets. Administrative commands require SSH access.

| Command         | What it does                                                                 |
|-----------------|------------------------------------------------------------------------------|
| `make status`   | Queue state, pending jobs, services, firewall, CPU temperature, uptime.       |
| `make logs`     | Last 100 lines from CUPS, first boot and automatic updates.                   |
| `make unjam`    | Cancels every job and re-enables the queue. Use after clearing a paper jam if the job that jammed should not be reprinted. |
| `make testpage` | Prints the CUPS test page.                                                    |
| `make usb-cycle`| Power-cycles the Pi's USB ports to reset the printer's USB link. **Test this once while standing next to the Pi:** on the 3B+ the Ethernet port shares the same USB hub chip, so confirm the network link survives before relying on it remotely. |
| `make reboot`   | Reboots the Pi and waits for it to come back.                                 |

What the Pi already does on its own:

- **A failed print job retries instead of pausing the queue.** CUPS's default would disable the queue after one USB hiccup and show "Printer paused" on every device until someone intervened. Here a job retries every minute, up to ten times, then only that job is aborted.
- **A hung kernel reboots itself** via the hardware watchdog within about 15 seconds.
- **Security updates install nightly.** The Pi reboots at 04:00 only when a kernel or libc update requires it; `make logs` shows when that happened.
- **Logs survive reboots**, capped at 64 MB so they can never fill the card.

Beyond software:

1. **Paper jam:** clear it. The queue resumes on its own; `make unjam` if the jammed job should be discarded.
2. **Printer unresponsive:** `make usb-cycle`. If that does not help, the printer needs a mains power cycle. A smart plug (Shelly, Tasmota) makes that possible remotely and can also schedule the printer off overnight, which this driver cannot do.
3. **Pi unreachable:** with a managed PoE switch, toggle the port to power-cycle the Pi from anywhere. Otherwise unplug and replug the Ethernet cable.
4. **Starting over:** `make image`, flash, `make forget`. Everything the Pi needs is in this repository and your two bootstrap files.

If your Mac is not at hand, the Pi carries a copy of the playbook from the image build: `ssh printsrv.local sudo ansible-playbook /opt/printsrv/ansible/site.yml -i printsrv, -c local`. It reflects the repository as of the last `make image`, not later `make apply` runs.

## Router

- Give the Pi a **DHCP reservation**.
- No port forwarding and UPnP off. The Pi needs **outbound** internet for security updates; don't block it the way you would the printer.
