"""
Probative evaluation harness.

Measures, per golden question:
  recall@k        an expected document appears in the top-k retrieved passages
  reciprocal rank 1 / rank of the first expected document (MRR when averaged)
  answer correct  every `must_contain` string appears in the answer
  citation exact  every cited document is an expected document
  abstention      unanswerable questions (and ACL-protected ones) get no answer

Modes:
  demo  offline, against the bundled demo corpus (no network, deterministic)
  live  against a deployment: python -m evals.run live --url https://api --key prb_...
        dataset document IDs are matched to each passage's external_id

Exit status is non-zero when a --min-* threshold is missed, so this can gate CI.
"""

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

DATASETS = Path(__file__).parent / "datasets"


@dataclass
class Case:
    id: str
    query: str
    expected_documents: List[str]
    answerable: bool
    must_contain: List[str] = field(default_factory=list)
    collection: Optional[str] = None
    note: Optional[str] = None


@dataclass
class CaseResult:
    id: str
    query: str
    answerable: bool
    hit: bool
    reciprocal_rank: float
    abstained: bool
    answer_correct: Optional[bool]
    citation_exact: Optional[bool]
    retrieved: List[str]
    cited: List[str]
    answer: str


def load_cases(paths: List[Path]) -> List[Case]:
    cases = []
    for path in paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                cases.append(Case(**json.loads(line)))
    return cases


# A backend returns (retrieved document ids in rank order, answer text, abstained, cited document ids).
Backend = Callable[[Case, int], tuple]


def demo_backend(case: Case, k: int) -> tuple:
    from demo import engine

    result = engine.answer(case.collection, case.query, top_k=k)
    retrieved = [c["source_id"] for c in result["retrieval"]["chunks"]]
    cited = [c["document_id"] for c in result["citations"]]
    return retrieved, result["answer"], not result["grounded"], cited


def live_backend(url: str, key: str) -> Backend:
    import httpx

    headers = {"X-API-Key": key}

    def run(case: Case, k: int) -> tuple:
        with httpx.Client(base_url=url.rstrip("/"), headers=headers, timeout=60) as client:
            r = client.post("/v1/retrieve", json={"query": case.query, "top_k": k})
            r.raise_for_status()
            retrieved = [c.get("external_id") or c["source_id"] for c in r.json()["chunks"]]
            a = client.post("/v1/ask", json={"query": case.query, "top_k": k})
            a.raise_for_status()
            body = a.json()
        cited = [c.get("external_id") or c.get("source_id") for c in body.get("citations", [])]
        return retrieved, body.get("answer", ""), bool(body.get("abstained")), cited

    return run


def evaluate(cases: List[Case], backend: Backend, k: int = 5) -> Dict:
    results: List[CaseResult] = []
    for case in cases:
        retrieved, answer, abstained, cited = backend(case, k)
        ranks = [i for i, doc in enumerate(retrieved[:k], 1) if doc in case.expected_documents]
        rr = 1.0 / ranks[0] if ranks else 0.0
        if case.answerable:
            correct = (not abstained) and all(s.lower() in answer.lower() for s in case.must_contain)
            exact = (not abstained) and bool(cited) and all(c in case.expected_documents for c in cited)
        else:
            correct = exact = None
        results.append(CaseResult(
            id=case.id, query=case.query, answerable=case.answerable, hit=bool(ranks), reciprocal_rank=rr,
            abstained=abstained, answer_correct=correct, citation_exact=exact,
            retrieved=retrieved[:k], cited=cited, answer=answer,
        ))

    answerable = [r for r in results if r.answerable]
    unanswerable = [r for r in results if not r.answerable]
    ratio = lambda xs: round(sum(xs) / len(xs), 4) if xs else None  # noqa: E731
    summary = {
        "cases": len(results),
        "k": k,
        "recall_at_k": ratio([r.hit for r in answerable]),
        "mrr": ratio([r.reciprocal_rank for r in answerable]),
        "answer_accuracy": ratio([bool(r.answer_correct) for r in answerable]),
        "citation_precision": ratio([bool(r.citation_exact) for r in answerable]),
        "abstention_recall": ratio([r.abstained for r in unanswerable]),        # refused when it should
        "false_abstention_rate": ratio([r.abstained for r in answerable]),     # refused when it should not
    }
    return {"summary": summary, "results": [asdict(r) for r in results]}


def to_markdown(report: Dict) -> str:
    s = report["summary"]
    lines = ["| Metric | Value |", "|---|---|"] + [f"| {k} | {v} |" for k, v in s.items()]
    failures = [r for r in report["results"]
                if (r["answerable"] and not r["answer_correct"]) or (not r["answerable"] and not r["abstained"])]
    if failures:
        lines += ["", "Failures:"] + [f"- `{r['id']}` {r['query']}" for r in failures]
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=["demo", "live"])
    parser.add_argument("--dataset", action="append", type=Path,
                        help="JSONL golden set (repeatable). Default: all bundled datasets.")
    parser.add_argument("--url")
    parser.add_argument("--key")
    parser.add_argument("-k", type=int, default=5)
    parser.add_argument("--json", action="store_true", help="Print the full JSON report.")
    parser.add_argument("--min-recall", type=float, default=0.0)
    parser.add_argument("--min-answer-accuracy", type=float, default=0.0)
    parser.add_argument("--min-abstention-recall", type=float, default=0.0)
    args = parser.parse_args(argv)

    paths = args.dataset or sorted(DATASETS.glob("*.jsonl"))
    cases = load_cases(paths)
    if args.mode == "live":
        if not (args.url and args.key):
            parser.error("live mode needs --url and --key")
        backend = live_backend(args.url, args.key)
    else:
        backend = demo_backend
    report = evaluate(cases, backend, args.k)
    print(json.dumps(report, indent=2) if args.json else to_markdown(report))

    s = report["summary"]
    checks = [("recall_at_k", args.min_recall), ("answer_accuracy", args.min_answer_accuracy),
              ("abstention_recall", args.min_abstention_recall)]
    missed = [f"{name} {s[name]} < {floor}" for name, floor in checks if s[name] is not None and s[name] < floor]
    if missed:
        print("Threshold missed: " + "; ".join(missed), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
