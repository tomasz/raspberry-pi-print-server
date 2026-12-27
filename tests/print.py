"""Run only in tests/run's isolated Trixie container. Verify bytes after all CUPS filters."""

import json
import re
import subprocess
import time
from pathlib import Path

import cups
from reportlab.lib.pagesizes import A4, A5, landscape
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas

QUEUE = "LaserJet"
HOST = "127.0.0.1"
URI = f"ipp://{HOST}/printers/{QUEUE}"
CAPTURE = Path("/capture")
client = cups.Connection(host=HOST)


def run(*cmd, **kwargs):
    return subprocess.check_output(cmd, text=True, **kwargs)


def apply(*flags, configured=False, **overrides):
    args = {"printer_name": QUEUE, "printer_serial": ""}
    if not configured:
        # Keep the reference measurements stable if the operator edits the defaults.
        args.update(printer_options=dict(PageSize="A4", Density="Density5", Quality="normal",
                                         MediaType="Standard", InputSlot="Auto"),
                    printer_margins_mm=dict(left=4.1, right=4.1, top=4.1, bottom=4.1),
                    printer_scaling="auto")
    args.update(overrides)
    try:
        return run("ansible-playbook", "site.yml", "-c", "local", "-i", "printsrv,", "--tags", "queue",
                   "-e", "ansible_become=false", "-e", json.dumps(args), *flags, cwd="ansible")
    except subprocess.CalledProcessError as exc:
        if "failed=1" not in exc.output or not overrides:
            print(exc.output)
        raise


def sample(name, size=A4, pages=1):
    path = f"/tmp/{name}.pdf"
    pdf = Canvas(path, pagesize=size)
    for page in range(1, pages + 1):
        # The width identifies the source page, and the off-centre position catches rotation.
        pdf.rect(10 * mm, 12 * mm, 20 * page * mm, 12 * mm, fill=1, stroke=0)
        pdf.showPage()
    pdf.save()
    return path


def ink(path, paper=9):
    # foo2zjs-wrapper uses different left (1200 dpi) and bottom (600 dpi)
    # engine offsets for envelopes, small stock and custom sizes.
    left_trim, bottom_trim = {
        20: (171, 78), 27: (176, 84), 28: (170, 80), 34: (174, 74),
        37: (174, 78), 43: (126, 87), 70: (174, 78), 82: (126, 87),
        256: (2, 100), 257: (173, 84), 263: (122, 87), 264: (122, 87),
    }.get(paper, (192, 96))
    # zjsdecode packs each pair of 1200 dpi bits into one 600 dpi gray sample (3 = white).
    with path.open("rb") as f:
        assert f.readline().strip() == b"P5"
        width, height, white = map(int, f.readline().split())
        assert white == 3
        left, top, right, bottom = width, height, 0, 0
        for row in range(height):
            line = f.read(width)
            assert len(line) == width
            if line.strip(b"\x03"):
                left = min(left, width - len(line.lstrip(b"\x03")))
                right = max(right, len(line.rstrip(b"\x03")))
                top, bottom = min(top, row), row + 1
        assert right > left, f"Blank page in {path}"
    path.unlink()
    return tuple(round(v * 25.4 / 600, 2) for v in
                 (left + left_trim / 2, height - bottom + bottom_trim, right - left, bottom - top))


def capture(job_id, paper=9, pages=1, density=5, draft=False, media=1):
    end = time.monotonic() + 40
    while time.monotonic() < end:
        status = client.getJobAttributes(job_id)
        if status["job-state"] >= 7:
            break
        time.sleep(0.1)
    assert status["job-state"] == 9, (job_id, status["job-state-reasons"])
    stream = CAPTURE / f"{job_id}.zjs"
    data = stream.read_bytes()
    assert data.startswith(b"\x1b%-12345X@PJL JOB") and b"@PJL EOJ" in data[-100:]
    assert f"@PJL SET DENSITY={density}\n".encode() in data
    assert b"@PJL SET ECONOMODE=" + (b"ON" if draft else b"OFF") in data
    with stream.open("rb") as source:
        report = run("zjsdecode", "-d", str(CAPTURE / str(job_id)), stdin=source)
    assert "ZJI_DMDUPLEX, 1 " in report and "ZJT_START_PLANE" not in report
    assert report.count("ZJT_END_DOC,") == 1
    for field in ("ZJT_START_PAGE,", "ZJT_END_PAGE,", f"ZJI_DMPAPER, {paper} ",
                  f"ZJI_DMMEDIATYPE, {media} ", "ZJI_DMCOPIES, 1 ", "ZJI_VIDEO_BPP, 2 "):
        assert report.count(field) == pages, (job_id, field, report[:1400])
    if paper == 9:
        assert "ZJI_RASTER_X, 9536 " in report and "ZJI_RASTER_Y, 6824 " in report
    marks = [ink(CAPTURE / f"{job_id}-{i:02}-1.pgm", paper) for i in range(1, pages + 1)]
    print(f"Job {job_id}, paper code {paper}, ink x/y/width/height in mm: {marks}")
    return marks


