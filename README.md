# Routecheck

A dependency-free Python command-line tool for comparing two small HTTP traffic samples before a release. It compares each route separately so a fast read endpoint cannot hide a slower write endpoint.

## Reproduce a regression

Use Python 3.11 or newer. The example generator creates synthetic fixtures. The comparison deliberately exits with code 1.

```sh
python3 -m unittest -v
python3 example.py
python3 routecheck.py example/baseline.jsonl example/candidate.jsonl
```

```text
PASS   GET /events/{code}
       100 calls, 38 ms p95, 0.00% 5xx -> 100 calls, 38 ms p95, 0.00% 5xx
FAIL   POST /bookings  p95 increase, 5xx increase
       100 calls, 38 ms p95, 0.00% 5xx -> 100 calls, 73 ms p95, 4.00% 5xx
```

The example simulates a booking API. These are generated numbers, independent of any live service.

## Bring your own traces

Each line contains one JSON object. Supply normalized route templates and omit headers, user IDs, query strings and request bodies. Keep real logs outside version control.

```json
{"route":"GET /events/{code}","status":200,"ms":38.2}
```

```sh
python3 routecheck.py example/baseline.jsonl example/candidate.jsonl --slowdown 25 --errors 2 --minimum 20 --json
```

| Exit | Decision |
| --- | --- |
| 0 | All comparable routes pass |
| 1 | Missing route, p95 increase above the allowed percent, or 5xx increase above the allowed percentage points |
| 2 | Invalid arguments or unreadable, empty or malformed input |
| 3 | Review required for a new route or insufficient samples, with no harder failure |

A baseline p95 of zero permits only zero. The default thresholds are illustrative. Tune them to your latency targets. The 95th percentile uses nearest rank and includes all HTTP statuses. Only 500–599 count as server errors. Compare equivalent traffic mixes and load conditions.

## Tradeoffs

The parser reads one line at a time but keeps every duration to calculate exact percentiles. For N requests it uses O(N) space and at most O(N log N) sorting time. For continuous telemetry, consider bounded histograms and multiple comparison windows. This small release check alone cannot establish statistical significance or production reliability.

AI-assisted implementation. [Nine tests](test_routecheck.py) exercise thresholds, invalid rows, sparse traffic, status handling and exit codes.
