"""Diff route-level latency and errors across two HTTP trace files."""

import argparse
import json
import math
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class Samples:
    times: list[float] = field(default_factory=list)
    failures: int = 0

    def summary(self):
        n = len(self.times)
        # Nearest rank. For 20 observations the 19th sorted value is p95.
        return Summary(n, sorted(self.times)[math.ceil(0.95 * n) - 1], 100 * self.failures / n)


@dataclass(frozen=True)
class Summary:
    count: int
    p95_ms: float
    server_error_pct: float


def read(path):
    routes = defaultdict(Samples)
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                route, status, ms = item["route"], item["status"], item["ms"]
                if not isinstance(route, str) or not route.strip() or not route.isprintable():
                    raise ValueError("expected printable route")
                if type(status) is not int or not 100 <= status <= 599:
                    raise ValueError("invalid HTTP status")
                if type(ms) not in (int, float) or not math.isfinite(ms) or ms < 0:
                    raise ValueError("invalid duration")
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"{path}:{line_number}: {exc}") from exc
            row = routes[route.strip()]
            row.times.append(ms)
            row.failures += status >= 500
    if not routes:
        raise ValueError(f"{path}: no samples")
    return {k: v.summary() for k, v in routes.items()}


def compare(before, after, minimum=20, slowdown=25, errors=2):
    report = []
    for route in sorted(before.keys() | after.keys()):
        old, new = before.get(route), after.get(route)
        reasons = []
        if not new:
            reasons.append("missing route")
        elif not old:
            reasons.append("new route")
        elif min(old.count, new.count) < minimum:
            reasons.append("insufficient samples")
        else:
            if new.p95_ms > old.p95_ms * (1 + slowdown / 100) + 1e-9:
                reasons.append("p95 increase")
            if new.server_error_pct - old.server_error_pct > errors + 1e-9:
                reasons.append("5xx increase")
        state = (
            "review"
            if reasons and reasons[0] in ("new route", "insufficient samples")
            else "fail"
            if reasons
            else "pass"
        )
        report.append(
            {
                "route": route,
                "state": state,
                "reasons": reasons,
                "before": asdict(old) if old else None,
                "after": asdict(new) if new else None,
            }
        )
    return report


def describe(stats):
    if not stats:
        return "absent"
    return (
        f"{stats['count']} calls, {stats['p95_ms']:g} ms p95, {stats['server_error_pct']:.2f}% 5xx"
    )


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("baseline", type=Path)
    cli.add_argument("candidate", type=Path)
    cli.add_argument("--minimum", type=int, default=20, help="samples per route per file")
    cli.add_argument("--slowdown", type=float, default=25, help="allowed p95 increase in percent")
    cli.add_argument(
        "--errors", type=float, default=2, help="allowed 5xx increase in percentage points"
    )
    cli.add_argument("--json", action="store_true")
    args = cli.parse_args(argv)
    if args.minimum < 1 or not all(
        math.isfinite(n) and n >= 0 for n in (args.slowdown, args.errors)
    ):
        cli.error("use a positive sample count and nonnegative finite thresholds")
    try:
        rows = compare(
            read(args.baseline), read(args.candidate), args.minimum, args.slowdown, args.errors
        )
    except (ValueError, OSError) as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rows, indent=2, allow_nan=False))
    else:
        for row in rows:
            why = ", ".join(row["reasons"])
            print(f"{row['state'].upper():6} {row['route']}  {why}".rstrip())
            print(f"       {describe(row['before'])} -> {describe(row['after'])}")
    if any(r["state"] == "fail" for r in rows):
        return 1
    return 3 if any(r["state"] == "review" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
