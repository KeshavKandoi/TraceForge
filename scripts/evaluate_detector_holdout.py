"""Chronological synthetic comparison with threshold selection on validation only."""
import json
import random
import statistics
import sys
import time
from pathlib import Path

from sklearn.metrics import average_precision_score, precision_recall_fscore_support

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/api"))
from intelligence import FEATURES, evaluate_window, fit, vector

OPERATIONS = (("gateway", "GET /orders", 30), ("billing", "POST /charge", 220),
              ("catalog", "GET /items", 75), ("worker", "reconcile", 450),
              ("rare", "refresh", 125))
FAULTS = ("slow_db", "slow_external", "server_error", "retry", "partial")


def workload(seed, phase, count, offset):
    rng = random.Random(seed * 17 + phase)
    for index in range(count):
        service, operation, normal = rng.choices(OPERATIONS, weights=[30, 28, 22, 18, 2])[0]
        duration = normal * rng.lognormvariate(-.03, .22)
        database = duration * .42
        external = duration * .19
        spans = rng.randrange(3, 10)
        errors = 0
        category = rng.choice(FAULTS) if phase and rng.random() < .20 else "healthy"
        if category == "slow_db":
            database += normal * 2
            duration += normal * 2
        elif category == "slow_external":
            external += normal * 1.8
            duration += normal * 1.8
        elif category == "server_error":
            errors = rng.randint(1, 3)
            duration *= .75
        elif category == "retry":
            spans += 10
            external *= 2
            duration *= 1.28
        elif category == "partial":
            spans = 1
            database = external = 0
        elif rng.random() < .05:
            # Legitimate parallel and cold-start variants should not all be flagged.
            spans += 6
            duration *= 1.45
        position = offset + index
        yield (dict(trace_id=f"{position + 1:032x}", start_ms=position * 5000, service=service,
                    operation=operation, duration_ms=duration, errors=errors, spans=spans,
                    services=min(spans, 3), database_ms=database, external_ms=external), category)


def metrics(labels, predictions):
    precision, recall, f1, _ = precision_recall_fscore_support(labels, predictions, average="binary", zero_division=0)
    false_positive = sum(pred and not actual for pred, actual in zip(predictions, labels))
    return dict(precision=precision, recall=recall, f1=f1,
                fpr=false_positive / (len(labels) - sum(labels)), fnr=1 - recall)


def evaluate(seed):
    history = [row for row, _ in workload(seed, 0, 1000, 0)]
    validation = list(workload(seed, 1, 300, 1000))
    holdout = list(workload(seed, 2, 600, 1300))
    started = time.perf_counter()
    model = fit(history)
    training_ms = 1000 * (time.perf_counter() - started)

    def scores(dataset):
        return -model.decision_function([vector(row, FEATURES) for row, _ in dataset])

    validation_scores = scores(validation)
    validation_labels = [category != "healthy" for _, category in validation]
    threshold = max((0, .025, .05, -.025, -.05, -.075, -.10),
                    key=lambda candidate: metrics(validation_labels, validation_scores > candidate)["f1"])
    duration_threshold = max((125, 180, 250, 350, 500, 700),
                             key=lambda candidate: metrics(validation_labels, [
                                 row["duration_ms"] > candidate for row, _ in validation])["f1"])
    started = time.perf_counter()
    held_scores = scores(holdout)
    rows, categories = zip(*holdout)
    labels = [category != "healthy" for category in categories]
    findings, _, _ = evaluate_window(history, rows, None)
    statistical = {item["trace_id"] for item in findings}
    predictions = {
        "duration": [row["duration_ms"] > duration_threshold for row in rows],
        "statistical": [row["trace_id"] in statistical for row in rows],
        "forest_default": held_scores > 0,
        "forest_calibrated": held_scores > threshold,
        "hybrid": [row["errors"] > 0 or row["trace_id"] in statistical or score > threshold
                   for row, score in zip(rows, held_scores)],
    }
    return {
        "seed": seed, "threshold": threshold, "duration_threshold_ms": duration_threshold,
        "training_ms": round(training_ms, 2), "scoring_ms": round(1000 * (time.perf_counter() - started), 2),
        "forest_average_precision": round(average_precision_score(labels, held_scores), 3),
        "methods": {name: {key: round(value, 3) for key, value in metrics(labels, predicted).items()}
                    for name, predicted in predictions.items()},
        "hybrid_recall_by_category": {
            fault: round(sum(bool(pred) for pred, category in zip(predictions["hybrid"], categories) if category == fault)
                         / categories.count(fault), 3) for fault in FAULTS},
    }


if __name__ == "__main__":
    runs = [evaluate(seed) for seed in (21, 47, 89)]
    averages = {method: {metric: round(statistics.mean(run["methods"][method][metric] for run in runs), 3)
                         for metric in result} for method, result in runs[0]["methods"].items()}
    print(json.dumps({"training": 1000, "validation": 300, "holdout": 600, "runs": runs, "means": averages}, indent=2))
