#!/usr/bin/env python3
"""Plot fio bandwidth logs from sweep.fio (or smr.fio) and flag throughput dips.

Usage: plot_sweep.py LOG [LOG ...] [-o out.png] [--dip 0.3]

LOG is a fio bw log, e.g. results/<run>/sweep-read_bw.1.log
fio format: time_ms, value (KiB/s), direction, blocksize[, offset]
X axis is disk position in GB, integrated from the bandwidth (sequential sweeps
read/write the disk front to back). Use --time to plot against elapsed hours.
"""
import argparse
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def load(path):
    t, bw = [], []
    with open(path) as f:
        for line in f:
            p = line.split(",")
            if len(p) < 2:
                continue
            t.append(float(p[0]))
            bw.append(float(p[1]))
    if not t:
        sys.exit(f"{path}: no data")
    t, bw = np.array(t), np.array(bw)
    order = np.argsort(t)
    return t[order] / 1000.0, bw[order] / 1024.0  # seconds, MiB/s


def position_gb(t, bw):
    dt = np.diff(t, prepend=0.0)
    return np.cumsum(bw * dt) / 1024.0  # GiB


def find_dips(x, bw, frac, win=30):
    """Points below `frac` of the rolling median, merged into regions."""
    n = len(bw)
    med = np.array([np.median(bw[max(0, i - win):min(n, i + win + 1)]) for i in range(n)])
    bad = bw < med * frac
    regions, start = [], None
    for i, b in enumerate(bad):
        if b and start is None:
            start = i
        elif not b and start is not None:
            regions.append((start, i - 1))
            start = None
    if start is not None:
        regions.append((start, n - 1))
    return regions


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("-o", "--output", default="sweep.png")
    ap.add_argument("--dip", type=float, default=0.3,
                    help="flag samples below this fraction of the local median (default 0.3)")
    ap.add_argument("--time", action="store_true", help="x axis = elapsed hours instead of disk position")
    a = ap.parse_args()

    fig, ax = plt.subplots(figsize=(12, 5))
    for path in a.logs:
        t, bw = load(path)
        x = t / 3600.0 if a.time else position_gb(t, bw)
        label = path.split("/")[-1]
        ax.plot(x, bw, lw=0.8, label=label)

        regions = find_dips(x, bw, a.dip)
        print(f"{label}: {len(bw)} samples, min {bw.min():.1f} / median {np.median(bw):.1f} / "
              f"max {bw.max():.1f} MiB/s")
        if a.time:
            unit = "h"
        else:
            unit = "GiB"
        for s, e in regions:
            print(f"  dip: {x[s]:.1f}-{x[e]:.1f} {unit}, low {bw[s:e+1].min():.1f} MiB/s")
            ax.axvspan(x[s], x[e], color="red", alpha=0.2)
        if not regions:
            print("  no dips below threshold")

    ax.set_xlabel("Elapsed (hours)" if a.time else "Disk position (GiB)")
    ax.set_ylabel("Throughput (MiB/s)")
    ax.set_ylim(bottom=0)
    ax.grid(alpha=0.3)
    ax.legend()
    ax.set_title("fio sweep throughput (red = dips)")
    fig.tight_layout()
    fig.savefig(a.output, dpi=130)
    print(f"wrote {a.output}")


if __name__ == "__main__":
    main()
