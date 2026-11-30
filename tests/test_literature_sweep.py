#!/usr/bin/env python3
"""Offline literature sweep: flags likely-resolved catalog entries without touching any status."""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tools"))

import literature_sweep as ls  # noqa: E402


class TitleHeuristics(unittest.TestCase):
    def test_resolution_titles(self) -> None:
        for t in ("A proof of the Kahn–Kalai conjecture", "A counterexample to the Hirsch Conjecture",
                  "The ternary Goldbach conjecture is true", "Induced subgraphs of hypercubes and a proof of the Sensitivity Conjecture",
                  "Solution to an open problem on the closeness of graphs"):
            self.assertIsNotNone(ls.classify_title(t), t)

    def test_open_question_titles(self) -> None:
        for t in ("Riemann hypothesis", "Goldbach's conjecture", "Do early dark energy models resolve the Hubble tension?",
                  "Towards a proof of the Jacobian conjecture", "Some open problems on permutation patterns",
                  "Partial progress on the Erdős–Hajnal conjecture"):
            self.assertIsNone(ls.classify_title(t), t)

    def test_wikipedia_recently_solved_item(self) -> None:
        self.assertTrue(ls.WIKI_SOLVED_ITEM.search("Kahn–Kalai conjecture (Jinyoung Park and Huy Tuan Pham, 2022)."))
        self.assertFalse(ls.WIKI_SOLVED_ITEM.search("Goldbach's conjecture"))


class Sweep(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.report = ls.run()
        cls.by_id = {r["problem_id"]: r for r in cls.report["candidates"]}

    def test_known_famous_resolutions_are_flagged(self) -> None:
        self.assertEqual(self.by_id["MATH-10362"]["confidence"], "high")  # Riemann hypothesis (Alpöge, Lean, 2026)

    def test_open_generalizations_are_not_flagged_by_the_curated_list(self) -> None:
        for pid in ("MATH-10360", "MATH-10366"):  # extended RH, Ramanujan–Petersson: still open
            sig = {s["source"] for s in self.by_id.get(pid, {}).get("signals", [])}
            self.assertNotIn("known", sig, pid)

    def test_report_shape_and_no_status_change(self) -> None:
        before = {p["id"]: p.get("status") for p in ls.load_catalog()}
        ls.run()
        after = {p["id"]: p.get("status") for p in ls.load_catalog()}
        self.assertEqual(before, after)
        for r in self.report["candidates"]:
            self.assertIn(r["confidence"], ls.CONF_ORDER)
            self.assertTrue(r["signals"])

    def test_external_results_full_statement_is_flagged(self) -> None:
        rows = [{"id": "MATH-10361.EXT1", "problem_id": "MATH-10361", "status": "external_verified_full_statement",
                 "title": "fixture", "sources": ["https://example.org"]},
                {"id": "MATH-10360.EXT1", "problem_id": "MATH-10360", "status": "external_conditional_partial",
                 "title": "fixture", "sources": []}]
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "external_results.json"
            p.write_text(json.dumps(rows), encoding="utf-8")
            with mock.patch.object(ls, "EXTERNAL_PATH", p):
                rep = ls.run(ids=["MATH-10361", "MATH-10360"])
        ids = {r["problem_id"]: r for r in rep["candidates"]}
        self.assertEqual(ids["MATH-10361"]["confidence"], "high")
        self.assertNotIn("external", {s["source"] for s in ids.get("MATH-10360", {"signals": []})["signals"]})

    def test_known_resolutions_file_is_valid(self) -> None:
        doc = json.loads(ls.KNOWN_PATH.read_text(encoding="utf-8"))
        self.assertIsInstance(doc.get("acknowledged", []), list)
        import re
        for k in doc["resolutions"]:
            self.assertTrue(k["id"] and k["patterns"] and k["resolution"] and k["sources"], k)
            for pat in k["patterns"] + ([k["exclude"]] if k.get("exclude") else []):
                re.compile(pat)

    def test_cli_offline_runs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "r.json"
            md = pathlib.Path(td) / "r.md"
            self.assertEqual(ls.main(["--json", str(out), "--markdown", str(md), "--ids", "MATH-10362"]), 0)
            self.assertIn("MATH-10362", out.read_text(encoding="utf-8"))
            self.assertIn("Human review only", md.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
