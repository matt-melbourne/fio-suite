# fio-suite

fio test suite for benchmarking and health-checking a large HDD (written for 8TB; works for other sizes).

> **Destructive.** Every write job writes to the raw block device and destroys all data on it. Only run against a disk you can wipe. `run.sh` refuses mounted devices and requires you to retype the device path.

## Files

| File | Purpose |
|---|---|
| `run.sh` | Wrapper: safety checks, SMART before/after, runs a job file, saves results |
| `hdd8tb.fio` | Core suite: sequential zones, random 4k QD1/QD32, mixed 70/30, write+verify |
| `smr.fio` | One-hour sustained random write to detect SMR drives |
| `sweep.fio` | Full-surface read and write sweeps with bandwidth logs (12-20h each on 8TB) |
| `plot_sweep.py` | Plots bandwidth logs and flags throughput dips |
| `summarize.py` | Summarises a results directory and flags problems against `EXPECTED.md` |
| `EXPECTED.md` | Expected results for 7200 rpm and 5400 rpm drives, pass/fail signals |

## Requirements

- Linux, root, `fio`, `smartmontools`, `hdparm`
- For plotting: Python 3 with `matplotlib` and `numpy`

## Quick start

Identify the drive carefully, preferably by stable ID:

```bash
lsblk -o NAME,SIZE,MODEL,SERIAL,ROTA
ls -l /dev/disk/by-id/ | grep -v part
```

Run the core suite (roughly 1 hour plus the verify pass):

```bash
sudo ./run.sh /dev/disk/by-id/ata-XXXX
```

Other modes:

```bash
sudo ./run.sh /dev/sdX smr          # SMR detection, 1 hour
sudo ./run.sh /dev/sdX sweep-read   # full read sweep (non-destructive)
sudo ./run.sh /dev/sdX sweep-write  # full write sweep (destructive)
```

### Run it inside tmux

If your SSH session drops, fio is killed mid-run. The sweeps take 12-20 hours on 8TB, so always use tmux (or screen). `run.sh` warns and asks for confirmation if it detects it isn't inside one.

```bash
tmux new -s fio
sudo ./run.sh /dev/disk/by-id/ata-XXXX sweep-read
# detach with Ctrl-b d; reattach later with:
tmux attach -t fio
```

While running, fio shows a live status line for the current job (percentage, throughput, IOPS, ETA). The ETA covers only the current job, not the whole suite. For sweeps you can also watch `tail -f results/*/sweep-read_bw.1.log`. `nohup` and `&` are not suitable: the script prompts for confirmation and the status line needs a terminal.

You can also run fio directly: `DEV=/dev/sdX fio hdd8tb.fio`. Run a single job with `--section=seqread-0pct`.

## What the suite does

`hdd8tb.fio` jobs run one after another (`stonewall`), all with `direct=1` and `libaio`:

1. **Sequential read** at 0/25/50/75/99% of the disk, 1M blocks, 60s each. Shows the outer-to-inner speed gradient.
2. **Sequential write** at 0% and 99%, 60s each.
3. **Random 4k read/write** across the whole disk, QD1 (seek latency) and QD32 (NCQ benefit), 300s each.
4. **Mixed** 70/30 random read/write, 16k, QD16, 300s.
5. **Verify**: writes 100G with crc32c checksums, then reads it back and verifies. Any mismatch aborts fio.

Tune runtimes, sizes and offsets directly in the job files.

## Output

Each run creates `results/<timestamp>-<dev>-<mode>/` containing:

- `results.json`: fio JSON+ output (IOPS, bandwidth, latency percentiles)
- `smart_before.txt`, `smart_after.txt`: full SMART; a diff is printed at the end
- `hdparm.txt`, `env.txt`: drive identity, I/O scheduler, kernel and fio versions
- `dmesg.txt`: kernel lines mentioning the device (boot probe and partition rescans are normal; `summarize.py` only flags error patterns)
- fio bandwidth logs (`*_bw.N.log`) for sweep and SMR modes

## Summarising a run

```bash
./summarize.py results/<run> [--rpm 5400]
```

Prints a per-job table (MiB/s, IOPS, p99.9/p99.99 latency, errors) against the `EXPECTED.md` ranges, the SMART watch-list diff (reallocated, pending, uncorrectable, CRC), `dmesg.txt` contents, and dip/SMR checks on any bw logs. Ends with a PASS/SUSPECT/FAIL verdict; exit status is 1 on FAIL. Standard library only.

## Plotting sweeps

```bash
pip install matplotlib numpy
./plot_sweep.py results/<run>/sweep-read_bw.1.log -o sweep-read.png
./plot_sweep.py results/<run>/sweep-read_bw.1.log results/<run2>/sweep-write_bw.1.log   # overlay
./plot_sweep.py results/<run>/smr_bw.1.log --time                                      # x = hours
```

