#!/usr/bin/env python3
"""Summarise a run.sh results directory: fio results.json, SMART diff, dmesg, bw logs.

Usage: summarize.py RUN_DIR [--rpm 7200|5400]
       summarize.py path/to/results.json [--rpm 5400]

Compares each job against the ranges in EXPECTED.md (typical figures, not
measurements) and prints a verdict. Exit status: 0 = PASS/SUSPECT, 1 = FAIL.
Standard library only.
"""
import argparse
import glob
import json
import os
import re
import statistics
import sys

MiB = 1024.0  # fio bw is KiB/s

# name -> (metric, (lo, hi) for 7200 rpm, (lo, hi) for 5400 rpm), from EXPECTED.md.
# metric: "bw" = MiB/s, "iops" = total read+write IOPS.
EXPECT = {
    "seqread-0pct":  ("bw", (200, 260), (150, 200)),
    "seqread-25pct": ("bw", (170, 230), (130, 180)),  # interpolated, not in EXPECTED.md
    "seqread-50pct": ("bw", (150, 190), (110, 150)),
    "seqread-75pct": ("bw", (125, 165), (90, 125)),   # interpolated, not in EXPECTED.md
    "seqread-99pct": ("bw", (100, 140), (70, 100)),
    "seqwrite-0pct": ("bw", (200, 260), (150, 200)),  # "about same as read"
    "seqwrite-99pct": ("bw", (100, 140), (70, 100)),
    "randread-4k-qd1":  ("iops", (70, 110), (55, 85)),
    "randread-4k-qd32": ("iops", (150, 250), (110, 190)),
    "randwrite-4k-qd1":  ("iops", (80, 200), (60, 150)),
    "randwrite-4k-qd32": ("iops", (150, 300), (110, 220)),
    "mixed-70r30w-16k-qd16": ("iops", (120, 200), (90, 150)),
}
P999_MS = {"randread-4k-qd1": (60, 80)}  # p99.9 ceiling (7200, 5400)

# SMART attributes whose raw value must not rise during a run.
SMART_WATCH = {
    5: "Reallocated_Sector_Ct",
    187: "Reported_Uncorrect",
    188: "Command_Timeout",
    196: "Reallocated_Event_Count",
    197: "Current_Pending_Sector",
    198: "Offline_Uncorrectable",
    199: "UDMA_CRC_Error_Count",
}

FAIL, SUSPECT = "FAIL", "SUSPECT"
findings = []  # (severity, message)


def flag(sev, msg):
    findings.append((sev, msg))


def pct(d, key):
    """Percentile from a clat_ns dict; fio keys look like '99.900000'."""
    for k, v in (d.get("percentile") or {}).items():
        if abs(float(k) - key) < 1e-6:
            return v
    return None


def fmt_ms(ns):
    return "-" if ns is None else f"{ns / 1e6:.1f}"


def job_stats(job):
    r, w = job.get("read", {}), job.get("write", {})
    bw = (r.get("bw", 0) + w.get("bw", 0)) / MiB
    iops = r.get("iops", 0) + w.get("iops", 0)
    # Latency from the dominant direction
    main = r if r.get("io_bytes", 0) >= w.get("io_bytes", 0) else w
    clat = main.get("clat_ns", {})
    err = job.get("total_err") or 0
    first = job.get("error") or job.get("first_error") or 0
    return bw, iops, pct(clat, 99.9), pct(clat, 99.99), err, first


def range_note(val, rng):
    lo, hi = rng
    if val < lo:
        return "LOW"
    if val > hi:
        return "high"
    return "ok"


