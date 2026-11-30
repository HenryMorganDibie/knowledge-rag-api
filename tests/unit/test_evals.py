"""Quality gate: the offline eval over the bundled corpus must not regress."""

from evals.run import DATASETS, demo_backend, evaluate, load_cases, main


def test_offline_eval_meets_quality_floor():
    report = evaluate(load_cases(sorted(DATASETS.glob("*.jsonl"))), demo_backend, k=5)
    s = report["summary"]
    assert s["recall_at_k"] >= 0.95
    assert s["answer_accuracy"] >= 0.95
    assert s["abstention_recall"] == 1.0          # never answer what the corpus (or ACL) does not support
    assert s["false_abstention_rate"] <= 0.05


def test_cli_exit_code_reflects_thresholds(capsys):
    assert main(["demo", "--min-recall", "0.5"]) == 0
    assert main(["demo", "--min-recall", "1.01"]) == 1
