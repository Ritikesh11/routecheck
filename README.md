# Routecheck

[![CLI tests](https://github.com/Ritikesh11/routecheck/actions/workflows/test.yml/badge.svg)](https://github.com/Ritikesh11/routecheck/actions/workflows/test.yml) · [Interactive example](https://ritikesh11.github.io/#routecheck)

Routecheck compares HTTP traces before and after a software change. It checks latency and server errors per route, so fast reads cannot hide slow writes. Use it from a terminal or as a CI release check. It runs on Python 3.11+ with no third-party dependencies.

## Reproduce a regression

```sh
python3 -m unittest -v
python3 example.py
python3 routecheck.py example/baseline.jsonl example/candidate.jsonl --markdown
```

The generator creates synthetic traffic for two booking API routes. The last command deliberately exits with code 1.

| Route | Result | Calls | p95 (ms) | 5xx (%) | Reason |
| --- | --- | ---: | ---: | ---: | --- |
| `GET /events/{code}` | PASS | 100 → 100 | 38 → 38 | 0.00 → 0.00 | — |
| `POST /bookings` | FAIL | 100 → 100 | 38 → 73 | 0.00 → 4.00 | p95 increase, 5xx increase |

## Open an offline report

[View the synthetic example](https://ritikesh11.github.io/routecheck-report.html). To generate the same report, run `python3 example.py` first, then run the following command. It returns 1 because the write route fails.

```sh
python3 routecheck.py example/baseline.jsonl example/candidate.jsonl \
  --budgets budgets.toml --html --label "Synthetic workshop traffic · 100 requests per route and release" > report.html
```

Open `report.html` in a browser. It works without a server, scripts or external assets. Failures appear first. Use **Failed or under review** to hide passing routes in a mixed report. Printing includes every route. Each pair of latency bars shares a scale within its route. Look at the numbers when comparing across routes.

Reports contain route names, aggregate metrics, thresholds and your optional label. They omit local paths and individual requests. Keep sensitive route names and labels out of shared reports.

## Catch a slow baseline

Two equally slow releases can pass a relative comparison. Give important routes absolute limits in [budgets.toml](budgets.toml) to catch that case too.

```toml
[routes."POST /bookings"]
min_samples = 50
p95_ms = 60
server_error_pct = 2
```

```sh
# Same file on both sides. No regression, but the candidate still exceeds both limits.
python3 routecheck.py example/candidate.jsonl example/candidate.jsonl --budgets budgets.toml
```

A route can set any combination of `p95_ms`, `server_error_pct` and `min_samples`. The effective minimum is the larger of the CLI minimum and the route’s positive integer floor. With this example and the default CLI flags, 49 candidate writes require review. At 50 writes the candidate must meet both absolute limits, even when there are too few baseline calls to compare.

Names match exactly. Declaring a budget makes that route required in the candidate, even when neither file contains it. Unknown keys and invalid limits are input errors. Limits are inclusive.

## Bring your own traces

For real local calls, [Seatline’s disposable workshop](https://github.com/Ritikesh11/seatline#compare-two-workshop-runs) produces compatible purchase, cancellation and availability traces. You can also use your own application.

Supply one JSON object per line, in UTF-8 JSONL or gzip-compressed `.gz` files. Use normalized route templates. Omit headers, user IDs, query strings and request bodies. Keep real logs outside version control.

```json
{"route":"GET /events/{code}","status":200,"ms":38.2}
```

```sh
python3 routecheck.py example/baseline.jsonl example/candidate.jsonl \
  --slowdown 25 --errors 2 --minimum 20 --budgets budgets.toml --json
```

- `--slowdown 25` allows a 25% increase in p95 from the baseline. If baseline p95 is zero, only zero passes.
- `--errors 2` allows the server error rate to rise by two **percentage points**. An increase from 1% to 3% passes.
- `--minimum 20` sets a default floor of 20 samples per file for relative checks. Absolute limits use the candidate count alone. A new route with enough samples can still fail its budget.
- Use plain text by default, `--json` for a list of per-route records `--markdown` for a summary table or `--html` for a browser report. All formats use the same exit codes.

| Exit | Decision |
| --- | --- |
| 0 | All compared routes pass |
| 1 | A required route is missing or a relative or absolute limit was exceeded |
| 2 | Arguments, config or traces are invalid, unreadable or empty |
| 3 | A new route or insufficient samples need review, with no failures |

## GitHub Actions

After collecting comparable traces, use this step to write the job summary and preserve the exit status. Only a pass is green. The [repository workflow](.github/workflows/test.yml) also tests the expected failure on synthetic data.

```yaml
- name: Compare HTTP routes
  run: |
    python routecheck.py baseline.jsonl.gz candidate.jsonl.gz \
      --budgets budgets.toml --markdown >> "$GITHUB_STEP_SUMMARY"
```

## How to interpret the result

The 95th percentile uses nearest rank and includes all HTTP statuses. Only 500–599 count as server errors. Compare similar workloads and time windows. Default thresholds are illustrative. This check cannot establish statistical significance.

The parser streams input lines but retains durations to calculate exact percentiles. For N calls, memory is O(N) and sorting takes at most O(N log N) time. For continuous telemetry, consider bounded histograms and multiple comparison windows.

AI-assisted implementation. [Tests](test_routecheck.py) cover thresholds, compressed traces, config validation, HTML, Markdown, sparse traffic, status handling and exit codes.