def submit(path, options=None, **expected):
    return capture(client.printFile(QUEUE, path, "test", options or {}), **expected)


def close(actual, expected, tolerance=0.25):
    assert len(actual) == len(expected)
    assert all(abs(a - b) <= tolerance for a, b in zip(actual, expected)), (actual, expected)


def reference(pdf):
    """The direct USB pipeline used for the original labels, up to the device write."""
    run("pdftoppm", "-rx", "1200", "-ry", "600", "-W", "9920", "-H", "7016",
        "-mono", "-singlefile", pdf, "/tmp/reference")
    with open("/tmp/reference.pbm", "rb") as bitmap, open("/tmp/reference.zjs", "wb") as stream:
        subprocess.run(["foo2zjs", "-z2", "-P", "-L0", "-r1200x600", "-g9920x7016",
                        "-p9", "-m1", "-n1", "-d1", "-s7", "-u192x96", "-l192x96", "-T3"],
                       stdin=bitmap, stdout=stream, check=True)
    with open("/tmp/reference.zjs", "rb") as stream:
        run("zjsdecode", "-d", "/tmp/direct", stdin=stream)
    return ink(Path("/tmp/direct-01-1.pgm"))


def manual(action, widths, *options):
    result = run("make", action, "HOST=" + HOST, "QUEUE=" + QUEUE, "PDF=" + multi, *options)
    job = int(re.search(r"LaserJet-(\d+)", result)[1])
    marks = capture(job, pages=len(widths))
    close([m[2] for m in marks], widths)
    if "BINDING=short" in options:
        assert all(m[1] > 270 for m in marks), marks
    else:
        assert all(m[1] < 13 for m in marks), marks


if not (CAPTURE.is_dir() and b"/capture/" in Path("/usr/lib/cups/backend/usb").read_bytes()):
    raise SystemExit("Missing test backend. Refusing to print.")
print("Applying the production queue task twice …")
assert "changed=1" in apply(configured=True)
assert "changed=0" in apply(configured=True)
apply()
attrs = client.getPrinterAttributes(QUEUE)
assert attrs["device-uri"].endswith("P%201102w?serial=TEST")
assert attrs["media-default"] == "iso_a4_210x297mm"
assert attrs["printer-error-policy"] == "retry-job"
assert attrs["printer-is-shared"] and client.getDefault() == QUEUE
print(run("make", "check", "HOST=" + HOST, "QUEUE=" + QUEUE))
discovery = run("avahi-browse", "-rt", "_universal._sub._ipp._tcp", timeout=15)
for item in ("rp=printers/LaserJet", "image/urf", "application/pdf", "RS600"):
    assert item in discovery, discovery
print("AirPrint DNS-SD subtype and IPP attributes passed")

