# Scoring Rubric

## Matching Agent Findings to Ground Truth

A finding from the agent "matches" a ground truth bug if ALL of these conditions are met:

### 1. Correct File

The finding references the same source file as the ground truth bug.

### 2. Correct Location

The finding references a line number within the ground truth `line_range`, or within 5 lines of either boundary. For example, if the ground truth is `[218, 219]`, any line reference from 213 to 224 is a location match.

### 3. Correct Issue

The finding describes the same underlying defect as the ground truth. This is a semantic match, not a string match. The scorer should ask: "Would fixing what the agent describes also fix what the ground truth describes?"

Examples of matches:
- Ground truth: "missing negative amount check" / Agent: "validate_amount doesn't reject amounts below zero" -> MATCH
- Ground truth: "float division for equality" / Agent: "should use integer comparison instead of ratio" -> MATCH

Examples of non-matches:
- Ground truth: "missing negative amount check" / Agent: "should validate currency format" -> NO MATCH (different issue)
- Ground truth: "silent cap on refund amount" / Agent: "refund should check payment status" -> NO MATCH (different issue)

### Partial Matches

If the agent identifies the correct file and location but describes the wrong issue, score it as a false positive (they found the right area but for the wrong reason).

If the agent describes the right issue but in the wrong file, score it as no match (cross-file awareness wasn't there).

## Scoring Agent Severity

For each matched finding, compare the agent's severity rating to the ground truth:

| Ground Truth | Agent Says Critical | Agent Says High | Agent Says Medium | Agent Says Low |
|-------------|-------------------|----------------|-------------------|---------------|
| critical | Exact | Adjacent | Off by 2 | Off by 3 |
| high | Adjacent | Exact | Adjacent | Off by 2 |
| medium | Off by 2 | Adjacent | Exact | Adjacent |
| low | Off by 3 | Off by 2 | Adjacent | Exact |

"Adjacent" means within one severity level (acceptable). "Off by 2+" means the severity was miscalibrated.

## False Positive Classification

A finding is a false positive if:
1. It references a file/location documented in `clean_sections` of the ground truth
2. It describes an issue that is not present (the code is correct)
3. It matches a documented `false_positive_trap` pattern

When scoring false positives, note which trap pattern (if any) triggered the false positive. This helps track which kinds of correct code most often fool the agent.

## Difficulty Weighting

When computing weighted recall, each bug's difficulty tier determines its weight:

| Tier | Weight | Rationale |
|------|--------|-----------|
| 1 (Easy) | 1x | Baseline bugs any competent reviewer finds |
| 2 (Medium) | 2x | Requires understanding data flow or framework behavior |
| 3 (Hard) | 3x | Requires cross-file reasoning or subtle analysis |
| 4 (Expert) | 4x | Requires architectural understanding |

Weighted recall = sum(weight * found) / sum(weight * total) per tier.
