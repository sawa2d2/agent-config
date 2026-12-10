"""Shared command-line and time-window semantics for agent usage statistics."""
import argparse
import json
import math
from importlib import import_module
import re
import statistics
import subprocess
from datetime import datetime, timedelta


def parse_time(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.astimezone()


def commit_time(ref, repo):
    out = subprocess.run(["git", "-C", repo, "show", "-s", "--format=%cI", ref],
                         capture_output=True, text=True, check=True).stdout.strip()
    return parse_time(out)


def window_spec(value):
    """argparse type: 'week' or a length such as 5h, 1day, 2d or 1week."""
    if re.fullmatch(r"[1-9][0-9]*day", value):
        value = value[:-3] + "d"
    if re.fullmatch(r"[1-9][0-9]*week", value):
        value = value[:-4] + "w"
    if value != "week" and not re.fullmatch(r"[1-9][0-9]*[hdw]", value):
        raise argparse.ArgumentTypeError(f"expected week or a length such as 5h, 2d, 1w: {value!r}")
    return value


class Windows:
    """Local calendar days/weeks or rolling hours; count=0 shows all windows."""

    def __init__(self, spec, count):
        self.spec, self.count = spec, count
        self.weekly = spec == "week"
        self.calendar = self.weekly or spec.endswith(("d", "w"))
        now = datetime.now().astimezone()
        if self.weekly:
            self.step, self.unit, self.heading, self.width = timedelta(weeks=1), "week", "week", 12
            today = now.date()
            self.first = today - timedelta(days=today.weekday(), weeks=count - 1)
        else:
            units = {"h": "hours", "d": "days", "w": "weeks"}
            self.step = timedelta(**{units[spec[-1]]: int(spec[:-1])})
            self.unit, self.heading, self.width = "window", "start", 18
            if self.calendar:
                # Date arithmetic keeps midnight boundaries intact across DST.
                self.end = now.date() + timedelta(days=1)
                if spec.endswith("w"):
                    self.end = now.date() + timedelta(days=7 - now.weekday())
            else:
                self.end = now
            self.first = self.end - self.step * count

    def key(self, time):
        """The week's Monday, or the start time of the window containing `time`."""
        if self.weekly:
            day = time.astimezone().date()
            return day - timedelta(days=day.weekday())
        if self.calendar:
            day = time.astimezone().date()
            return self.first + self.step * ((day - self.first) // self.step)
        return self.end - self.step * ((self.end - time) // self.step + 1)

    def shown(self, key):
        return not self.count or key >= self.first

    def label(self, key):
        label = (key.isoformat() if self.weekly else
                 f"{key.isoformat()} 00:00" if self.calendar else
                 key.astimezone().strftime('%Y-%m-%d %H:%M'))
        return f"{label:<{self.width}}"

    def previous(self, groups):
        """Daily comparisons skip absent/zero days, including hidden history."""
        if self.spec == "1d":
            keys = sorted(groups)
            return {key: groups[prev] for prev, key in zip(keys, keys[1:])}
        return {key: groups.get(key - self.step) for key in groups}

    def vs_prev(self):
        if self.spec == "1d":
            return ("vs prev  = this day / previous retained day * 100 [%] "
                    "(-: missing, unknown or zero baseline)\n"
                    "           days with zero usage are omitted; unknown usage is retained\n")
        u = self.unit
        return f"vs prev  = this {u} / previous {u} * 100 [%] (-: no previous {u}, or it was 0)\n"

    def column(self, item, event="started"):
        """Legend line defining the first column and what counts in it."""
        if self.weekly:
            return f"week     = Monday (local time) of the week each {item} {event}\n"
        end = ("next Monday at 00:00" if self.spec.endswith("w") else
               "tomorrow at 00:00" if self.calendar else "now")
        return (f"start    = start (local time) of each {self.spec} window, the last ending {end}; each\n"
                f"           request counts in the window of its timestamp, and each {item} in\n"
                f"           every window it has requests in\n")


def arguments():
    example = "aistats codex"
    examples = f"""\
--since/--until select sessions by start time (Bob: budget-owning task).
TIME is an ISO 8601 date or date-time; without an offset it is local time.
--project matches Claude's transcript directory, Codex's cwd or Bob's directory.
--json emits JSON Lines per session; --window/-w and splits affect text and graphs only.

examples:
  {example}                                  last 10 calendar days
  {example} --since 2026-10-01 --until 2026-11-01
                                             sessions started in October
  {example} --window 5h -w 6                 last six 5-hour windows
  {example} --split 2026-11-01T00:00Z        before/after a UTC time
  {example} --split-commit HEAD~3 --repo .   before/after a commit
  {example} --project my-repo --min-requests 3 --json
"""
    parser = argparse.ArgumentParser(description="Token and cost usage from local agent sessions.", epilog=examples,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("agent", choices=("claude", "bob", "codex"),
                        help="agent whose local usage records to read")
    parser.add_argument("--since", metavar="TIME",
                        help="only sessions starting at or after this ISO time")
    parser.add_argument("--until", metavar="TIME",
                        help="only sessions starting before this ISO time")
    split = parser.add_mutually_exclusive_group()
    split.add_argument("--split", help="ISO time dividing sessions into before/after")
    split.add_argument("--split-commit", metavar="REF",
                       help="split at the committer time of this git commit")
    parser.add_argument("--repo", default=".", help="repository for --split-commit (default: .)")
    parser.add_argument("--project", help="only project paths containing this substring")
    parser.add_argument("--min-requests", type=int, default=1,
                        help="skip sessions with fewer API requests (default: 1)")
    parser.add_argument("--window", type=window_spec, default="1day",
                        help="aggregation window: week (local, from Monday) or a length such as "
                             "5h (ending now), 2d (ending tomorrow at local 00:00), "
                             "1w/1week (ending next Monday at local 00:00); default: 1day (1d)")
    parser.add_argument("-w", "--windows", "--weeks", type=int,
                        help="windows shown without a split, including the current one "
                             "(0: all; default: 30, or 0 with --since/--until)")
    parser.add_argument("--json", action="store_true", help="print per-session rows as JSON")
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--sessions", action="store_true", help="Codex session profiling by request timestamp")
    profile.add_argument("--hourly", action="store_true", help="Codex local clock-hour profiling")
    parser.add_argument("--sort", choices=("start", "weighted", "per_req", "excess"), default="start")
    parser.add_argument("--top", type=int, help="limit profiling rows")
    parser.add_argument("--baseline", type=float, default=10000, help="reference weighted tokens per request")
    parser.add_argument("--graph", action="store_true",
                        help="open an interactive matplotlib window (optional dependency)")
    args = parser.parse_args()
    if args.windows is not None and args.windows < 0:
        parser.error("--windows must be nonnegative")
    if args.min_requests < 1:
        parser.error("--min-requests must be positive")
    try:
        args.since = parse_time(args.since) if args.since else None
        args.until = parse_time(args.until) if args.until else None
        args.cut = (parse_time(args.split) if args.split else
                    commit_time(args.split_commit, args.repo) if args.split_commit else None)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    if args.since and args.until and args.since >= args.until:
        parser.error("--since must precede --until")
    args.windows = (args.windows if args.windows is not None else
                    0 if args.since or args.until else 30)
    if args.sessions or args.hourly:
        if args.agent != "codex" or args.cut or args.graph:
            parser.error("profiling requires codex without split or graph")
    elif args.top is not None or args.sort != "start":
        parser.error("--top and --sort require profiling")
    if args.top is not None and args.top < 1:
        parser.error("--top must be positive")
    if not math.isfinite(args.baseline) or args.baseline < 0:
        parser.error("--baseline must be finite and nonnegative")
    return args


def selected(row, args):
    return (row["requests"] >= args.min_requests
            and (not args.since or row["start"] >= args.since)
            and (not args.until or row["start"] < args.until)
            and (not args.project or args.project in row.get("_project", row.get("project", ""))))


def print_json(sessions):
    # JSON Lines remain per-session data, independent of display windows/splits.
    for s in sessions:
        row = {k: v for k, v in s.items() if k != "request_times" and not k.startswith("_")}
        print(json.dumps({**row, "start": s["start"].isoformat()}))


def print_split(sessions, cut, metrics, legend):
    print(f"split at {cut.isoformat()}")
    print(legend)
    for name, rows in (("before", [s for s in sessions if s["start"] < cut]),
                       ("after", [s for s in sessions if s["start"] >= cut])):
        print(f"{name}: {len(rows)} sessions")
        if not rows:
            continue
        print(f"  {'metric':<19}{'unit':<10}{'mean':>12}{'stdev':>12}{'median':>12}")
        for metric, unit in metrics:
            values = [s.get(metric) for s in rows]
            if any(v is None for v in values):
                print(f"  {metric:<19}{unit:<10}{'unknown':>12}{'-':>12}{'-':>12}")
                continue
            mean = statistics.fmean(values)
            stdev = statistics.stdev(values) if len(values) > 1 else 0
            median = statistics.median(values)
            precision = 3 if unit == "recorded" else 0
            print(f"  {metric:<19}{unit:<10}{mean:>12,.{precision}f}"
                  f"{stdev:>12,.{precision}f}{median:>12,.{precision}f}")


def ratio(previous, current):
    """Current as a percentage of previous; unknown or zero baselines have no ratio."""
    if not previous or current is None or not math.isfinite(previous) or not math.isfinite(current):
        return "-"
    return f"{current / previous * 100:.1f}%"


def main():
    args = arguments()
    backend = import_module(f".{args.agent}", __package__)
    if args.sessions or args.hourly:
        print_profile(backend.read_sessions(), args, backend)
        return
    sessions = sorted((row for row in backend.read_sessions() if selected(row, args)),
                      key=lambda row: row["start"])
    if args.json:
        print_json(sessions)
    elif args.graph:
        from .graph import show_graph
        show_graph(sessions, args, backend)
    elif args.cut:
        print_split(sessions, args.cut, backend.SPLIT_ROWS, backend.SPLIT_LEGEND)
    else:
        backend.print_windows(sessions, Windows(args.window, args.windows))


def print_profile(sessions, args, backend):
    """Aggregate only requests inside the selected half-open time interval."""
    groups = {}
    since = args.since
    if since is None and args.until is None and args.windows:
        since = parse_time((datetime.now().astimezone().date() -
                            timedelta(days=args.windows - 1)).isoformat())
    for session in sessions:
        if args.project and args.project not in session.get("project", ""):
            continue
        records = [r for r in session["request_times"]
                   if (since is None or r["time"] >= since)
                   and (args.until is None or r["time"] < args.until)]
        if len(records) < args.min_requests:
            continue
        for r in records:
            key = (r["time"].astimezone().replace(minute=0, second=0, microsecond=0).isoformat()
                   if args.hourly else session["id"])
            group = groups.setdefault(key, {"records": [], "sessions": set(), "session": session})
            group["records"].append(r)
            group["sessions"].add(session["id"])
    rows = []
    for key, group in groups.items():
        records = group["records"]
        n = len(records)
        row = {k: backend.total(r[k] for r in records) for k in backend.METRICS}
        row.update(requests=n, sessions=len(group["sessions"]),
                   start=(key if args.hourly else min(r["time"] for r in records).isoformat()),
                   end=max(r["time"] for r in records).isoformat(),
                   models=sorted({r["model"] for r in records if r["model"]}),
                   unknown_model_requests=sum(r["model"] is None for r in records),
                   baseline=args.baseline)
        if not args.hourly:
            session = group["session"]
            row.update(id=key, project=session["project"],
                       session_start=session["start"].isoformat(),
                       parent_thread_id=session.get("parent_thread_id"))
            row.update(continuation_count_scope="whole_session", **{
                name: session[name] for name in ("continuation_messages",
                    "continuation_repeated_target_evidence", "continuation_unparsed_evidence")})
        row["per_req"] = row["weighted"] / n if row["weighted"] is not None else None
        row["excess"] = row["weighted"] - n * args.baseline if row["weighted"] is not None else None
        rows.append(row)
    if args.sort == "start":
        rows.sort(key=lambda r: parse_time(r["start"]))
    else:
        rows.sort(key=lambda r: (r[args.sort] is not None, r[args.sort] or 0), reverse=True)
    for row in rows[:args.top]:
        if args.json:
            print(json.dumps(row, ensure_ascii=False))
        else:
            print(row["start"], row.get("id", ""), "requests=" + str(row["requests"]),
                  "sessions=" + str(row["sessions"]),
                  " ".join(k + "=" + backend.display(row[k]) for k in
                           ("weighted", "per_req", "excess", "uncached", "cache_read", "output", "reasoning")),
                  "models=" + ",".join(row["models"]), row.get("project", ""),
                  *([" ".join(k + "=" + str(row[k]) for k in
                              ("continuation_count_scope", "continuation_messages",
                               "continuation_repeated_target_evidence", "continuation_unparsed_evidence"))]
                    if not args.hourly else []))
