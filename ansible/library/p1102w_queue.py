#!/usr/bin/python3
"""Configure the local CUPS queue from the distribution's P1102w PPD."""

import math
import re
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from ansible.module_utils.basic import AnsibleModule

try:
    import cups
except ImportError:
    cups = None


def unique(matches, description):
    if len(matches) != 1:
        raise ValueError(f"Expected one {description}, found {len(matches)}. Check lpinfo -v and lpinfo -m.")
    return matches[0]


def discover(conn, params):
    # CUPS can use 'HP' or 'Hewlett-Packard' and encode spaces in the model.
    model = re.compile(r"\b" + re.escape(params["model"]) + r"\b", re.I)
    devices = []
    for uri in conn.getDevices(include_schemes=["usb"]):
        parts = urlsplit(uri)
        if parts.scheme != "usb" or parts.hostname not in ("hp", "hewlett-packard"):
            continue
        if not model.search(re.sub(r"(?i)p\s+(?=1102)", "P", unquote(parts.path))):
            continue
        if not params["serial"] or params["serial"] in parse_qs(parts.query).get("serial", []):
            devices.append(uri)
    device = unique(devices, "USB P1102w (use printer_serial to disambiguate)")
    drivers = [key for key, info in conn.getPPDs().items()
               if model.search(info["ppd-make-and-model"]) and "foo2zjs-z2" in info["ppd-make-and-model"]
               and (not params["ppd"] or params["ppd"] == key)]
    return device, unique(drivers, "P1102w foo2zjs-z2 driver (check printer_ppd)")


def prepare_ppd(path, margins, options):
    """Adjust a private copy. Never edit the distribution's PPD or cups' live copy."""
    model = cups.PPD(str(path))
    command = model.findAttr("FoomaticRIPCommandLine")
    if not command or not {"foo2zjs-wrapper", "-z2", "-P", "-L0"} <= set(command.value.split()):
        raise ValueError("Unexpected driver command for the P1102w")
    for key, val in options.items():
        option = model.findOption(key)
        if not option or val not in [c["choice"] for c in option.choices] or val == "Custom":
            raise ValueError(f"Unsupported P1102w default {key}={val}. Check lpoptions -l.")

    left, bottom, right, top = [margins[k] for k in ("left", "bottom", "right", "top")]
    if not all(math.isfinite(v) and v >= 4.1 for v in margins.values()):
        raise ValueError("Each margin must be at least 4.1 mm")
    # Keep custom media within the priority slot's 76 x 127 to 216 x 356 mm range.
    if left + right >= 76 or top + bottom >= 127:
        raise ValueError("Margins leave no printable area on the smallest supported sheet")
    left, bottom, right, top = [v * 72 / 25.4 for v in (left, bottom, right, top)]
    raw = path.read_text(encoding="latin-1")
    # Trixie's PPD aliases JIS B5 to ISO B5, 13-inch fanfold to Legal, and
    # both postcards to the same size. CUPS then picks the first matching
    # size, even for an explicit Legal request. Match the wrapper's paper IDs.
    for size, points in (("B5", "516 729"), ("FanfoldGermanLegal", "612 936"),
                         ("Postcard", "283 420"), ("DoublePostcard", "420 567")):
        raw = re.sub(rf'^(\*PaperDimension {size}[/ :].*?:\s*)".*"$',
                     rf'\g<1>"{points}"', raw, flags=re.M)
    dims = {name: (float(w), float(h)) for name, w, h in re.findall(
        r'^\*PaperDimension ([^/:]+).*?:\s*"([\d.]+)\s+([\d.]+)"', raw, re.M)}

    def area(match):
        w, h = dims[match[2]]
        return f'{match[1]}"{left:.2f} {bottom:.2f} {w-right:.2f} {h-top:.2f}"'

    raw, count = re.subn(r'^(\*ImageableArea ([^/:]+).*?:\s*)".*"$', area, raw, flags=re.M)
    if not count or count != len(dims):
        raise ValueError("Driver imageable areas do not match paper dimensions")
    raw = re.sub(r"^\*HWMargins:.*$", f"*HWMargins: {left:.2f} {bottom:.2f} {right:.2f} {top:.2f}", raw, flags=re.M)
    for axis, minimum, maximum in (("Width", 216, 612), ("Height", 360, 1009)):
        raw = re.sub(rf"^\*MaxMedia{axis}:.*$", f"*MaxMedia{axis}: {maximum}", raw, flags=re.M)
        raw = re.sub(rf"^(\*ParamCustomPageSize {axis}: \d+ points) .*$",
                     rf"\g<1> {minimum} {maximum}", raw, flags=re.M)
    # The stock PPD lacks a resolution default. CUPS otherwise offers 300 dpi to AirPrint.
    if "*DefaultResolution:" not in raw:
        raw += "\n*DefaultResolution: 600dpi\n"
    path.write_text(raw, encoding="latin-1")
    return raw


