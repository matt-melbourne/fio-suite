# Expected results (8TB HDD, CMR, SATA, write cache on)

Ballpark figures, not guarantees. Compare against the drive's datasheet and against sibling drives.

| Test | 7200 rpm | 5400 rpm |
|---|---|---|
| Seq read, outer (0%) | 200-260 MB/s | 150-200 MB/s |
| Seq read, middle (50%) | 150-190 MB/s | 110-150 MB/s |
| Seq read, inner (99%) | 100-140 MB/s | 70-100 MB/s |
| Seq write, outer / inner | about same as read | about same as read |
| Rand 4k read QD1 | 70-110 IOPS (~9-14 ms) | 55-85 IOPS (~12-18 ms) |
| Rand 4k read QD32 | 150-250 IOPS | 110-190 IOPS |
| Rand 4k write QD1 | 80-200 IOPS (cache helps) | 60-150 IOPS |
| Rand 4k write QD32 | 150-300 IOPS | 110-220 IOPS |
| Mixed 70/30 16k QD16 | 120-200 IOPS | 90-150 IOPS |
| Avg seek-dominated latency | ~4.2 ms rotational (half rev) + seek | ~5.6 ms rotational + seek |
| p99.9 latency, QD1 random | < ~60 ms | < ~80 ms |

Outer-to-inner throughput ratio should be roughly 1.8-2.2x on either spindle speed.

## Pass/fail signals

- **Fail:** any verify error, new reallocated/pending/uncorrectable sectors, UDMA CRC count increase, kernel I/O errors.
- **Suspect:** sequential throughput dips of >30% within a zone during sweeps; p99.99 latency in the seconds (bad sector retries).
- **SMR:** in `smr.fio`, IOPS starts high then falls to single digits with multi-second stalls. A CMR drive stays flat.
- **Not the drive:** if sequential results are far below these ranges on every test, check the SATA link speed, USB bridge limits, and power management.