a4, multi = sample("A4"), sample("four pages", pages=4)
direct = reference(a4)
print(f"Direct USB reference ink in mm: {direct}")
close(direct, (10, 12, 20, 12))
close(submit(a4)[0], direct)
close(submit(a4, {"Density": "Density3"}, density=3)[0], direct)
# Include pairs that share dimensions in the stock PPD. Verify native ZjStream
# paper codes as well as scale, so a successful but wrongly sized job fails.
for name, w, h, code in [
    ("A5", 148, 210, 11), ("A6", 105, 148, 70), ("Letter", 215.9, 279.4, 1),
    ("B5", 182, 257, 13), ("EnvISOB5", 176, 250, 34), ("Postcard", 100, 148, 43),
    ("DoublePostcard", 148, 200, 82), ("Env10", 104.8, 241.3, 20), ("EnvC5", 162, 229, 28),
    ("EnvDL", 110, 220, 27), ("EnvMonarch", 98.4, 190.5, 37), ("Executive", 184.15, 266.7, 7),
    ("FanfoldGermanLegal", 215.9, 330.2, 258), ("Legal", 215.9, 355.6, 5),
    ("w522h737", 184, 260, 263), ("w553h765", 195, 270, 264), ("w558h774", 197, 273, 257),
]:
    mark = submit(sample(name, (w * mm, h * mm)), {"media": name, "print-scaling": "none"}, paper=code)[0]
    close(mark, (10, 12, 20, 12))
submit(a4, {"media": "EnvDL", "MediaType": "Envelope", "print-scaling": "fit"}, paper=27, media=267)
# The upstream wrapper forces custom media to thick stock.
submit(a4, {"media": "Custom.100x150mm", "print-scaling": "fit"}, paper=256, media=261)
close(submit(sample("landscape", landscape(A4)))[0][2:], (12, 20))
submit(a4, {"MediaType": "Labels", "Quality": "draft", "Density": "Density2"}, media=265, draft=True, density=2)
submit(a4, {"copies": "2"}, pages=2)
manual("fronts", [20, 60])
manual("backs", [80, 40])
manual("backs", [40, 80], "BACK_ORDER=normal", "BINDING=short")

# Render the advertised W8 Apple raster profile and submit an explicit IPP Print-Job.
urf = "/tmp/sample.urf"
run("gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=urf", "-dcupsBitsPerColor=8",
    "-dcupsColorSpace=18", "-r600", "-sOutputFile=" + urf, a4)
result = run("ipptool", "-tv", "-f", urf, "-d", "filetype=image/urf", URI, "print-job.test")
job = int(re.search(r"job-id \(integer\) = (\d+)", result)[1])
close(capture(job)[0], direct)

# Test actual option effects, including asymmetric margins, on a second convergence.
custom = dict(printer_margins_mm=dict(left=15, bottom=20, right=25, top=30), printer_scaling="fit",
              printer_options=dict(PageSize="A5", Density="Density3", Quality="normal", MediaType="Standard", InputSlot="Auto"))
assert "changed=1" in apply("--check", **custom)
assert client.getPrinterAttributes(QUEUE)["media-default"] == "iso_a4_210x297mm"
assert "changed=1" in apply(**custom)
assert client.getPrinterAttributes(QUEUE)["media-default"] == "iso_a5_148x210mm"
submit(sample("default-A5", A5), paper=11, density=3)
close(submit(a4, {"media": "A4"}, density=3)[0], (23.1, 33.1, 16.2, 9.7))
close(submit(a4, {"media": "A4", "print-scaling": "none"}, density=3)[0], (10, 12, 20, 12))
# The calibration target must override A5 and fit. The outermost bars are
# centred 4.5 mm from each edge and their strokes are 0.21 mm wide.
result = run("make", "calibrate", "HOST=" + HOST, "QUEUE=" + QUEUE)
job = int(re.search(r"LaserJet-(\d+)", result)[1])
close(capture(job, density=3)[0], (4.4, 4.4, 201.2, 288.2))
for bad, message in [({"printer_options": {"Density": "Density9"}}, "Unsupported P1102w default"),
                     ({"printer_margins_mm": dict(left=0, bottom=5, right=5, top=5)}, "4.1 mm"),
                     ({"printer_serial": "WRONG"}, "Expected one USB")]:
    try:
        apply(**bad)
    except subprocess.CalledProcessError as e:
        assert message in e.output, e.output
    else:
        raise AssertionError(f"Invalid settings accepted: {bad}")
assert "changed=0" in apply(**custom)
# Model a queue that was paused after an error.
client.disablePrinter(QUEUE)
client.rejectJobs(QUEUE)
assert "changed=1" in apply()
assert client.getPrinterAttributes(QUEUE)["printer-is-accepting-jobs"]
assert "changed=0" in apply()
print("All queue, IPP, manual duplex and ZjStream tests passed.")
