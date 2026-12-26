#!/usr/bin/env python3
"""
Capture N complete phase-marked cycles from the D1 Mini / INA219 logger.

The logger streams `timestamp_ms,current_mA,voltage_V,power_mW,phase` at
500000 Bd. `phase` is 1..7 inside a cycle and 0 outside it. After each
cycle-end marker it also prints one line per phase:
`PHASE_CSV,cycle,phase,avg_mA,peak_mA,dur_ms,energy_mJ`.

Files written to <outdir>:
  samples_<label>.csv   every sample row received, unchanged
  phases_<label>.csv    per cycle and phase, computed here from the samples
  logger_<label>.csv    per cycle and phase, computed by the logger
                        (microsecond clock; use this one for phases < 10 ms)

phases_<label>.csv: energy = mean power x (t_last - t_first + dt), where dt is
the median sample interval of the capture. Versions of this script before
Zenodo v7 left out dt, which removed about 1 ms from every phase.

A cycle starts when the label changes to 1 and is complete when it returns to
0. The partial cycle at the start of the capture is skipped. The capture stops
after N complete cycles or at the timeout; an unfinished cycle is not written.

Usage:
  python capture_run.py <outdir> <cycles> <timeout_s> <label> [port]
  python capture_run.py <outdir> <cycles> <timeout_s> <label> --replay <log.txt>
  e.g. python capture_run.py runs 30 1200 node COM3
--replay processes a saved serial log instead of a port.
"""
import argparse
import os
import statistics
import sys
import time

HEADER = "cycle,phase,avg_mA,peak_mA,dur_ms,energy_mJ\n"


def parse_sample(line):
    """Return (t_ms, mA, V, mW, phase), or None if the line is not a sample row."""
    parts = line.split(",")
    if len(parts) != 5:
        return None
    try:
        return (float(parts[0]), float(parts[1]), float(parts[2]),
                float(parts[3]), int(parts[4]))
    except ValueError:
        return None


def parse_summary(line):
    """Return [phase, avg_mA, peak_mA, dur_ms, energy_mJ] from a PHASE_CSV line."""
    parts = line.split(",")
    if len(parts) != 7 or parts[0] != "PHASE_CSV":
        return None
    try:
        int(parts[1])
        return [int(parts[2])] + [float(x) for x in parts[3:]]
    except ValueError:
        return None


class CycleRecorder:
    """Splits the stream into complete cycles of labelled phases."""

    def __init__(self, ncycles):
        self.ncycles = ncycles
        self.cycles = []        # complete cycles: [(phase, [(t, mA, mW), ...]), ...]
        self.summaries = []     # logger summaries, one list per complete cycle
        self.intervals = []     # sample intervals inside phases, ms
        self.current = None     # cycle being recorded
        self.pending = []       # logger summaries of the cycle being recorded
        self.prev_phase = None
        self.prev_t = None

    @property
    def done(self):
        return len(self.cycles) >= self.ncycles

    def _close(self):
        self.cycles.append(self.current)
        self.summaries.append(self.pending)
        self.current, self.pending = None, []
        print(f"  cycle {len(self.cycles)}/{self.ncycles}")

    def add_summary(self, row):
        if self.current is not None:
            self.pending.append(row)

    def add_sample(self, t, mA, mW, phase):
        changed = phase != self.prev_phase
        if self.current is not None and changed and phase in (0, 1):
            self._close()       # 0 = cycle-end marker; 1 = the end marker was lost
            if self.done:
                return
        if phase == 1 and changed and self.prev_phase is not None:
            self.current, self.pending = [], []
        if self.current is not None:
            if changed:
                self.current.append((phase, []))
            else:
                self.intervals.append(t - self.prev_t)
            self.current[-1][1].append((t, mA, mW))
        self.prev_phase, self.prev_t = phase, t


def phase_rows(cycles, dt_ms):
    rows = []
    for number, cycle in enumerate(cycles, 1):
        for phase, samples in cycle:
            t = [s[0] for s in samples]
            mA = [s[1] for s in samples]
            mW = [s[2] for s in samples]
            dur = t[-1] - t[0] + dt_ms
            energy = sum(mW) / len(mW) * dur / 1000.0       # mW x ms / 1000 = mJ
            rows.append((number, phase, sum(mA) / len(mA), max(mA), dur, energy))
    return rows


def write_rows(path, rows):
    with open(path, "w", newline="") as f:
        f.write(HEADER)
        for c, ph, avg, peak, dur, energy in rows:
            f.write(f"{c},{ph},{avg:.3f},{peak:.3f},{dur:.1f},{energy:.4f}\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir")
    ap.add_argument("cycles", type=int)
    ap.add_argument("timeout_s", type=float)
    ap.add_argument("label")
    ap.add_argument("port", nargs="?", default="COM3")
    ap.add_argument("--replay", metavar="LOG", help="read a saved serial log, not a port")
    a = ap.parse_args()

    os.makedirs(a.outdir, exist_ok=True)
    path = {k: os.path.join(a.outdir, f"{k}_{a.label}.csv")
            for k in ("samples", "phases", "logger")}

    if a.replay:
        source = open(a.replay, "rb")
    else:
        import serial
        source = serial.Serial(a.port, 500000, timeout=1)

    rec = CycleRecorder(a.cycles)
    t0 = time.time()
    with source, open(path["samples"], "w", newline="") as fsamp:
        fsamp.write("timestamp_ms,current_mA,voltage_V,power_mW,phase\n")
        try:
            while not rec.done and time.time() - t0 < a.timeout_s:
                raw = source.readline()
                if not raw:
                    if a.replay:
                        break
                    continue
                line = raw.decode("ascii", errors="ignore").strip()
                sample = parse_sample(line)
                if sample:
                    fsamp.write(line + "\n")
                    t, mA, _, mW, phase = sample
                    rec.add_sample(t, mA, mW, phase)
                    continue
                summary = parse_summary(line)
                if summary:
                    rec.add_summary(summary)
        except KeyboardInterrupt:
            print("interrupted")

    if not rec.cycles:
        sys.exit("no complete cycle recorded: check the marker line and the cycle-end marker")

    dt_ms = statistics.median(rec.intervals)
    write_rows(path["phases"], phase_rows(rec.cycles, dt_ms))
    write_rows(path["logger"], [(n, *row) for n, rows in enumerate(rec.summaries, 1)
                                for row in rows])

    print(f"\n{len(rec.cycles)} complete cycles, sample interval {dt_ms:g} ms")
    if not rec.done:
        print(f"WARNING: stopped before {a.cycles} cycles were complete")
    sequences = [[ph for ph, _ in cycle] for cycle in rec.cycles]
    usual = max(sequences, key=sequences.count)
    for n, seq in enumerate(sequences, 1):
        if seq != usual:
            print(f"WARNING: cycle {n} has phases {seq}, most cycles have {usual}: exclude it")
    for n, rows in enumerate(rec.summaries, 1):
        if [r[0] for r in rows] != sorted(set(sequences[n - 1])):
            print(f"WARNING: cycle {n}: the logger summary does not match the stream")
    for p in path.values():
        print(f"saved {p}")


if __name__ == "__main__":
    main()
