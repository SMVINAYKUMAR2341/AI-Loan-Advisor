"""Offline evaluation of the unadjusted class-0 score.

Run python -B -m app.ml.evaluation holdout.jsonl [--reference baseline.jsonl]
from backend. Each line contains a unique pseudonymous id, features (the
original request), class0 (integer 1 if the observed outcome matches class 0,
else 0), and optionally group (audit cohort). Reference rows need only id
and features. Supply independent, disjoint samples excluded from training.
Confirm label semantics externally before interpreting any metrics. The 0.5
cutoff is diagnostic only. Group gaps and score shifts warrant investigation,
not conclusions about fairness or lending decisions. No fitting or writes.
"""
import argparse
import json
from collections import Counter, defaultdict
from math import log


def metrics(pairs):
    bins = defaultdict(list)
    positives = hits = selected = correct = 0
    squared_error = 0.0
    for score, label in pairs:
        predicted = score >= 0.5
        positives += label
        selected += predicted
        hits += predicted * label
        correct += predicted == label
        squared_error += (score - label) ** 2
        bins[min(9, int(score * 10))].append((score, label))
    n = len(pairs)
    negatives = n - positives
    return {
        "count": n, "accuracy": correct / n, "brier": squared_error / n,
        "expected_calibration_error": sum(
            abs(sum(p - y for p, y in bucket)) for bucket in bins.values()
        ) / n,
        "positive_rate": selected / n,
        "true_positive_rate": hits / positives if positives else None,
        "false_positive_rate": (selected - hits) / negatives if negatives else None,
    }


def score_psi(current, reference):
    """Population stability index over ten fixed score bins with half-count smoothing."""
    def distribution(scores):
        counts = Counter(min(9, int(p * 10)) for p in scores)
        return [(counts[i] + 0.5) / (len(scores) + 5) for i in range(10)]

    return sum((p - q) * log(p / q)
               for p, q in zip(distribution(current), distribution(reference)))


def evaluate(analyze, holdout, reference=None):
    seen = set()
    versions = set()
    groups = defaultdict(list)
    exclusions = Counter()

    def collect(rows, sample):
        scores = []
        for row in rows:
            key = row["id"]
            if not isinstance(key, str) or not key.strip() or key.strip() in seen:
                raise ValueError("Missing, duplicate or overlapping sample ID")
            seen.add(key.strip())
            if sample == "holdout":
                label = row["class0"]
                group = row.get("group", "unspecified")
                if type(label) is not int or label not in (0, 1) or not isinstance(group, str):
                    raise ValueError("Expected binary class0 and a string cohort")
            meta = analyze(row["features"])["inference_metadata"]
            score = meta["raw_class0_score"]
            if score is None:
                exclusions[sample + ":" + str(meta["fallback_reason"])] += 1
                continue
            if not 0 <= score <= 1:
                raise ValueError("Invalid raw score")
            versions.add((meta["model_version"], meta["artifact_id"], meta["feature_schema_version"]))
            scores.append(score)
            if sample == "holdout":
                groups[group].append((score, label))
        if not scores:
            raise ValueError(f"No model scores in {sample}")
        return scores

    current = collect(holdout, "holdout")
    baseline = collect(reference, "reference") if reference is not None else None
    if len(versions) != 1:
        raise ValueError("Mixed scoring versions")
    version, artifact, schema = versions.pop()
    cohorts = {name: metrics(rows) for name, rows in groups.items()}
    gaps = {}
    for metric in ("positive_rate", "true_positive_rate", "false_positive_rate"):
        rates = [c[metric] for c in cohorts.values() if c[metric] is not None]
        gaps[metric] = max(rates) - min(rates) if len(rates) > 1 else None
    return {
        "model_version": version, "artifact_id": artifact, "feature_schema_version": schema,
        "target": "raw_class0", "threshold": 0.5, "excluded": dict(exclusions),
        "overall": metrics([pair for rows in groups.values() for pair in rows]),
        "groups": cohorts, "group_rate_ranges": gaps,
        "reference_count": len(baseline) if baseline else 0,
        "score_psi": score_psi(current, baseline) if baseline else None,
    }


def read_rows(path):
    with open(path, encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


if __name__ == "__main__":
    from app.ml.loan_advisor import LoanAdvisor

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("holdout")
    parser.add_argument("--reference")
    args = parser.parse_args()
    report = evaluate(LoanAdvisor().analyze, read_rows(args.holdout),
                      read_rows(args.reference) if args.reference else None)
    print(json.dumps(report, indent=2, allow_nan=False))
