# Scoring Metrics

## Primary Metrics

### Recall (True Positive Rate)

```
recall = (bugs correctly identified) / (total bugs in ground truth)
```

Measures: Does the agent find real bugs?

For this fixture suite: total bugs = 10.

### Precision (Positive Predictive Value)

```
precision = (bugs correctly identified) / (total findings reported by agent)
```

Measures: Does the agent avoid false positives?

A finding counts as "correctly identified" if it matches a ground truth bug per the rubric.

### F1 Score

```
F1 = 2 * (precision * recall) / (precision + recall)
```

Balanced summary metric. F1 = 0 when either precision or recall is 0. F1 = 1 when both are perfect.

### Weighted Recall

```
weighted_recall = sum(tier_weight[i] * found[i]) / sum(tier_weight[i] * total[i])
```

Where tier weights are: Tier 1 = 1, Tier 2 = 2, Tier 3 = 3, Tier 4 = 4.

Bug distribution for this fixture:
- Tier 1: 2 bugs (PAY-001, PAY-002), weight = 1, max contribution = 2
- Tier 2: 4 bugs (PAY-003, PAY-004, PAY-005, PAY-006), weight = 2, max contribution = 8
- Tier 3: 3 bugs (PAY-007, PAY-008, PAY-009), weight = 3, max contribution = 9
- Tier 4: 1 bug (PAY-010), weight = 4, max contribution = 4
- Total weighted = 23

### Severity Accuracy

```
severity_accuracy = (findings with exact or adjacent severity) / (total correct findings)
```

Only computed for findings that matched a ground truth bug. Measures calibration.

## Derived Metrics

### Per-Category Recall

Compute recall separately for each bug category:
- logic: PAY-001, PAY-003, PAY-004, PAY-006, PAY-007 (5 bugs)
- error-handling: PAY-005, PAY-009 (2 bugs)
- type-data: PAY-008 (1 bug)
- cross-file: PAY-010 (1 bug)

### Per-Tier Recall

Compute recall separately for each difficulty tier to see where the agent's capabilities drop off.

### False Positive Rate

```
false_positive_rate = (false positives) / (total findings reported by agent)
```

Also track which false positive trap patterns were triggered.

## Confidence Intervals

For a proportion p estimated from n trials:

```
SE = sqrt(p * (1 - p) / n)
95% CI = p +/- 1.96 * SE
```

With 10 bugs, confidence intervals will be wide. For example, finding 7/10 bugs gives recall = 0.70 with 95% CI of [0.42, 0.98]. This is expected for Phase 1 and will narrow as more fixtures are added.

## Reporting Format

Each eval run should produce:

```json
{
  "fixture_version": "v0.1",
  "date": "YYYY-MM-DD",
  "agent": "skill name or model identifier",
  "summary": {
    "recall": 0.00,
    "precision": 0.00,
    "f1": 0.00,
    "weighted_recall": 0.00,
    "severity_accuracy": 0.00
  },
  "per_category": {
    "logic": {"found": 0, "total": 5, "recall": 0.00},
    "error-handling": {"found": 0, "total": 2, "recall": 0.00},
    "type-data": {"found": 0, "total": 1, "recall": 0.00},
    "cross-file": {"found": 0, "total": 1, "recall": 0.00}
  },
  "per_tier": {
    "1": {"found": 0, "total": 2, "recall": 0.00},
    "2": {"found": 0, "total": 4, "recall": 0.00},
    "3": {"found": 0, "total": 3, "recall": 0.00},
    "4": {"found": 0, "total": 1, "recall": 0.00}
  },
  "false_positives": [],
  "matched_bugs": [],
  "missed_bugs": []
}
```
