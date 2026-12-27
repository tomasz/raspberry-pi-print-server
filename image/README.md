# Flashing the GitHub Actions image

Every push builds an ARM64 Raspberry Pi OS Lite image. The public image uses wired DHCP and has no SSH key. **Supply your own user-data before first boot** so you can log in.

1. Open [Raspberry Pi image builds](https://github.com/tomasz/raspberry-pi-print-server/actions/workflows/image.yml) and select the successful run for the commit you trust.
2. Download the `printsrv-<commit>` artifact within seven days and unzip it. From the extracted directory, run `shasum -a 256 -c printsrv.img.xz.sha256`.
3. In Raspberry Pi Imager, choose **Use custom** and select `printsrv.img.xz`. Skip OS customisation and write the card.
4. Reinsert the card and replace `user-data` on the **bootfs** partition with your local `bootstrap/user-data` containing your SSH public key. If needed, also replace `network-config` with your own network settings.
5. Eject the card, insert it into the Pi and follow the [first boot instructions](../README.md#1-build-and-flash-the-image).

For an image with your settings already included, run `make image` locally.
