"""Interactive time series of the existing window aggregates."""
import math
from datetime import datetime, time

from . import Windows


def plot_windows(plt, sessions, args, backend):
    from matplotlib.dates import DateFormatter
    from dateutil.tz import tzlocal

    windows = Windows(args.window, args.windows)
    data = backend.window_data(sessions, windows)
    if args.agent == "codex":
        data, _ = data
    elif args.agent == "bob":
        weeks, _ = data
        data = {key: (len(w["tasks"]), w["requests"], w["cost"],
                      w["cost"] / w["requests"]) for key, w in weeks.items()}
    rows = [(key, values) for key, values in sorted(data.items()) if windows.shown(key)]
    times = [datetime.combine(key, time.min).astimezone() if windows.calendar else key
             for key, _ in rows]
    fig, axes = plt.subplots(3, 1, sharex=True, figsize=(11, 8), layout="constrained")
    usage = "Recorded cost" if args.agent == "bob" else "Weighted tokens (legacy weights)"
    for ax, (index, label) in zip(axes, ((1, "Requests"), (2, usage), (3, usage + " / request"))):
        ax.plot(times,
                [values[index] if values[index] is not None else math.nan for _, values in rows],
                marker="o")
        if args.cut:
            ax.axvline(args.cut, color="C1", linestyle="--",
                       label=f"Split: {args.cut.isoformat()}")
        ax.set_ylabel(label)
        ax.grid(True, alpha=0.3)
        if not rows:
            ax.text(0.5, 0.5, "No matching windows", ha="center", transform=ax.transAxes)
    if args.cut:
        axes[0].legend()
    axes[-1].set_xlabel(f"Window start (local time), {windows.spec}")
    axes[-1].xaxis.set_major_formatter(DateFormatter(
        "%Y-%m-%d" if windows.calendar else "%Y-%m-%d\n%H:%M", tz=tzlocal()))
    fig.suptitle(f"aistats {args.agent} — unknown measurements appear as gaps")
    return fig


def show_graph(sessions, args, backend):
    try:
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise SystemExit("aistats --graph: matplotlib and a GUI toolkit are required: " + str(exc)) from exc
    try:
        fig = plot_windows(plt, sessions, args, backend)
        if fig.canvas.required_interactive_framework is None:
            plt.close(fig)
            raise SystemExit("aistats --graph: an interactive matplotlib GUI backend is required; "
                             "select an available backend with MPLBACKEND (for example TkAgg or QtAgg)")
        plt.show(block=True)
    except (ImportError, RuntimeError) as exc:
        raise SystemExit("aistats --graph: cannot open an interactive window: " + str(exc)) from exc