def summarize_fio(path, rpm):
    with open(path) as f:
        data = json.load(f)
    idx = 1 if rpm == 7200 else 2
    print(f"fio {data.get('fio version', '?')}, rpm assumption {rpm}\n")
    hdr = f"{'job':<24}{'MiB/s':>8}{'IOPS':>9}{'p99.9 ms':>10}{'p99.99 ms':>11}{'errs':>6}  vs EXPECTED"
    print(hdr)
    print("-" * len(hdr))
    bws = {}
    for job in data.get("jobs", []):
        name = job["jobname"]
        bw, iops, p999, p9999, err, first = job_stats(job)
        bws[name] = bw
        note = ""
        exp = EXPECT.get(name)
        if exp:
            metric, val = exp[0], (bw if exp[0] == "bw" else iops)
            rng = exp[idx]
            verdict = range_note(val, rng)
            note = f"{verdict} ({rng[0]}-{rng[1]} {'MiB/s' if metric == 'bw' else 'IOPS'})"
            if verdict == "LOW":
                flag(SUSPECT, f"{name}: {val:.0f} below expected {rng[0]}-{rng[1]}")
        if name in P999_MS and p999 is not None:
            ceil = P999_MS[name][idx - 1]
            if p999 / 1e6 > ceil:
                note += f"; p99.9 > {ceil} ms"
                flag(SUSPECT, f"{name}: p99.9 latency {p999 / 1e6:.0f} ms > {ceil} ms")
        if p9999 is not None and p9999 >= 1e9:
            flag(SUSPECT, f"{name}: p99.99 latency {p9999 / 1e9:.1f} s (bad sector retries?)")
        if err or first:
            flag(FAIL, f"{name}: {err} I/O errors (first error code {first})")
        print(f"{name:<24}{bw:>8.1f}{iops:>9.0f}{fmt_ms(p999):>10}{fmt_ms(p9999):>11}{err:>6}  {note}")
    hi, lo = bws.get("seqread-0pct"), bws.get("seqread-99pct")
    if hi and lo:
        ratio = hi / lo
        print(f"\nOuter/inner seq read ratio: {ratio:.2f}x (expect ~1.8-2.2x)")
        if not 1.5 <= ratio <= 2.6:
            flag(SUSPECT, f"outer/inner ratio {ratio:.2f}x is far from 1.8-2.2x")


def smart_attrs(path):
    """Return {id: (name, raw_int)} from the ATA attribute table of smartctl output."""
    out = {}
    with open(path, errors="replace") as f:
        for line in f:
            # Old layout: ID NAME 0xFLAG VALUE WORST THRESH TYPE UPDATED WHEN_FAILED RAW
            # New layout (smartctl 7.4+): ID NAME FLAGS VALUE WORST THRESH FAIL RAW
            m = re.match(r"\s*(\d+)\s+(\S+)\s+(0x[0-9a-fA-F]+|[A-Z-]{6})\s+\d+\s+\d+\s+\d+\s+((?:\S+\s+)+?)(\d+)(?:\s|$)", line)
            if m:
                skip = 3 if m.group(3).startswith("0x") else 1
                if len(m.group(4).split()) == skip:
                    out[int(m.group(1))] = (m.group(2), int(m.group(5)))
    return out


def summarize_smart(d):
    before, after = (os.path.join(d, n) for n in ("smart_before.txt", "smart_after.txt"))
    print("\nSMART")
    if not (os.path.exists(before) and os.path.exists(after)):
        print("  smart_before/after.txt not found")
        return
    b, a = smart_attrs(before), smart_attrs(after)
    if not b or not a:
        print("  no ATA attribute table found (USB bridge hiding SMART, or NVMe?)")
        flag(SUSPECT, "SMART attributes unavailable; health not verified")
        return
    for aid, label in SMART_WATCH.items():
        if aid in b and aid in a:
            vb, va = b[aid][1], a[aid][1]
            mark = "ok" if va <= vb else "INCREASED"
            print(f"  {aid:>3} {b[aid][0]:<26}{vb:>8} -> {va:<8} {mark}")
            if va > vb:
                flag(FAIL, f"SMART {b[aid][0]} rose {vb} -> {va}")
        elif aid in b or aid in a:
            print(f"  {aid:>3} {label:<26} present in only one dump")
    for path, tag in ((after, "after"),):
        with open(path, errors="replace") as f:
            txt = f.read()
        m = re.search(r"overall-health.*?:\s*(\S+)", txt)
        if m:
            print(f"  overall health ({tag}): {m.group(1)}")
            if m.group(1).upper() not in ("PASSED", "OK"):
                flag(FAIL, f"SMART overall health: {m.group(1)}")


