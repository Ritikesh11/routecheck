"""Diff route-level latency and errors across two HTTP trace files."""

import argparse
import gzip
import html
import json
import math
import sys
import tomllib
import zlib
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
        return Summary(
            n, sorted(self.times)[math.ceil(0.95 * n) - 1], 100 * self.failures / n
        )


@dataclass(frozen=True)
class Summary:
    count: int
    p95_ms: float
    server_error_pct: float


def read(path):
    routes = defaultdict(Samples)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                route, status, ms = item["route"], item["status"], item["ms"]
                if (
                    not isinstance(route, str)
                    or not route.strip()
                    or not route.isprintable()
                ):
                    raise ValueError("expected printable route")
                if type(status) is not int or not 100 <= status <= 599:
                    raise ValueError("invalid HTTP status")
                if type(ms) not in (int, float) or not math.isfinite(ms) or ms < 0:
                    raise ValueError("invalid duration")
            except (
                KeyError,
                TypeError,
                ValueError,
                OverflowError,
                RecursionError,
            ) as exc:
                raise ValueError(f"{path}:{line_number}: {exc}") from exc
            row = routes[route.strip()]
            row.times.append(ms)
            row.failures += status >= 500
    if not routes:
        raise ValueError(f"{path}: no samples")
    return {k: v.summary() for k, v in routes.items()}


def load_budgets(path):
    """Read explicit absolute limits for named routes. Reject typos instead of ignoring them."""
    with path.open("rb") as stream:
        config = tomllib.load(stream)
    routes = config.get("routes")
    if set(config) != {"routes"} or not isinstance(routes, dict) or not routes:
        raise ValueError(f"{path}: expected one or more route budget tables")
    for route, limits in routes.items():
        if not route or not route.isprintable() or route.strip() != route:
            raise ValueError(f"{path}: invalid route name")
        if not isinstance(limits, dict) or not limits:
            raise ValueError(f"{path}: missing limits for {route}")
        for key, value in limits.items():
            if key == "min_samples":
                if type(value) is not int or value < 1:
                    raise ValueError(f"{path}: invalid min_samples for {route}")
                continue
            if key not in {"p95_ms", "server_error_pct"}:
                raise ValueError(f"{path}: unknown budget {key!r} for {route}")
            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or value < 0
                or (key == "server_error_pct" and value > 100)
            ):
                raise ValueError(f"{path}: invalid {key} for {route}")
    return routes


def compare(before, after, minimum=20, slowdown=25, errors=2, budgets=None):
    report = []
    budgets = budgets or {}
    for route in sorted(before.keys() | after.keys() | budgets.keys()):
        old, new = before.get(route), after.get(route)
        limits = budgets.get(route, {})
        required = max(minimum, limits.get("min_samples", 1))
        review = []
        failures = []
        if not new:
            failures.append("missing route")
        elif not old:
            review.append("new route")
            if new.count < required:
                review.append("insufficient samples")
        elif min(old.count, new.count) < required:
            review.append("insufficient samples")
        else:
            threshold = old.p95_ms * (1 + slowdown / 100)
            if new.p95_ms > threshold and not math.isclose(
                new.p95_ms, threshold, rel_tol=1e-12
            ):
                failures.append("p95 increase")
            if new.server_error_pct - old.server_error_pct > errors + 1e-9:
                failures.append("5xx increase")

        # An absolute budget can catch a slow release even without a usable baseline.
        if new and new.count >= required:
            if "p95_ms" in limits and new.p95_ms > limits["p95_ms"]:
                failures.append("p95 budget")
            if (
                "server_error_pct" in limits
                and new.server_error_pct > limits["server_error_pct"]
            ):
                failures.append("5xx budget")
        if failures:
            state = "fail"
        elif review:
            state = "review"
        else:
            state = "pass"
        row = {
            "route": route,
            "state": state,
            "reasons": review + failures,
            "before": asdict(old) if old else None,
            "after": asdict(new) if new else None,
        }
        if "insufficient samples" in review:
            row["required_samples"] = required
        if limits:
            row["budget"] = limits
        report.append(row)
    return report


