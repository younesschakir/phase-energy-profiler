#!/usr/bin/env python3
"""
Per-phase statistics over the measured cycles: n, mean, sample standard
deviation, minimum, maximum and Student-t 95% confidence interval of the mean.

Input: phases_<label>.csv or logger_<label>.csv from capture_run.py
(columns cycle, phase, avg_mA, peak_mA, dur_ms, energy_mJ).

Usage:
  python energy_stats.py --phases logger_node.csv
  python energy_stats.py --phases logger_node.csv --names "wake,acquire,send"
      --exclude 4,17 --out-stats stats_node.csv

The confidence interval covers cycle-to-cycle variation only, and it assumes
independent cycles. It does not include the current-scale error of the rig.

The comparison with the camera-node energy model that this script used to make
is in versions of the repository before Zenodo v7 (tag v1.0-paper).
"""
import argparse
import sys

import numpy as np
import pandas as pd
from scipy import stats

SHORT_PHASE_MS = 10.0       # below this, report the energy as a bound


def phase_stats(df):
    rows = []
    for phase, g in df.groupby("phase"):
        e = g["energy_mJ"].to_numpy(float)
        n = len(e)
        sd = e.std(ddof=1) if n > 1 else np.nan
        half = stats.t.ppf(0.975, n - 1) * sd / np.sqrt(n) if n > 1 else np.nan
        rows.append({"phase": int(phase), "n": n,
                     "energy_mean_mJ": e.mean(), "energy_sd_mJ": sd,
                     "energy_min_mJ": e.min(), "energy_max_mJ": e.max(),
                     "ci95_lo_mJ": e.mean() - half, "ci95_hi_mJ": e.mean() + half,
                     "dur_mean_ms": g["dur_ms"].mean(), "dur_sd_ms": g["dur_ms"].std(ddof=1),
                     "avg_mA": g["avg_mA"].mean(), "peak_mA": g["peak_mA"].max()})
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--phases", required=True, help="CSV written by capture_run.py")
    ap.add_argument("--names", help="comma-separated phase names, phase 1 first")
    ap.add_argument("--exclude", help="comma-separated cycle numbers to leave out")
    ap.add_argument("--out-stats", default="stats.csv")
    a = ap.parse_args()

    df = pd.read_csv(a.phases)
    if a.exclude:
        drop = {int(x) for x in a.exclude.split(",")}
        df = df[~df["cycle"].isin(drop)]
        print(f"Excluded cycles: {sorted(drop)}")
    if df.empty:
        sys.exit("no phase rows to analyse")

    st = phase_stats(df)
    names = a.names.split(",") if a.names else []
    st.insert(1, "name", [names[p - 1].strip() if 0 < p <= len(names) else f"P{p}"
                          for p in st["phase"]])

    print(f"{df['cycle'].nunique()} cycles\n")
    print(f"{'Phase':<16}{'n':>4}{'mean mJ':>11}{'SD':>9}{'95% CI (mJ)':>23}{'ms':>10}")
    for r in st.itertuples():
        ci = f"[{r.ci95_lo_mJ:.4f}, {r.ci95_hi_mJ:.4f}]"
        flag = "  < 10 ms: bound" if r.dur_mean_ms < SHORT_PHASE_MS else ""
        print(f"{r.phase} {r.name:<14}{r.n:>4}{r.energy_mean_mJ:>11.4f}"
              f"{r.energy_sd_mJ:>9.4f}{ci:>23}{r.dur_mean_ms:>10.1f}{flag}")
    print(f"{'Sum of means':<20}{st['energy_mean_mJ'].sum():>11.4f}")
    if st["n"].nunique() > 1:
        print("WARNING: phases have different n: some cycles are incomplete")

    st.to_csv(a.out_stats, index=False, float_format="%.4f")
    print(f"\nsaved {a.out_stats}")


if __name__ == "__main__":
    main()
