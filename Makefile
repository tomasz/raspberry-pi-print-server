ANSIBLE_DIR := ansible
HOST        ?= $(shell awk '$$1 == "ansible_host:" {print $$2}' $(ANSIBLE_DIR)/inventory.yml)
QUEUE       ?= $(shell awk '$$1 == "printer_name:" {print $$2}' $(ANSIBLE_DIR)/group_vars/all.yml)
BACK_ORDER  ?= reverse
BINDING     ?= long
# Base image. Release URLs are immutable, so a dated URL pins the build; `_latest` floats.
# Pattern: https://downloads.raspberrypi.com/raspios_lite_arm64/images/raspios_lite_arm64-<DATE>/<DATE>-raspios-trixie-arm64-lite.img.xz
PIOS_URL    ?= https://downloads.raspberrypi.com/raspios_lite_arm64_latest
# Build container. Pin by digest for a fully reproducible build, e.g. BUILD_IMAGE=debian@sha256:...
BUILD_IMAGE ?= debian:trixie

.PHONY: help deps ping plan apply upgrade status logs unjam testpage usb-cycle reboot forget image lint check calibrate test fronts backs

help:   ## List targets
	@awk -F':.*## ' '/^[a-z-]+:.*## / {printf "  make %-10s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# ---------- Configure ----------
deps:   ## Verify and install the vendored Ansible collections offline
	cd $(ANSIBLE_DIR) && $(if $(shell command -v sha256sum),sha256sum,shasum -a 256) -c vendor/SHA256SUMS
	cd $(ANSIBLE_DIR) && ansible-galaxy collection install --offline -r requirements.yml

ping:   ## Check SSH connectivity to the Pi
	cd $(ANSIBLE_DIR) && ansible printsrv -m ping

plan:   ## Dry run: show what would change
	cd $(ANSIBLE_DIR) && ansible-playbook site.yml --check --diff

apply:  ## Converge the Pi to the declared state
	cd $(ANSIBLE_DIR) && ansible-playbook site.yml --diff

upgrade: ## Upgrade all packages now (unattended-upgrades does this nightly anyway)
	cd $(ANSIBLE_DIR) && ansible-playbook site.yml --tags upgrade --diff

# ---------- Print from a CUPS client, no local queue ----------
check:  ## Check the live AirPrint queue without printing
	ipptool -T 10 -t "ipp://$(HOST)/printers/$(QUEUE)" tests/airprint.test

calibrate: tests/HP-P1102w-A4-calibration.pdf  ## Print one A4 margin and scale check through AirPrint at actual size
	lp -h "$(HOST)" -d "$(QUEUE)" -n 1 -t "P1102w A4 calibration" \
	  -o media=A4 -o sides=one-sided -o print-scaling=none -- "$<"

# Require separate invocations so that no backs are sent before the paper is reloaded.
fronts: ## Print odd pages for manual duplex (PDF=file.pdf)
backs:  ## Print even pages after reloading (PDF=file.pdf, BACK_ORDER=reverse, BINDING=long)
fronts backs:
	@test "$(words $(filter fronts backs,$(MAKECMDGOALS)))" = 1 || { echo "Run the two passes separately."; exit 1; }
	@test -f "$$PDF" || { echo "Supply PDF=path/to/document.pdf"; exit 1; }
	@case "$(BINDING):$(BACK_ORDER)" in long:normal|long:reverse|short:normal|short:reverse) ;; *) echo "Use BINDING=long|short and BACK_ORDER=normal|reverse"; exit 1;; esac
	lp -h "$(HOST)" -d "$(QUEUE)" -o sides=one-sided \
	  $(if $(filter fronts,$@),-o page-set=odd -o outputorder=normal,-o page-set=even -o outputorder=$(BACK_ORDER) $(if $(filter short,$(BINDING)),-o orientation-requested=6)) \
	  -- "$$PDF"

# ---------- Operate ----------
status: ## Queue, jobs, services, firewall, temperature, uptime
	cd $(ANSIBLE_DIR) && ansible printsrv -b -m shell -a 'lpstat -t; echo; echo "services: $$(systemctl is-active cups avahi-daemon | paste -sd,)"; ufw status | head -1; echo "cpu $$(( $$(cat /sys/class/thermal/thermal_zone0/temp) / 1000 )) C"; uptime'

logs:   ## Last 100 lines from CUPS, first boot and automatic updates
	cd $(ANSIBLE_DIR) && ansible printsrv -b -m shell -a 'journalctl -u cups -u printsrv-firstboot -u apt-daily-upgrade -n 100 --no-pager'

unjam:  ## Cancel every job and re-enable the queue
	cd $(ANSIBLE_DIR) && ansible printsrv -b -m shell -a 'cancel -a {{ printer_name }}; cupsenable {{ printer_name }}; cupsaccept {{ printer_name }}; lpstat -p {{ printer_name }}'

testpage: ## Print the CUPS test page
	cd $(ANSIBLE_DIR) && ansible printsrv -b -m shell -a 'lp -d {{ printer_name }} /usr/share/cups/data/testprint'

usb-cycle: ## Power-cycle the Pi's USB ports (resets the printer's USB link; see README before using remotely)
	cd $(ANSIBLE_DIR) && ansible printsrv -b -m shell -a 'uhubctl -l 1-1 -a cycle'

reboot: ## Reboot the Pi and wait for it to come back
	cd $(ANSIBLE_DIR) && ansible printsrv -b -m reboot

forget: ## Forget the Pi's SSH host key (after every reflash)
	ssh-keygen -R $(HOST)

# ---------- Build ----------
image:  ## Build a ready-to-flash SD card image: build/printsrv.img (needs Docker)
	mkdir -p build
	docker run --rm --privileged --platform linux/arm64 \
	  -v "$(CURDIR)":/src:ro -v "$(CURDIR)/build":/build -e PIOS_URL=$(PIOS_URL) \
	  $(BUILD_IMAGE) bash /src/image/build.sh

test:   ## Exercise AirPrint and decode captured USB jobs in a disposable ARM64 container
	tests/run

lint:   ## ansible-lint (includes a syntax check) and shellcheck, same as CI
	cd $(ANSIBLE_DIR) && ansible-lint --offline site.yml
	shellcheck image/build.sh tests/run tests/usb
