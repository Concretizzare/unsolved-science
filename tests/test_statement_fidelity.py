#!/usr/bin/env python3
"""Statement fidelity guards: Lean vacuity lint, required fidelity metadata for new Lean results,
independent statement reviews, and the honest review label on /verified.

Lean checks the proof, not the question. These tests pin the checks that keep a clean proof of a
weakened, vacuous or already-known statement from being presented as progress on the open problem.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("UNSOLVED_LEAN_STATIC_ONLY", "1")

import submission_lib as sl  # noqa: E402
import build_community as bc  # noqa: E402

PROOF = """theorem main_result (n : Nat) : n + 0 = n := by simp

theorem helper (a b : Nat) : a + b = b + a := Nat.add_comm a b
"""

FIDELITY = {
    "statement_fidelity": {
        "main_theorems": ["main_result"],
        "scope": "special_case",
        "note": "Temporary test fixture: the Lean statement is a toy special case, not the catalog problem.",
    },
    "literature": {
        "status": "known_result_new_formalization",
        "search_notes": "Test fixture only; this identity is a textbook fact about natural numbers.",
        "prior_work": ["https://example.org/textbook"],
    },
    "proof_sketch": "Test fixture. The main theorem follows from the simp lemma Nat.add_zero; the helper is commutativity of addition.",
}


def _free_problem_id() -> str:
    used = {p.name for p in sl.SOLUTIONS_DIR.iterdir()} if sl.SOLUTIONS_DIR.is_dir() else set()
    for pid in sorted(sl.catalog()):
        if pid not in used and pid.startswith("MATH-"):
            return pid
    raise unittest.SkipTest("no free catalog id for a temporary submission")


class FidelityMetadata(unittest.TestCase):
    def setUp(self) -> None:
        self.pid = _free_problem_id()
        self.dir = sl.SOLUTIONS_DIR / self.pid
        self.art = self.dir / "artifacts" / "fidelity-ci-test-proof"
        self.art.mkdir(parents=True, exist_ok=True)
        (self.art / "Proof.lean").write_text(PROOF, encoding="utf-8")
        self.file = self.dir / "fidelity-ci-test-proof.json"

    def tearDown(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def _check(self, date: str, extra: dict | None = None) -> sl.Result:
        entry = {"schema_version": "1.0", "problem_id": self.pid, "contribution_type": "solution",
                 "github_handle": "fidelity-ci-test", "models_or_engines": ["test"],
                 "summary": "Temporary statement-fidelity pipeline test, safe to delete.", "date": date,
                 "proof_file": "artifacts/fidelity-ci-test-proof/Proof.lean"}
        entry.update(extra or {})
        self.file.write_text(json.dumps(entry), encoding="utf-8")
        return sl.check_submission(self.file, lambda _pid: None, run_verifiers=False)

    def test_legacy_lean_submission_is_grandfathered(self) -> None:
        r = self._check("2026-11-29")
        self.assertTrue(r.ok, r.errors)

    def test_new_lean_submission_requires_fidelity_literature_and_sketch(self) -> None:
        r = self._check(sl.FIDELITY_REQUIRED_FROM)
        self.assertFalse(r.ok)
        msg = " ".join(r.errors)
        for field in sl.FIDELITY_FIELDS:
            self.assertIn(field, msg)

    def test_new_lean_submission_with_metadata_passes(self) -> None:
        r = self._check(sl.FIDELITY_REQUIRED_FROM, FIDELITY)
        self.assertTrue(r.ok, r.errors)

    def test_main_theorems_must_exist_in_the_proof(self) -> None:
        bad = json.loads(json.dumps(FIDELITY))
        bad["statement_fidelity"]["main_theorems"] = ["riemann_hypothesis"]
        r = self._check(sl.FIDELITY_REQUIRED_FROM, bad)
        self.assertFalse(r.ok)
        self.assertTrue(any("riemann_hypothesis" in e for e in r.errors), r.errors)

    def test_unknown_scope_is_a_schema_error(self) -> None:
        bad = json.loads(json.dumps(FIDELITY))
        bad["statement_fidelity"]["scope"] = "solved_everything"
        r = self._check(sl.FIDELITY_REQUIRED_FROM, bad)
        self.assertFalse(r.ok)

    def test_literature_not_checked_is_flagged_for_review(self) -> None:
        meta = json.loads(json.dumps(FIDELITY))
        meta["literature"]["status"] = "not_checked"
        r = self._check(sl.FIDELITY_REQUIRED_FROM, meta)
        self.assertTrue(r.ok, r.errors)
        self.assertTrue(any("not_checked" in h for h in r.human_review))

    def test_vacuous_lean_statement_is_rejected(self) -> None:
        (self.art / "Proof.lean").write_text("theorem main_result (h : False) : 1 = 2 := h.elim\n", encoding="utf-8")
        r = self._check(sl.FIDELITY_REQUIRED_FROM, FIDELITY)
        self.assertFalse(r.ok)
        self.assertTrue(any("vacuous" in e for e in r.errors), r.errors)


class StatementReviews(unittest.TestCase):
    def test_registry_is_valid(self) -> None:
        doc = json.loads(bc.STATEMENT_REVIEWS_PATH.read_text(encoding="utf-8"))
        self.assertIn("reviews", doc)
        for row in doc["reviews"]:
            self.assertIn(row.get("verdict"), bc.REVIEW_VERDICTS, row)
            self.assertTrue((ROOT / row["submission"]).is_file(), row)
            sub = json.loads((ROOT / row["submission"]).read_text(encoding="utf-8"))
            self.assertNotEqual(str(row["reviewer"]).lstrip("@").lower(), sub["github_handle"].lower(),
                                "self-reviews do not count as independent")

    def test_status_labels(self) -> None:
        data = {"github_handle": "alice", "contribution_type": "solution", "proof_file": "artifacts/x/P.lean"}
        self.assertEqual(bc.statement_review_status(data, None)["statement_review"], "unreviewed")
        self.assertEqual(bc.statement_review_status(dict(data, **FIDELITY), None)["statement_review"], "self_documented")
        own = {"reviewer": "Alice", "verdict": "faithful"}
        self.assertEqual(bc.statement_review_status(data, own)["statement_review"], "unreviewed")
        ok = bc.statement_review_status(data, {"reviewer": "@bob", "verdict": "faithful", "date": "2026-12-01"})
        self.assertEqual(ok["statement_review"], "independent")
        self.assertEqual(ok["statement_review_detail"]["reviewer"], "bob")
        bad = bc.statement_review_status(data, {"reviewer": "carol", "verdict": "trivialized"})
        self.assertEqual(bad["statement_review"], "disputed")

    def test_loader_skips_malformed_rows(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "r.json"
            p.write_text(json.dumps({"reviews": [
                {"submission": "a.json", "reviewer": "bob", "verdict": "faithful"},
                {"submission": "b.json", "reviewer": "bob", "verdict": "looks fine"},
                {"submission": "c.json", "verdict": "faithful"},
                "junk"]}), encoding="utf-8")
            self.assertEqual(sorted(bc.load_statement_reviews(p)), ["a.json"])

    def test_showcase_labels_every_entry_honestly(self) -> None:
        feed = bc.verified_showcase()
        for e in feed["entries"]:
            self.assertIn(e["statement_review"], {"independent", "disputed", "self_documented", "unreviewed"})
        c = feed["counts"]
        self.assertEqual(c["statement_reviewed"] + c["statement_disputed"] + c["statement_self_documented"]
                         + c["statement_unreviewed"], c["total"])


class SiteAndDocs(unittest.TestCase):
    def test_verified_page_shows_review_status(self) -> None:
        app = (ROOT / "web/assets/app.js").read_text(encoding="utf-8")
        for needle in ("function vfReviewBadge", "vf_rv_unreviewed", "vf_rv_note", "statement_reviewed", "vf_sketch"):
            self.assertIn(needle, app)

    def test_docs_explain_the_rules(self) -> None:
        agent = (ROOT / "web/agent.txt").read_text(encoding="utf-8")
        contrib = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        for text in (agent, contrib):
            for needle in ("statement_fidelity", "literature", "proof_sketch", sl.FIDELITY_REQUIRED_FROM, "statement_reviews.json"):
                self.assertIn(needle, text)

    def test_submit_init_writes_a_fidelity_template_for_lean(self) -> None:
        import unsolved
        tpl = unsolved._fidelity_template()
        self.assertEqual(set(tpl), set(sl.FIDELITY_FIELDS))
        self.assertTrue(tpl["proof_sketch"].startswith("TODO"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