The x axis is disk position in GiB, derived by integrating throughput over time (the sweep jobs don't log offsets). Samples below 30% of the local rolling median are shaded red and printed with their positions; adjust with `--dip 0.5`.

## Finding bad blocks

The core suite is **not** a bad-block scan: it touches under 5% of an 8TB drive. What does find them:

| Method | Finds | Notes |
|---|---|---|
| SMART diff (printed by `run.sh`) | New reallocated / pending / uncorrectable sectors | Works for every mode; the most reliable signal |
| `sweep-read` | Unreadable sectors across the whole surface | `sweep.fio` sets `continue_on_error=all`, so fio keeps going and counts every error instead of stopping at the first. See `total_err` and `first_error` in `results.json`, plus `dmesg.txt` |
| `sweep-write` | Sectors the drive reallocates while being written | Writes never read back, so it shows up only as a SMART change |
| SMART long self-test | First failing LBA, found by the drive itself | No host load; run it while the drive is otherwise idle |
| `badblocks` | Every bad block, by number | Standard tool; see below |

### SMART long self-test

```bash
sudo smartctl -t long /dev/sdX        # starts in the background on the drive
sudo smartctl -c /dev/sdX | grep -A1 'Extended self-test'   # drive's own time estimate
sudo smartctl -l selftest /dev/sdX    # result; "Completed without error" is a pass
```

Expect roughly 10-15 hours on an 8TB drive. It is non-destructive. Avoid heavy I/O while it runs, and don't let the drive spin down (`smartctl -s standby,off`, or disable power management, if it keeps aborting).

### badblocks

Run these in tmux on an **unmounted** drive. Always pass `-b 4096`: the default 1024-byte block size overflows on drives this large. The 32-bit block counter means 4096 covers up to 16TB; use `-b 8192` above that. `-c 65535` tests many blocks at once and is much faster than the default. `-o` writes the bad block list to a file.

```bash
# Read-only scan (safe; about one sweep-read)
sudo badblocks -b 4096 -c 65535 -sv -o badblocks.txt /dev/sdX

# Destructive, single pattern: write + read back (DESTRUCTIVE)
sudo badblocks -b 4096 -c 65535 -wsv -t 0x00 -o badblocks.txt /dev/sdX

# Destructive, full default 4-pattern test (0xaa, 0x55, 0xff, 0x00) (DESTRUCTIVE)
sudo badblocks -b 4096 -c 65535 -wsv -o badblocks.txt /dev/sdX

# Non-destructive read-write (keeps data, but slow; don't interrupt it)
sudo badblocks -b 4096 -c 65535 -nsv -o badblocks.txt /dev/sdX
```

Estimated completion times for **8TB**, assuming about 150 MB/s average across the disk (about 15 hours per full pass). These are estimates from that arithmetic, not measurements; scale them for your drive's real sweep speed:

| Mode | Full passes | Estimated time |
|---|---|---|
| Read-only (`-sv`) | 1 read | about 12-20 hours |
| Destructive, 1 pattern (`-wsv -t 0x00`) | 1 write + 1 read | about 25-40 hours |
| Non-destructive (`-nsv`) | 2 reads + 2 writes | about 2.5-3.5 days |
| Destructive, 4 patterns (`-wsv`) | 4 writes + 4 reads | about 4-7 days |

Times scale linearly with capacity, so a 4TB drive takes about half as long. Any block number in `badblocks.txt` means the drive has failing sectors. Compare against the SMART diff, and for a drive you depend on, treat it as a fail even if the drive reallocates them.

## Interpreting results

See `EXPECTED.md` for ranges. In short:

- **Fail:** verify error, new reallocated/pending/uncorrectable sectors, UDMA CRC count increase, kernel I/O errors.
- **Suspect:** dips of more than 30% within a zone during sweeps; p99.99 latency in the seconds.
- **SMR:** in `smr.fio`, IOPS starts high then drops to single digits with multi-second stalls.
- **Low across the board:** check SATA link speed, USB bridge limits, power management.

## Tips

- Drives under ~2TB: the `seqread-99pct` and `seqwrite-99pct` jobs in `hdd8tb.fio` (`offset=99%`, `size=20G`) would run past the end of the device. Change them to `offset=95%` or `size=10G`.
- Disable other disk activity while testing; results on a busy system are meaningless.
- Keep the I/O scheduler at `none` or `mq-deadline` for consistent numbers.
- Let the drive cool to a stable temperature before long runs; watch `smartctl -A` temperature during sweeps.
- USB enclosures often cap queue depth and hide SMART data. Use a direct SATA connection if possible.

## License

MIT. See [LICENSE](LICENSE).
