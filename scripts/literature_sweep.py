#!/usr/bin/env python3
"""Literature sweep: flag catalog problems that are probably already solved, for human review.

A problem that has been resolved should not sit in an open-problem catalog. This script never
changes a catalog status; it lists candidates with the evidence behind each flag, so a maintainer
(or a spec_audit contributor) can check the source and update the record.

Offline signals (deterministic, no network, run in CI):
  external     web/data/external_results.json (read-only) records an externally verified result
               covering the full statement while the catalog entry is still open            -> high
  known        title matches web/data/known_resolutions.json (curated famous resolutions)   -> high
  title        the catalog's source paper title announces a resolution ("A proof of the X
               conjecture", "Counterexample to ...", "... is true")                          -> high/medium
  spec_audit   a merged spec audit says the problem is already proved / solved / resolved   -> medium
               (a looser "was proved" mention, often about a special case, is only           -> low)

Online signals (--online; free public APIs, no keys; rate-limited and capped with --limit):
  wikipedia    the Wikipedia article for the problem says it was proved / disproved / resolved -> medium
  openalex     OpenAlex has a later work (25+ citations) whose title announces a proof of it  -> low

Usage
  python scripts/literature_sweep.py                         offline sweep, summary to stdout
  python scripts/literature_sweep.py --json out.json         also write the full report
  python scripts/literature_sweep.py --online --limit 300    add Wikipedia + OpenAlex checks
  python scripts/literature_sweep.py --ids MATH-10362 FORM-22002 --online
  python scripts/literature_sweep.py --fail-on-new           exit 1 if a high-confidence open
                                                             candidate is not acknowledged in
                                                             web/data/known_resolutions.json's
                                                             "acknowledged" list (opt-in gate)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request
from typing import Any, Iterable

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import submission_lib as sl  # noqa: E402

DATA = ROOT / "web" / "data"
KNOWN_PATH = DATA / "known_resolutions.json"
EXTERNAL_PATH = DATA / "external_results.json"
USER_AGENT = "UnsolvedScience-LiteratureSweep/1.0 (https://unsolvedscience.org; maintainers@unsolved.science)"
OPENALEX_MIN_CITATIONS = 25
CONF_ORDER = {"high": 3, "medium": 2, "low": 1}
FULL_EXTERNAL = re.compile(r"full|resolved|proved|solved|disproved", re.I)

# Titles that announce a resolution rather than pose a question.
_TOPIC = r"(?:conjecture|hypothesis|problem|question|theorem|dichotomy|threshold)"
TITLE_HIGH = re.compile(
    r"(?:^|[:.]\s*)(?:an? |the )?(?:(?:short|simple|new|complete|elementary|formal|direct)\s+)*"
    r"(?:proof|disproof|resolution|solution|refutation|counter-?examples?)\s+(?:of|to|for)\b.*" + _TOPIC
    + r"|\b" + _TOPIC + r"s?\b[^.]*\b(?:is|are) (?:true|false)\b",
    re.I)
TITLE_MEDIUM = re.compile(
    r"^(?:an? |the )?(?:answers?|solutions?|resolution)\s+(?:of|to)\s+(?:an?|the|two|three|\w+)?\s*(?:open|unsolved|still open)"
    r"|\bsettl(?:es|ing|ed)\b.*" + _TOPIC
    + r"|\bproof of the\b.*" + _TOPIC,
    re.I)
# Wikipedia's "recently solved" lists carry the solver and year in the item: "X conjecture (A. Author, 2019)."
WIKI_SOLVED_ITEM = re.compile(r"\((?:[^()]*?\b[A-Z][\w.'\u00C0-\u024F-]+[^()]*?,\s*)(?:19|20)\d{2}\)")
# Exclusions: rhetorical or partial titles ("Do X resolve ...?", "evidence that", "towards a proof").
TITLE_EXCLUDE = re.compile(r"\?\s*$|\btowards?\b|\bon the way\b|\bprogress\b|\bpartial\b|\bspecial case\b|\bevidence\b", re.I)
AUDIT_STRONG = re.compile(
    r"\b(?:is|was|has|have)\s+already\s+(?:been\s+)?(?:fully\s+|completely\s+)?(?:solved|resolved|proved|proven|settled|disproved|refuted)\b"
    r"|\balready[- ](?:solved|resolved|proved|proven|settled)\b|\bno longer open\b"
    r"|\blisted as (?:an? )?(?:open|unsolved)(?: problem)?,? but\b[^.]{0,200}\b(?:solved|proved|proven|resolved|disproved|refuted|theorem)\b",
    re.I)
AUDIT_RESOLVED = re.compile(
    r"\b(?:already|has been|have been|was|were)\s+(?:(?:fully|completely|essentially)\s+)?"
    r"(?:proved|proven|solved|resolved|settled|disproved|refuted)\b|\bno longer open\b|\bis a theorem\b", re.I)
WIKI_RESOLVED = re.compile(
    r"\b(?:was|were|has been|have been)\s+(?:(?:finally|fully|completely)\s+)?(?:proved|proven|solved|resolved|settled|disproved|refuted)\b"
    r"|\bis now a theorem\b|\bno longer (?:a conjecture|open)\b|\bcounterexample (?:was|has been) found\b", re.I)
WIKI_STILL_OPEN = re.compile(r"\b(?:remains|is still|still remains)\s+(?:open|unsolved|unproven)\b", re.I)


def load_catalog() -> list[dict[str, Any]]:
    return sorted(sl.catalog().values(), key=lambda p: p["id"])


def load_json(path: pathlib.Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def is_open(prob: dict[str, Any]) -> bool:
    return str(prob.get("status") or "open").lower() in {"open", "unsolved", "in_progress"}


class Report:
    def __init__(self) -> None:
        self.by_id: dict[str, dict[str, Any]] = {}

    def add(self, prob: dict[str, Any], source: str, confidence: str, detail: str, urls: Iterable[str] = ()) -> None:
        row = self.by_id.setdefault(prob["id"], {
            "problem_id": prob["id"], "title": prob.get("title", ""), "status": prob.get("status", "open"),
            "source_type": prob.get("source_type", ""), "confidence": confidence, "signals": [],
        })
        row["signals"].append({"source": source, "confidence": confidence, "detail": detail[:400], "urls": list(urls)[:5]})
        if CONF_ORDER[confidence] > CONF_ORDER[row["confidence"]]:
            row["confidence"] = confidence

    def rows(self) -> list[dict[str, Any]]:
        return sorted(self.by_id.values(), key=lambda r: (-CONF_ORDER[r["confidence"]], r["problem_id"]))


# --------------------------------------------------------------------------- offline signals
def sweep_external(cat: dict[str, dict[str, Any]], rep: Report) -> None:
    doc = load_json(EXTERNAL_PATH, [])
    rows = doc if isinstance(doc, list) else doc.get("results", []) if isinstance(doc, dict) else []
    for r in rows:
        if not isinstance(r, dict):
            continue
        prob = cat.get(str(r.get("problem_id", "")))
        status = str(r.get("status", ""))
        if prob and is_open(prob) and FULL_EXTERNAL.search(status) and "partial" not in status and "conditional" not in status:
            rep.add(prob, "external", "high", f"external_results.json {r.get('id', '')}: {status}. {r.get('title', '')}",
                    r.get("sources") or [])


def sweep_known(probs: list[dict[str, Any]], rep: Report) -> None:
    doc = load_json(KNOWN_PATH, {})
    for k in doc.get("resolutions", []):
        pats = [re.compile(p, re.I) for p in k.get("patterns", [])]
        excl = re.compile(k["exclude"], re.I) if k.get("exclude") else None
        for prob in probs:
            title = prob.get("title", "")
            if is_open(prob) and any(p.search(title) for p in pats) and not (excl and excl.search(title)):
                rep.add(prob, "known", "high", f"{k['id']}: {k['resolution']}", k.get("sources", []))


def classify_title(title: str) -> str | None:
    if not title or TITLE_EXCLUDE.search(title):
        return None
    if TITLE_HIGH.search(title):
        return "high"
    if TITLE_MEDIUM.search(title):
        return "medium"
    return None


def sweep_titles(probs: list[dict[str, Any]], rep: Report) -> None:
    for prob in probs:
        if not is_open(prob):
            continue
        if prob.get("source_type") == "wikipedia_unsolved" and WIKI_SOLVED_ITEM.search(prob.get("title", "")):
            rep.add(prob, "title", "high", "imported from a Wikipedia list item that names the solver and year "
                    f"(looks like a 'recently solved' entry): \"{prob.get('title', '')[:200]}\"",
                    [s.get("url") for s in prob.get("sources") or [] if isinstance(s, dict) and s.get("url")])
            continue
        conf = classify_title(prob.get("title", ""))
        if conf:
            urls = [s.get("url") for s in prob.get("sources") or [] if isinstance(s, dict) and s.get("url")]
            rep.add(prob, "title", conf, "source title announces a resolution rather than an open question: "
                    f"\"{prob.get('title', '')[:200]}\"", urls)


def sweep_spec_audits(cat: dict[str, dict[str, Any]], rep: Report) -> None:
    for path in sl.all_submission_files():
        data = load_json(path, None)
        if not isinstance(data, dict) or data.get("contribution_type") != "spec_audit":
            continue
        prob = cat.get(str(data.get("problem_id", "")))
        if not prob or not is_open(prob):
            continue
        issue = data.get("spec_issue") or {}
        text = " ".join(str(issue.get(k, "")) for k in ("loophole", "proposed_fix")) + " " + str(data.get("summary", ""))
        m = AUDIT_STRONG.search(text)
        conf = "medium"
        if not m:
            m, conf = AUDIT_RESOLVED.search(text), "low"
        if m:
            start = max(0, m.start() - 160)
            rep.add(prob, "spec_audit", conf, f"{sl.rel(path)}: \u2026{text[start:m.end() + 120].strip()}\u2026",
                    data.get("references") or [])


# --------------------------------------------------------------------------- online signals
def http_json(url: str, timeout: float = 20.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https hosts)
        return json.loads(resp.read().decode("utf-8"))


def short_name(title: str) -> str:
    t = re.sub(r"\(.*?\)", "", title)
    return re.split(r"[:;,\u2013\u2014]| - ", t)[0].strip()


def check_wikipedia(prob: dict[str, Any], rep: Report) -> None:
    name = short_name(prob.get("title", ""))
    if len(name) < 6:
        return
    url = "https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(name.replace(" ", "_"), safe="")
    try:
        doc = http_json(url)
    except Exception:  # noqa: BLE001 (missing page, network): no signal
        return
    extract = str(doc.get("extract", ""))
    m = WIKI_RESOLVED.search(extract)
    if m and not WIKI_STILL_OPEN.search(extract):
        page = (doc.get("content_urls") or {}).get("desktop", {}).get("page") or url
        start = max(0, m.start() - 160)
        rep.add(prob, "wikipedia", "medium", f"Wikipedia summary: \u2026{extract[start:m.end() + 120]}\u2026", [page])


def check_openalex(prob: dict[str, Any], rep: Report) -> None:
    name = short_name(prob.get("title", ""))
    if len(name) < 8 or not re.search(_TOPIC, name, re.I):
        return
    year = int(prob.get("publication_year") or 1900)
    q = urllib.parse.urlencode({"search": f"proof {name}", "filter": f"from_publication_date:{year}-01-01",
                                "per-page": "10", "select": "id,doi,title,publication_year,cited_by_count"})
    try:
        doc = http_json("https://api.openalex.org/works?" + q)
    except Exception:  # noqa: BLE001
        return
    key = re.sub(r"\W+", " ", name.lower()).strip()
    for w in doc.get("results", []):
        t = str(w.get("title") or "")
        # Citation floor: announced "proofs" of famous conjectures with no uptake are noise, not evidence.
        if (w.get("cited_by_count") or 0) >= OPENALEX_MIN_CITATIONS and classify_title(t) == "high" \
                and key in re.sub(r"\W+", " ", t.lower()):
            rep.add(prob, "openalex", "low", f"later work: \"{t[:200]}\" ({w.get('publication_year')}, "
                    f"{w.get('cited_by_count', 0)} citations)", [w.get("doi") or w.get("id")])
            return


def sweep_online(probs: list[dict[str, Any]], rep: Report, limit: int, delay: float) -> int:
    # Named problems first (Wikipedia list, curated), then the most cited literature entries.
    ranked = sorted((p for p in probs if is_open(p)),
                    key=lambda p: (p.get("source_type") not in ("wikipedia_unsolved", "curated_flagship", "curated"),
                                   -(p.get("cited_by_count") or 0), p["id"]))
    n = 0
    for prob in ranked[:limit]:
        check_wikipedia(prob, rep)
        check_openalex(prob, rep)
        n += 1
        time.sleep(delay)
    return n


# --------------------------------------------------------------------------- main
def run(ids: list[str] | None = None, online: bool = False, limit: int = 200, delay: float = 0.2) -> dict[str, Any]:
    probs = load_catalog()
    if ids:
        wanted = {i.upper() for i in ids}
        probs = [p for p in probs if p["id"] in wanted]
    cat = {p["id"]: p for p in probs}
    rep = Report()
    sweep_external(cat, rep)
    sweep_known(probs, rep)
    sweep_titles(probs, rep)
    sweep_spec_audits(cat, rep)
    checked = sweep_online(probs, rep, limit, delay) if online else 0
    rows = rep.rows()
    counts = {c: sum(1 for r in rows if r["confidence"] == c) for c in CONF_ORDER}
    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": "online" if online else "offline",
        "catalog_checked": len(probs), "online_checked": checked,
        "note": "Candidates for human review only. Nothing here changes a catalog status. Confirm against the "
                "primary source, then update the record (or file a spec_audit) with the reference.",
        "counts": counts, "candidates": rows,
    }


def acknowledged() -> set[str]:
    return set(load_json(KNOWN_PATH, {}).get("acknowledged", []))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ids", nargs="*", help="only these catalog ids")
    ap.add_argument("--online", action="store_true", help="also query Wikipedia and OpenAlex (free, no key)")
    ap.add_argument("--limit", type=int, default=200, help="max problems for online checks (default 200)")
    ap.add_argument("--delay", type=float, default=0.2, help="seconds between online requests")
    ap.add_argument("--json", help="write the full report here")
    ap.add_argument("--markdown", help="write a Markdown summary here (e.g. $GITHUB_STEP_SUMMARY)")
    ap.add_argument("--fail-on-new", action="store_true",
                    help="exit 1 if a high-confidence candidate is not in known_resolutions.json 'acknowledged'")
    args = ap.parse_args(argv)

    report = run(args.ids, args.online, args.limit, args.delay)
    c = report["counts"]
    print(f"Literature sweep ({report['mode']}): {report['catalog_checked']} problems checked, "
          f"{len(report['candidates'])} likely-resolved candidates (high {c['high']}, medium {c['medium']}, low {c['low']})")
    for r in report["candidates"][:60]:
        print(f"  [{r['confidence']:<6}] {r['problem_id']:<11} {r['title'][:80]}  <- {', '.join(sorted({s['source'] for s in r['signals']}))}")
    if len(report["candidates"]) > 60:
        print(f"  ... {len(report['candidates']) - 60} more (use --json)")
    if args.json:
        pathlib.Path(args.json).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.markdown:
        lines = ["## Literature sweep: likely already-resolved catalog entries", "",
                 f"{report['catalog_checked']} problems checked ({report['mode']}). Human review only; no status was changed.", "",
                 "| Confidence | Problem | Title | Signals |", "|---|---|---|---|"]
        for r in report["candidates"]:
            sig = "; ".join(f"{s['source']}: {s['detail'][:120]}" for s in r["signals"]).replace("|", "\\|")
            lines.append(f"| {r['confidence']} | {r['problem_id']} | {r['title'][:90].replace('|', '/')} | {sig} |")
        with open(args.markdown, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    if args.fail_on_new:
        new = [r["problem_id"] for r in report["candidates"] if r["confidence"] == "high" and r["problem_id"] not in acknowledged()]
        if new:
            print(f"{len(new)} new high-confidence candidate(s): {', '.join(new[:20])}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
