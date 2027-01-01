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
- `dmesg.txt`: kernel I/O errors mentioning the device
- fio bandwidth logs (`*_bw.N.log`) for sweep and SMR modes

## Plotting sweeps

```bash
pip install matplotlib numpy
./plot_sweep.py results/<run>/sweep-read_bw.1.log -o sweep-read.png
./plot_sweep.py results/<run>/sweep-read_bw.1.log results/<run2>/sweep-write_bw.1.log   # overlay
./plot_sweep.py results/<run>/smr_bw.1.log --time                                      # x = hours
```

The x axis is disk position in GiB, derived by integrating throughput over time (the sweep jobs don't log offsets). Samples below 30% of the local rolling median are shaded red and printed with their positions; adjust with `--dip 0.5`.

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
