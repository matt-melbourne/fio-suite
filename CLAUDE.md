# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A fio-based benchmark and health-check suite for large HDDs (written for 8TB). There is no build system or test suite: the repo is fio job files, one bash wrapper, and one Python plotting script. **The write jobs are destructive** and run against raw block devices, so never point anything here at a device that isn't a disposable target.

## Commands

```bash
# Syntax-check job files (no I/O; DEV must be set because the files use ${DEV})
DEV=/dev/null fio --parse-only hdd8tb.fio smr.fio sweep.fio

# Bash syntax check of the wrapper
bash -n run.sh

# Run against a drive (root; destructive). Modes: suite (default) | smr | sweep-read | sweep-write
sudo ./run.sh /dev/disk/by-id/ata-XXXX [mode]

# Run one job or section directly
DEV=/dev/sdX fio --section=seqread-0pct hdd8tb.fio
DEV=/dev/sdX fio --section=sweep-read sweep.fio

# Plot sweep/SMR bandwidth logs (needs matplotlib, numpy)
./plot_sweep.py results/<run>/sweep-read_bw.1.log -o out.png [--time] [--dip 0.3]
```

No physical drive is needed to smoke-test the flow: back a loop device with a sparse file (`truncate -s 5G img && losetup -f --show img`) and run `run.sh` on it. Numbers are meaningless, and the 20G job sizes will overrun a 5G device.

## Architecture

- **Job files take the target from the `DEV` env var** (`filename=${DEV}`), not from a hard-coded path. `run.sh` exports `DEV` after resolving it with `readlink -f`.
- `run.sh` is the only entry point that does safety work: it requires root and a block device, refuses if the device or any partition is mounted, and requires the user to retype the resolved device path. Before that it warns (and prompts y/N) if it isn't inside tmux/screen (`$TMUX`/`$STY` unset *and* no tmux/screen process among its ancestors, because `sudo` strips those variables), since an SSH drop kills fio mid-run; this prompt means `run.sh` can't be driven non-interactively without piping answers. It then `cd`s into `results/<timestamp>-<dev>-<mode>/` before invoking fio, so fio's bandwidth logs (`*_bw.N.log`) land in that run directory alongside `results.json`, SMART before/after, `hdparm.txt`, `env.txt` and `dmesg.txt`.
- `hdd8tb.fio` jobs are serialised with `stonewall`. Offsets and sizes use percentages, so zones scale with capacity.
- `sweep.fio` holds both sweeps as sections (`sweep-read`, `sweep-write`); `run.sh` selects one via `--section`. The sweeps don't log offsets, so `plot_sweep.py` derives disk position by integrating bandwidth over time. That is why it assumes a sequential front-to-back pass. `sweep.fio` sets `continue_on_error=all` so fio counts every bad sector (`total_err` / `first_error` in the JSON) instead of aborting at the first; `hdd8tb.fio` keeps fio's default and stops on the first error.
- fio appends `_bw.N.log` to the `write_bw_log` name (e.g. `sweep-read_bw.1.log`, `smr_bw.1.log`); the plot script consumes that format (`time_ms, KiB/s, ...`).
- `summarize.py` (stdlib only) reads a run directory: `results.json`, SMART before/after, `dmesg.txt` and bw logs. Its range table duplicates `EXPECTED.md` (25%/75% seqread ranges are interpolated), so keep the two in sync. Exit 1 on FAIL.
- `EXPECTED.md` holds ballpark result ranges for 7200 and 5400 rpm drives. They are typical figures from memory, not measurements.

## Gotchas

- `seqread-99pct` and `seqwrite-99pct` use `offset=99%` with `size=20G`, which only fits on drives of about 2TB or more. Smaller drives need `offset=95%` or `size=10G` (noted in comments in the job file and in the README).
- `results/`, fio logs and PNGs are gitignored on purpose: SMART dumps contain drive serial numbers.
- Remote is `git@github.com:matt-melbourne/fio-suite.git` on `main`; push over SSH.
