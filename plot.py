"""Scatter plot of compression ratio vs. speed for every scheme.

Y: compression ratio (up = better). X: time of the slower direction,
encode or decode (left = faster). One panel per sample plus an
'ALL SAMPLES' panel (the competition metric). Hollow = reference only.
"""
# matplotlib's own type stubs leave **kwargs untyped, so every call that
# passes styling keywords is "partially unknown" in strict mode.
# pyright: reportUnknownMemberType=false
from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING

from matplotlib import colormaps
from matplotlib.figure import Figure

if TYPE_CHECKING:
    from matplotlib.axes import Axes

    from bench import Result, Row

MARKERS = "osD^vPX*<>"
MIN_T = 1e-4  # keep instant (C) codecs visible on the log axis
ALL = "ALL SAMPLES"


def point(results: list[Result], original: int) -> tuple[float, float]:
    """(slowest direction in seconds, compression ratio) of results."""
    x = max(max(r["enc"], r["dec"]) for r in results)
    return max(MIN_T, x), original / sum(r["size"] for r in results)


def pareto(ax: Axes, pts: list[tuple[float, float]]) -> None:
    """Draw the front: points that no faster point compresses better."""
    front: list[tuple[float, float]] = []
    for x, y in sorted(pts):
        if not front or y > front[-1][1]:
            front.append((x, y))
    xs, ys = zip(*front)
    ax.step(xs, ys, where="post", color="grey", lw=1, ls=":", zorder=2)


def panel(ax: Axes, rows: list[Row], sizes: dict[str, int], name: str,
          limit_s: float) -> None:
    """Draw one panel: a single sample, or ALL for the totals."""
    original = sum(sizes.values()) if name == ALL else sizes[name]
    cmap = colormaps["tab10"]
    pts: list[tuple[float, float]] = []
    for i, row in enumerate(rows):
        res = row.results
        x, y = point(list(res.values()) if name == ALL else [res[name]],
                     original)
        color = cmap(i % 10)
        total = sum(r["size"] for r in res.values())
        ax.scatter(
            x, y, s=55, marker=MARKERS[i // 10 % len(MARKERS)], zorder=3,
            facecolors="none" if row.scheme.reference else color,
            edgecolors=color, linewidths=1.5,
            label=f"{row.scheme.name}  ({total:,} B)",
        )
        if not row.scheme.reference:
            pts.append((x, y))
    if name == ALL and pts:
        pareto(ax, pts)
    ax.axvline(limit_s, color="red", ls="--", lw=1)
    ax.set_xscale("log")
    ax.set_title(f"{name}  ({original:,} B)")
    ax.set_xlabel("max(encode, decode) seconds")
    ax.set_ylabel("compression ratio")
    ax.grid(True, which="both", alpha=0.3)


def plot(rows: list[Row], sizes: dict[str, int], path: Path,
         limit_s: float) -> None:
    """Save the comparison figure to path.

    Failed schemes are skipped (they show in the leaderboard).
    """
    rows = [r for r in rows if r.total() is not None]
    rows.sort(key=lambda r: r.total() or 0)
    names = [*sizes, ALL]
    ncols = min(3, len(names))
    nrows = math.ceil(len(names) / ncols)
    fig = Figure(figsize=(5.2 * ncols, 4.2 * nrows))
    axes = [fig.add_subplot(nrows, ncols, i + 1) for i in range(len(names))]
    for name, ax in zip(names, axes):
        panel(ax, rows, sizes, name, limit_s)

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="center left",
               bbox_to_anchor=(1.0, 0.5), frameon=False,
               title="scheme  (total bytes, best first)")
    fig.suptitle("Compression ratio (higher = better) vs. speed "
                 f"(left = faster).  Red: {limit_s:g} s limit.  "
                 "Hollow: reference only.  Dotted: Pareto front.")
    fig.tight_layout()
    fig.savefig(path, dpi=120, bbox_inches="tight")
