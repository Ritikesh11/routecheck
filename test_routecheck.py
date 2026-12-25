import gzip
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from example import generate
from routecheck import Samples, Summary, compare, main, read


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        generate(root)
        self.a, self.b = root / "baseline.jsonl", root / "candidate.jsonl"

    def test_nearest_rank(self):
        self.assertEqual(
            Samples(list(range(20, 0, -1)), 1).summary(), Summary(20, 19, 5)
        )

    def test_example(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main([str(self.a), str(self.b), "--json"]), 1)
        passed, failed = json.loads(out.getvalue())
        self.assertEqual(passed["state"], "pass")
        self.assertEqual(failed["reasons"], ["p95 increase", "5xx increase"])
        self.assertEqual(failed["after"]["p95_ms"], 73)

    def test_boundaries_inclusive(self):
        row = compare({"a": Summary(100, 40, 1)}, {"a": Summary(100, 50, 3)})[0]
        self.assertEqual(row["state"], "pass")

    def test_disjoint_routes(self):
        x = Summary(30, 2, 0)
        missing, new = compare({"a": x}, {"b": x})
        self.assertEqual((missing["state"], new["state"]), ("fail", "review"))

    def test_cli_pass_and_review(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main([str(self.a), str(self.a)]), 0)
            self.assertEqual(main([str(self.a), str(self.b), "--minimum", "101"]), 3)

    def test_fail_overrides_review(self):
        self.b.write_text('{"route":"new","ms":1,"status":200}')
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main([str(self.a), str(self.b)]), 1)

    def test_malformed_input(self):
        for item in [
            None,
            {},
            {"status": True, "route": "r", "ms": 0},
            {"status": 600, "route": "r", "ms": 1},
            {"status": 200, "route": "r", "ms": float("nan")},
            {"status": 200, "route": "r", "ms": -1},
            {"status": 200, "route": " ", "ms": 10},
        ]:
            self.b.write_text("\n" + json.dumps(item))
            with self.assertRaisesRegex(ValueError, "candidate.jsonl:2:"):
                read(self.b)

    def test_empty_file(self):
        self.b.write_text("")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main([str(self.a), str(self.b)]), 2)

    def test_zero_and_4xx(self):
        self.b.write_text('{"route":"r","ms":0,"status":404}')
        self.assertEqual(read(self.b)["r"], Summary(1, 0, 0))
        self.assertEqual(
            compare(read(self.b), {"r": Summary(20, 1, 0)}, 1)[0]["state"], "fail"
        )

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([str(x) for x in args])
        return code, out.getvalue(), err.getvalue()

    def test_absolute_limits_find_existing_issue(self):
        config = self.a.with_suffix(".toml")
        config.write_text(
            '[routes."POST /bookings"]\np95_ms = 60\nserver_error_pct = 2'
        )
        code, out, err = self.run_cli(self.b, self.b, "--budgets", config, "--json")
        self.assertEqual((code, err), (1, ""))
        passed, failed = json.loads(out)
        self.assertNotIn("budget", passed)
        self.assertEqual(failed["budget"], {"p95_ms": 60, "server_error_pct": 2})
        self.assertEqual(failed["reasons"], ["p95 budget", "5xx budget"])

    def test_absolute_limits_are_inclusive(self):
        snapshot = {"r": Summary(100, 60, 2)}
        budget = {"r": {"p95_ms": 60, "server_error_pct": 2}}
        self.assertEqual(
            compare(snapshot, snapshot, budgets=budget)[0]["state"], "pass"
        )

    def test_required_route_absent_from_both_inputs(self):
        budget = {"r": {"p95_ms": 60}}
        self.assertEqual(compare({}, {}, budgets=budget)[0]["state"], "fail")

    def test_review_and_budget_precedence(self):
        budget = {"r": {"p95_ms": 60}}
        sparse, full = {"r": Summary(10, 80, 0)}, {"r": Summary(20, 80, 0)}
        self.assertEqual(compare(full, sparse, budgets=budget)[0]["state"], "review")
        for baseline in ({}, sparse):
            row = compare(baseline, full, budgets=budget)[0]
            self.assertEqual(row["state"], "fail")
            self.assertIn("p95 budget", row["reasons"])

    def test_budget_errors(self):
        config = self.a.with_suffix(".toml")
        for raw in [
            "",
            "[routes]",
            "[unrelated]",
            "[routes.r]",
            "routes = 3",
            "[routes.r]\np95_ms = -1",
            "[routes.r]\np95_ms = nan",
            "[routes.r]\np95_ms = true",
            "[routes.r]\nserver_error_pct = 110",
            "[routes.r]\np59_ms = 2",
            '[routes." "]\np95_ms = 1',
            "[routes",
        ]:
            with self.subTest(config=raw):
                config.write_text(raw)
                code, out, err = self.run_cli(self.a, self.b, "--budgets", config)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("Input error", err)

    def test_markdown(self):
        code, out, err = self.run_cli(self.a, self.b, "--markdown")
        self.assertEqual((code, err), (1, ""))
        self.assertIn("1 passed · 1 failed · 0 to review", out)
        self.assertIn("38 → 73", out)
        self.assertIn("0.00 → 4.00", out)

    def test_markdown_route_escaping(self):
        self.a.write_text(
            json.dumps({"route": "GET /<b>|[x](a)", "status": 200, "ms": 1})
        )
        code, out, _ = self.run_cli(self.a, self.a, "--markdown")
        self.assertEqual(code, 3)
        self.assertNotIn("<b>", out)
        self.assertNotIn("[x]", out)
        self.assertIn("&#124;", out)
        self.assertEqual(out.splitlines()[-1].count("|"), 7)

    def test_gzip_matches_plain_text(self):
        compressed = self.a.with_suffix(".jsonl.gz")
        compressed.write_bytes(gzip.compress(self.a.read_bytes()))
        self.assertEqual(read(compressed), read(self.a))
        self.assertEqual(self.run_cli(compressed, self.a)[0], 0)

    def test_corrupt_gzip_is_input_error(self):
        broken = self.a.with_suffix(".gz")
        for payload in [b"broken", gzip.compress(self.a.read_bytes())[:-5]]:
            broken.write_bytes(payload)
            self.assertEqual(self.run_cli(self.a, broken)[0], 2)

    def test_zero_latency_is_strict(self):
        row = compare({"r": Summary(20, 0, 0)}, {"r": Summary(20, 1e-12, 0)})[0]
        self.assertEqual(row["state"], "fail")

    def test_json_and_markdown_are_exclusive(self):
        with self.assertRaises(SystemExit) as error:
            self.run_cli(self.a, self.b, "--json", "--markdown")
        self.assertEqual(error.exception.code, 2)

    def test_html_failure_is_first_and_has_correct_limits(self):
        code, out, err = self.run_cli(
            self.a,
            self.b,
            "--html",
            "--budgets",
            Path(__file__).with_name("budgets.toml"),
        )
        self.assertEqual((code, err), (1, ""))
        self.assertTrue(out.startswith("<!doctype html>"))
        self.assertLess(out.index("POST /bookings"), out.index("GET /events"))
        self.assertIn("1 failed · 0 to review · 1 passed", out)
        self.assertIn("50 calls per file", out)
        self.assertIn("p95 ≤ 60 ms", out)
        self.assertIn("5xx ≤ 2%", out)
        self.assertIn("73 ms", out)
        self.assertIn("38 ms", out)
        self.assertIn("4.00% 5xx", out)
        self.assertIn("Failed or under review", out)
        self.assertNotIn(str(self.a.parent), out)

    def test_html_escapes_route_and_label(self):
        self.a.write_text(json.dumps({"route": "GET /<b> & x", "status": 200, "ms": 0}))
        code, out, err = self.run_cli(
            self.a,
            self.a,
            "--minimum",
            "1",
            "--html",
            "--label",
            "v1 < v2 & <script>bad",
        )
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("<script", out)
        self.assertNotIn("https://", out)
        self.assertIn("GET /&lt;b&gt; &amp; x", out)
        self.assertIn("v1 &lt; v2 &amp; &lt;script&gt;bad", out)
        self.assertIn("width:0.000%", out)
        self.assertIn("Release check passed", out)
        self.assertNotIn("Failed or under review", out)

    def test_html_review_and_missing_data(self):
        code, out, _ = self.run_cli(self.a, self.b, "--html", "--minimum", 101)
        self.assertEqual(code, 3)
        self.assertIn("Review needed", out)
        self.assertIn("101 calls per file", out)
        self.b.write_text('{"route":"GET /new","status":200,"ms":1}')
        code, out, _ = self.run_cli(self.a, self.b, "--html")
        self.assertEqual(code, 1)
        self.assertIn("2 failed · 1 to review · 0 passed", out)
        self.assertIn("Missing from candidate", out)
        self.assertIn("No baseline", out)
        self.assertIn("No data", out)

    def test_html_input_error_has_no_partial_output(self):
        self.b.write_text("invalid")
        code, out, err = self.run_cli(self.a, self.b, "--html")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("Input error", err)

    def test_html_flag_validation(self):
        for flags in [
            ["--html", "--json"],
            ["--markdown", "--html"],
            ["--label", "v1"],
            ["--html", "--label", " "],
            ["--html", "--label", "a\nb"],
        ]:
            with self.subTest(flags=flags), self.assertRaises(SystemExit) as error:
                self.run_cli(self.a, self.b, *flags)
            self.assertEqual(error.exception.code, 2)

    def test_route_minimum_only_raises_the_global_floor(self):
        config = self.a.with_suffix(".toml")
        config.write_text('[routes."POST /bookings"]\nmin_samples=101\np95_ms=60')
        code, out, _ = self.run_cli(self.a, self.b, "--json", "--budgets", config)
        read_route, write_route = json.loads(out)
        self.assertEqual(
            (code, read_route["state"], write_route["state"]), (3, "pass", "review")
        )
        self.assertEqual(write_route["required_samples"], 101)
        self.assertEqual(write_route["reasons"], ["insufficient samples"])
        config.write_text('[routes."POST /bookings"]\nmin_samples=100')
        self.assertEqual(self.run_cli(self.a, self.b, "--budgets", config)[0], 1)
        code, out, _ = self.run_cli(
            self.a, self.b, "--budgets", config, "--minimum", 150
        )
        self.assertEqual(code, 3)
        self.assertIn("need 150 calls per file", out)

    def test_budget_only_requires_candidate_to_meet_floor(self):
        budget = {"a": {"min_samples": 50, "p95_ms": 65}}
        small, full = {"a": Summary(49, 80, 0)}, {"a": Summary(50, 80, 0)}
        self.assertEqual(compare(full, small, budgets=budget)[0]["state"], "review")
        row = compare(small, full, budgets=budget)[0]
        self.assertEqual(row["state"], "fail")
        self.assertEqual(row["reasons"], ["insufficient samples", "p95 budget"])

    def test_invalid_route_minimum(self):
        config = self.a.with_suffix(".toml")
        for value in ["true", "1.5", "0", "-1", '"1"']:
            config.write_text(f"[routes.a]\nmin_samples={value}")
            code, out, err = self.run_cli(self.a, self.b, "--budgets", config)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("invalid min_samples", err)
