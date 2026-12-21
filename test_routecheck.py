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
        self.assertEqual(Samples(list(range(20, 0, -1)), 1).summary(), Summary(20, 19, 5))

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
        self.assertEqual(compare(read(self.b), {"r": Summary(20, 1, 0)}, 1)[0]["state"], "fail")
