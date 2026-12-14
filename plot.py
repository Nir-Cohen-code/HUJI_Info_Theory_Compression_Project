"""Scatter plot: compression ratio (up = better) vs. time of the slower direction (left = faster).
One panel per sample plus an 'ALL SAMPLES' panel (the competition metric). Hollow = reference."""
import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

MARKERS = "osD^vPX*<>"
MIN_T = 1e-4  # keep instant (C) codecs visible on the log axis


def plot(rows, sizes, path, limit_s=5.0):
    rows = [r for r in rows if all(x["ok"] for x in r[1].values())]  # failures are in the table only
    rows.sort(key=lambda r: sum(x["size"] for x in r[1].values()))
    panels = list(sizes) + ["ALL SAMPLES"]
    ncols = min(3, len(panels))
    nrows = math.ceil(len(panels) / ncols)
    fig, axes = plt.subplots(nrows, ncols, figsize=(5.2 * ncols, 4.2 * nrows), squeeze=False)
    cmap = plt.get_cmap("tab10")

    for p, ax in zip(panels, axes.flat):
        pts = []
        for i, (s, res, _) in enumerate(rows):
            vals = list(res.values()) if p == "ALL SAMPLES" else [res[p]]
            n = sum(sizes.values()) if p == "ALL SAMPLES" else sizes[p]
            x = max(MIN_T, max(max(v["enc"], v["dec"]) for v in vals))
            y = n / sum(v["size"] for v in vals)
            c = cmap(i % 10)
            ax.scatter(x, y, s=55, marker=MARKERS[i // 10 % len(MARKERS)], zorder=3,
                       facecolors="none" if s.reference else c, edgecolors=c, linewidths=1.5,
                       label=f"{s.name}  ({sum(v['size'] for v in res.values()):,} B)")
            if not s.reference:
                pts.append((x, y))
        if p == "ALL SAMPLES" and pts:  # Pareto front of shippable schemes
            front, best = [], 0
            for x, y in sorted(pts):
                if y > best:
                    front.append((x, y))
                    best = y
            ax.step(*zip(*front), where="post", color="grey", lw=1, ls=":", zorder=2)
        ax.axvline(limit_s, color="red", ls="--", lw=1)
        ax.set_xscale("log")
        ax.set_title(f"{p}  ({(sum(sizes.values()) if p == 'ALL SAMPLES' else sizes[p]):,} B)")
        ax.set_xlabel("max(encode, decode) seconds")
        ax.set_ylabel("compression ratio")
        ax.grid(True, which="both", alpha=0.3)

    for ax in list(axes.flat)[len(panels):]:
        ax.axis("off")
    handles, labels = axes.flat[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="center left", bbox_to_anchor=(1.0, 0.5),
               title="scheme  (total bytes, best first)", frameon=False)
    fig.suptitle("Compression ratio (higher = better) vs. speed (left = faster).  "
                 "Red: 5 s limit.  Hollow: reference only.  Dotted: Pareto front.")
    fig.tight_layout()
    fig.savefig(path, dpi=120, bbox_inches="tight")
    plt.close(fig)
