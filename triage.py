"""Machine-failure triage: rank runs by failure risk.

Only the six process inputs are features. The five failure-mode
columns define the label, so using them would be leakage.
"""
import csv
import math
import random

FEATURE_COLUMNS = [
    "Type",
    "Air temperature [K]",
    "Process temperature [K]",
    "Rotational speed [rpm]",
    "Torque [Nm]",
    "Tool wear [min]",
]
FORBIDDEN_COLUMNS = ["UDI", "Product ID", "TWF", "HDF", "PWF", "OSF", "RNF"]
FAILURE_MODES = ["TWF", "HDF", "PWF", "OSF", "RNF"]
LABEL_COLUMN = "Machine failure"


def check_schema(fieldnames):
    missing = [c for c in FEATURE_COLUMNS + [LABEL_COLUMN] if c not in fieldnames]
    if missing:
        raise ValueError(f"missing columns: {missing}")
    leaked = [c for c in FEATURE_COLUMNS if c in FORBIDDEN_COLUMNS]
    if leaked:
        raise ValueError(f"leakage columns in features: {leaked}")


def row_to_features(row):
    # Type is a quality variant: L, M or H. One-hot it, no ordering implied.
    return [
        1.0 if row["Type"] == "L" else 0.0,
        1.0 if row["Type"] == "M" else 0.0,
        1.0 if row["Type"] == "H" else 0.0,
        float(row["Air temperature [K]"]),
        float(row["Process temperature [K]"]),
        float(row["Rotational speed [rpm]"]),
        float(row["Torque [Nm]"]),
        float(row["Tool wear [min]"]),
    ]


def add_interactions(features):
    """Add pairwise products of the five numeric inputs.

    A plain logistic model cannot express "low speed and high
    torque together". Products of the process inputs can, and they
    are still only process inputs — no failure-mode column enters.
    Divided by 1000 so the products stay in a trainable range
    before standardising.
    """
    numeric = features[3:]
    products = [a * b / 1000.0
                for i, a in enumerate(numeric) for b in numeric[i:]]
    return list(features) + products


def load_rows(path):
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        check_schema(reader.fieldnames)
        return [(row_to_features(r), int(r[LABEL_COLUMN])) for r in reader]


def load_rows_with_modes(path):
    """Same rows, plus failure modes for error analysis only.

    Modes are carried beside the label, never inside the features,
    so the leakage rule still holds.
    """
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        check_schema(reader.fieldnames)
        rows = []
        for r in reader:
            modes = tuple(m for m in FAILURE_MODES if int(r[m]))
            rows.append((row_to_features(r), int(r[LABEL_COLUMN]), modes))
        return rows


def stratified_split(rows, test_share=0.2, seed=42):
    rng = random.Random(seed)
    train, test = [], []
    for label in (0, 1):
        group = [r for r in rows if r[1] == label]
        rng.shuffle(group)
        cut = int(len(group) * test_share)
        test.extend(group[:cut])
        train.extend(group[cut:])
    rng.shuffle(train)
    rng.shuffle(test)
    return train, test


def standardise(train, test):
    means, scales = [], []
    for i in range(len(train[0][0])):
        values = [r[0][i] for r in train]
        mean = sum(values) / len(values)
        spread = math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))
        means.append(mean)
        scales.append(spread or 1.0)

    def apply(rows):
        return [([(x - means[i]) / scales[i] for i, x in enumerate(xs)], y)
                for xs, y in rows]

    return apply(train), apply(test)


def train_logistic(rows, epochs=300, rate=0.1):
    weights = [0.0] * len(rows[0][0])
    bias = 0.0
    # Weight failures up: only about 3 in 100 rows fail.
    positives = sum(y for _, y in rows)
    pos_weight = (len(rows) - positives) / max(positives, 1)
    for _ in range(epochs):
        grad_w = [0.0] * len(weights)
        grad_b = 0.0
        for xs, y in rows:
            score = bias + sum(w * x for w, x in zip(weights, xs))
            guess = 1.0 / (1.0 + math.exp(-score))
            weight = pos_weight if y else 1.0
            error = (guess - y) * weight
            for i, x in enumerate(xs):
                grad_w[i] += error * x
            grad_b += error
        for i in range(len(weights)):
            weights[i] -= rate * grad_w[i] / len(rows)
        bias -= rate * grad_b / len(rows)
    return weights, bias


def predict(weights, bias, xs):
    score = bias + sum(w * x for w, x in zip(weights, xs))
    return 1.0 / (1.0 + math.exp(-score))


def recall_at_inspection_rate(scored, rate=0.05):
    """Share of real failures inside the riskiest `rate` of runs."""
    ranked = sorted(scored, reverse=True)
    inspect = max(1, round(len(ranked) * rate))
    total_failures = sum(y for _, y in ranked)
    caught = sum(y for _, y in ranked[:inspect])
    return caught, total_failures, caught / total_failures


def average_precision(scored):
    """Ranking quality across every cutoff, not just one budget."""
    ranked = sorted(scored, reverse=True)
    total_failures = sum(y for _, y in ranked)
    caught = 0
    score = 0.0
    for rank, (_, y) in enumerate(ranked, start=1):
        if y:
            caught += 1
            score += caught / rank
    return score / total_failures


def mode_breakdown(scored_with_modes, rate=0.05):
    """Caught / total test failures per mode at one inspection rate.

    A failure can carry more than one mode, so the per-mode counts
    can add up to more than the number of failures caught.
    """
    ranked = sorted(scored_with_modes, reverse=True)
    inspect = max(1, round(len(ranked) * rate))
    top = ranked[:inspect]
    breakdown = {}
    for mode in FAILURE_MODES:
        total = sum(1 for _, y, modes in ranked if y and mode in modes)
        caught = sum(1 for _, y, modes in top if y and mode in modes)
        breakdown[mode] = (caught, total)
    no_mode_total = sum(1 for _, y, modes in ranked if y and not modes)
    no_mode_caught = sum(1 for _, y, modes in top if y and not modes)
    breakdown["none"] = (no_mode_caught, no_mode_total)
    return breakdown


def main(path="ai4i2020.csv"):
    rows = [(add_interactions(xs), y, modes)
            for xs, y, modes in load_rows_with_modes(path)]
    train, test = stratified_split(rows)
    plain_train = [(xs, y) for xs, y, _ in train]
    plain_test = [(xs, y) for xs, y, _ in test]
    plain_train, plain_test = standardise(plain_train, plain_test)
    weights, bias = train_logistic(plain_train)
    scored = [(predict(weights, bias, xs), y) for xs, y in plain_test]
    scored_with_modes = [
        (score, y, modes)
        for (score, y), (_, _, modes) in zip(scored, test)
    ]
    caught, total, recall = recall_at_inspection_rate(scored)
    print(f"rows {len(rows)}, failures {sum(y for _, y, _ in rows)}")
    print(f"test {len(test)} rows, {total} failures")
    for rate in (0.01, 0.05, 0.10, 0.20):
        rate_caught, _, rate_recall = recall_at_inspection_rate(scored, rate)
        print(f"inspect riskiest {rate:.0%} "
              f"({round(len(test) * rate)} runs): "
              f"catches {rate_caught}/{total} failures, "
              f"recall {rate_recall:.1%}")
    print(f"average precision {average_precision(scored):.3f}")
    print("at 5% inspection, caught/total by failure mode "
          "(modes can overlap):")
    for mode, (mode_caught, mode_total) in mode_breakdown(
            scored_with_modes).items():
        print(f"  {mode}: {mode_caught}/{mode_total}")


if __name__ == "__main__":
    main()