# dmesg.txt is grepped by device name, so it also holds benign probe and
# partition-rescan lines; only these indicate a real problem.
ERR_RE = re.compile(r"I/O error|medium error|critical (target|medium)|blk_update_request|"
                    r"Unrecovered read|UNC|ata\d+(\.\d+)?: (.*)(error|exception|failed|timeout|reset)|"
                    r"FAILED Result|DID_(ERROR|BAD|TIME)|Sense Key|hard resetting link", re.I)


def summarize_dmesg(d):
    p = os.path.join(d, "dmesg.txt")
    if os.path.exists(p):
        lines = [l for l in open(p, errors="replace").read().splitlines()
                 if ERR_RE.search(l)]
        print(f"\ndmesg: {len(lines)} error line(s)")
        if lines:
            for l in lines[:5]:
                print("  " + l)
            flag(FAIL, f"dmesg.txt has {len(lines)} kernel messages about the device")


def summarize_logs(d):
    logs = sorted(glob.glob(os.path.join(d, "*_bw.*.log")))
    for path in logs:
        bw = []
        with open(path) as f:
            for line in f:
                p = line.split(",")
                if len(p) >= 2:
                    try:
                        bw.append(float(p[1]) / 1024)
                    except ValueError:
                        pass
        if not bw:
            continue
        name = os.path.basename(path)
        med = statistics.median(bw)
        win = 101
        dips = 0
        for i, v in enumerate(bw):
            seg = sorted(bw[max(0, i - win // 2): i + win // 2 + 1])
            if v < 0.3 * seg[len(seg) // 2]:
                dips += 1
        print(f"\n{name}: {len(bw)} samples, median {med:.1f} MiB/s, min {min(bw):.1f}, "
              f"{dips} sample(s) below 30% of local median")
        if dips:
            flag(SUSPECT, f"{name}: {dips} throughput dip(s) >70% below local median "
                          f"(run plot_sweep.py to locate)")
        if name.startswith("smr"):
            n = max(1, len(bw) // 10)
            head, tail = statistics.median(bw[:n]), statistics.median(bw[-n:])
            print(f"  SMR check: first 10% median {head:.1f}, last 10% median {tail:.1f} MiB/s")
            if head > 0 and tail < 0.25 * head:
                flag(SUSPECT, f"{name}: throughput fell to {tail / head:.0%} of start "
                              f"(typical of SMR cache exhaustion)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", help="run directory or results.json")
    ap.add_argument("--rpm", type=int, choices=(5400, 7200), default=7200,
                    help="spindle speed for the EXPECTED.md ranges (default 7200)")
    args = ap.parse_args()

    if os.path.isdir(args.target):
        d, js = args.target, os.path.join(args.target, "results.json")
    else:
        d, js = os.path.dirname(args.target) or ".", args.target
    if not os.path.exists(js):
        sys.exit(f"{js}: not found")

    print(f"Run: {os.path.abspath(d)}")
    summarize_fio(js, args.rpm)
    summarize_smart(d)
    summarize_dmesg(d)
    summarize_logs(d)

    print("\nVerdict")
    if not findings:
        print("  PASS: nothing flagged")
    for sev, msg in sorted(findings, key=lambda f: f[0] != FAIL):
        print(f"  {sev}: {msg}")
    fails = any(s == FAIL for s, _ in findings)
    if not fails and findings:
        print("  (no hard failures; suspect items merit a look)")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