def reconcile(conn, params, check):
    name, options = params["name"], params["options"]
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name):
        raise ValueError("Use a simple CUPS queue name with no spaces")
    uri, driver = discover(conn, params)
    desired = {"device-uri": uri, "printer-info": params["description"], "printer-location": params["location"],
               "printer-is-shared": True, "printer-error-policy": "retry-job",
               "print-scaling-default": params["scaling"], "sides-default": "one-sided"}
    source = Path(conn.getServerPPD(driver))
    try:
        ppd = prepare_ppd(source, params["margins_mm"], options)

        def differences():
            if name not in conn.getPrinters():
                return ["missing queue"]
            attrs = conn.getPrinterAttributes(name)
            changes = [k for k, v in desired.items() if attrs.get(k) != v]
            current = Path(conn.getPPD(name))
            try:
                # lpadmin rewrites PPD defaults. Compare them separately from driver content.
                def driver_content(text):
                    return re.sub(r"^\*Default[^:]+:.*$", "", text, flags=re.M).strip()

                if driver_content(current.read_text(encoding="latin-1")) != driver_content(ppd):
                    changes.append("driver or margins")
                model = cups.PPD(str(current))
                for key, value in options.items():
                    choice = model.findOption(key)
                    if not choice or choice.defchoice != value:
                        changes.append(key)
            finally:
                current.unlink()
            if attrs.get("printer-resolution-default") != (600, 600, 3):
                changes.append("resolution")
            if attrs.get("printer-state") == cups.IPP_PRINTER_STOPPED or not attrs.get("printer-is-accepting-jobs"):
                changes.append("disabled")
            return changes

        changes = differences()
        if changes and not check:
            command = ["lpadmin", "-p", name, "-E", "-v", uri, "-P", str(source),
                       "-D", params["description"], "-L", params["location"],
                       "-o", "printer-is-shared=true", "-o", "printer-error-policy=retry-job",
                       "-o", "print-scaling-default=" + params["scaling"]]
            for key, value in options.items():
                command += ["-o", f"{key}={value}"]
            subprocess.run(command, check=True, capture_output=True, text=True)
            pending = differences()
            if pending:
                raise ValueError(f"CUPS did not apply {pending}")
        if conn.getDefault() != name:
            changes.append("default queue")
            if not check:
                conn.setDefault(name)
        return dict(changed=bool(changes), changes=changes, driver=driver, queue=name)
    finally:
        source.unlink()


def main():
    module = AnsibleModule(
        argument_spec=dict(
            name=dict(required=True), description=dict(required=True), location=dict(required=True),
            serial=dict(default=""), model=dict(required=True), ppd=dict(default=""),
            margins_mm=dict(type="dict", required=True, options={
                k: dict(type="float", required=True) for k in ("left", "bottom", "right", "top")}),
            scaling=dict(choices=["auto", "auto-fit", "fit", "fill", "none"], required=True),
            options=dict(type="dict", required=True),
        ),
        supports_check_mode=True,
    )
    if cups is None:
        if module.check_mode:
            module.exit_json(changed=True, msg="Queue check deferred until python3-cups is installed")
        module.fail_json(msg="Install python3-cups on the print server")
    try:
        result = reconcile(cups.Connection(), module.params, module.check_mode)
    except subprocess.CalledProcessError as exc:
        module.fail_json(msg=exc.stderr)
    except (OSError, RuntimeError, ValueError, cups.IPPError) as exc:
        module.fail_json(msg=str(exc))
    module.exit_json(**result)


if __name__ == "__main__":
    main()