def describe(stats):
    if not stats:
        return "absent"
    return f"{stats['count']} calls, {stats['p95_ms']:g} ms p95, {stats['server_error_pct']:.2f}% 5xx"


def explain(row):
    limits = row.get("budget", {})
    labels = {
        "p95 budget": f"p95 over {limits.get('p95_ms')} ms",
        "5xx budget": f"5xx over {limits.get('server_error_pct')}%",
    }
    if "required_samples" in row:
        labels["insufficient samples"] = (
            f"need {row['required_samples']} calls per file"
        )
    return ", ".join(labels.get(reason, reason) for reason in row["reasons"])


def markdown(rows):
    counts = {
        s: sum(row["state"] == s for row in rows) for s in ("pass", "fail", "review")
    }
    print(
        f"## Routecheck · {counts['pass']} passed · {counts['fail']} failed · {counts['review']} to review"
    )
    print()
    print("| Route | Result | Calls | p95 (ms) | 5xx (%) | Reason |")
    print("| --- | --- | ---: | ---: | ---: | --- |")
    for row in rows:
        # Escape table separators and markup in trace-supplied route names.
        route = html.escape(row["route"]).replace("|", "&#124;")
        for symbol in ("*", "_", "[", "]", "~", chr(96), chr(92)):
            route = route.replace(symbol, f"&#{ord(symbol)};")
        cells = []
        for key, fmt in [("count", "d"), ("p95_ms", "g"), ("server_error_pct", ".2f")]:
            values = [
                format(stats[key], fmt) if stats else "—"
                for stats in (row["before"], row["after"])
            ]
            cells.append(" → ".join(values))
        print(
            f"| <code>{route}</code> | {row['state'].upper()} | "
            + " | ".join(cells)
            + f" | {explain(row) or '—'} |"
        )


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("baseline", type=Path)
    cli.add_argument("candidate", type=Path)
    cli.add_argument(
        "--minimum", type=int, default=20, help="samples per route per file"
    )
    cli.add_argument(
        "--slowdown", type=float, default=25, help="allowed p95 increase in percent"
    )
    cli.add_argument(
        "--errors",
        type=float,
        default=2,
        help="allowed 5xx increase in percentage points",
    )
    cli.add_argument(
        "--budgets", type=Path, help="TOML file with absolute per-route limits"
    )
    outputs = cli.add_mutually_exclusive_group()
    outputs.add_argument("--json", action="store_true")
    outputs.add_argument(
        "--markdown", action="store_true", help="emit a CI summary table"
    )
    outputs.add_argument(
        "--html", action="store_true", help="emit a standalone HTML report"
    )
    cli.add_argument("--label", help="short description for an HTML report")
    args = cli.parse_args(argv)
    if args.label is not None and (
        not args.html or not args.label.strip() or not args.label.isprintable()
    ):
        cli.error("--label requires --html and printable, nonempty text")
    if args.minimum < 1 or not all(
        math.isfinite(n) and n >= 0 for n in (args.slowdown, args.errors)
    ):
        cli.error("use a positive sample count and nonnegative finite thresholds")
    try:
        rows = compare(
            read(args.baseline),
            read(args.candidate),
            args.minimum,
            args.slowdown,
            args.errors,
            load_budgets(args.budgets) if args.budgets else None,
        )
    except (
        ValueError,
        OSError,
        EOFError,
        zlib.error,
        OverflowError,
        RecursionError,
    ) as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rows, indent=2, allow_nan=False))
    elif args.html:
        from report import render

        print(render(rows, args.minimum, args.slowdown, args.errors, args.label))
    elif args.markdown:
        markdown(rows)
    else:
        for row in rows:
            why = explain(row)
            print(f"{row['state'].upper():6} {row['route']}  {why}".rstrip())
            print(f"       {describe(row['before'])} -> {describe(row['after'])}")
    if any(r["state"] == "fail" for r in rows):
        return 1
    return 3 if any(r["state"] == "review" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
