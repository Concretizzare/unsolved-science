"""web/data/external_results.json: external Lean results annotated on catalog problems.

These entries are prior-art annotations. They never count as Unsolved verifications, never carry
credit, and never flip a catalog problem to solved on their own.
"""
import glob
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
STATUSES = {"external_verified_full_statement", "external_conditional_partial", "external_partial",
            "external_partial_known_case"}
STANDARD = {"propext", "Classical.choice", "Quot.sound"}

entries = json.loads((ROOT / "web/data/external_results.json").read_text(encoding="utf-8"))
catalog = {}
for f in glob.glob(str(ROOT / "web/data/shards/*.json")):
    for p in json.loads(pathlib.Path(f).read_text(encoding="utf-8")):
        catalog[p["id"]] = p

errors = []
ids = [e["id"] for e in entries]
if len(ids) != len(set(ids)):
    errors.append("duplicate ids")
for e in entries:
    tag = e.get("id", "?")
    if e.get("problem_id") not in catalog:
        errors.append(f"{tag}: unknown problem_id {e.get('problem_id')}")
    if not tag.startswith(f"{e.get('problem_id')}.EXT"):
        errors.append(f"{tag}: id must be <problem_id>.EXT<n>")
    if e.get("kind") != "external_lean_result":
        errors.append(f"{tag}: kind must be external_lean_result")
    if e.get("status") not in STATUSES:
        errors.append(f"{tag}: bad status {e.get('status')}")
    if e.get("counts_as_unsolved_verification") is not False:
        errors.append(f"{tag}: must declare counts_as_unsolved_verification: false")
    if not e.get("sources") or not all(u.startswith("https://") for u in e["sources"]):
        errors.append(f"{tag}: sources must be non-empty https URLs")
    for k in ("title", "scope", "independent_checks", "reviewed_on"):
        if not e.get(k):
            errors.append(f"{tag}: missing {k}")
    if e.get("status") == "external_verified_full_statement" and set(e.get("axioms", [])) - STANDARD:
        errors.append(f"{tag}: full-statement entries may only list the standard axioms")

if errors:
    print("\n".join(errors))
    sys.exit(1)
print(f"external_results.json OK: {len(entries)} entries")
