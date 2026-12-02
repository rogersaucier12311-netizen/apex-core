"""Statistics for the calibration loop — stdlib only.

Methods and their external grounding (see README.md "External sources"
for full citations):
* Platt scaling (Platt 1999; Niculescu-Mizil & Caruana 2005): fit
  P(correct | score) = sigmoid(a*score + b) by maximum likelihood.
  Two parameters, hard to overfit — the right choice when the checked
  set is small (n ~ 30-100). Isotonic regression was considered and
  rejected: it overfits when data is scarce, which is exactly this
  loop's regime. A 2026 benchmark (Manokhin & Grønhaug) found Platt
  improves log-loss in only ~50% of runs on modern tabular models, so
  the fitted map is used as a diagnostic and threshold guide, never as
  unvalidated truth — the holdout gate in the calibrator is the guard.
* Brier score: mean squared gap between predicted probability and
  outcome; a strictly proper scoring rule.
* Beta-binomial shrinkage: a bucket's accuracy is reported as the raw
  rate and as the Beta(2, 2) posterior mean (k+2)/(n+4) — small samples
  are pulled toward 0.5 instead of crowning a 1/1 bucket.
* Point-biserial correlation: the per-factor predictive value — the
  correlation between a factor's value and correctness (0/1).
* PSI (population stability index): sum over bins of
  (actual% - expected%) * ln(actual% / expected%); < 0.1 stable,
  0.1-0.25 moderate, >= 0.25 significant (credit-scorecard convention).
* DDM (drift detection method, Gama et al.): treat the error stream as
  Bernoulli; track the running error rate p_t and its std s_t, remember
  the minimum (p_min, s_min); warning at p_t + s_t >= p_min + 2*s_min,
  drift at p_t + s_t >= p_min + 3*s_min.
"""

import math


def _sigmoid(z):
    if z > 30:
        return 1.0
    if z < -30:
        return 0.0
    return 1.0 / (1.0 + math.exp(-z))


def weighted_mean(values, weights):
    total_w = sum(weights)
    if total_w == 0:
        return None
    return sum(v * w for v, w in zip(values, weights)) / total_w


def weighted_std(values, weights, mean=None):
    total_w = sum(weights)
    if total_w == 0:
        return None
    if mean is None:
        mean = weighted_mean(values, weights)
    var = sum(w * (v - mean) ** 2 for v, w in zip(values, weights)) / total_w
    return math.sqrt(var)


def point_biserial(factor_values, correct_flags, weights=None):
    """Correlation between a continuous factor and a binary outcome.

    ``correct_flags`` are 1 (correct) / 0 (wrong). Returns None when
    the factor has no variance or either class is absent.
    """
    n = len(factor_values)
    if n == 0:
        return None
    if weights is None:
        weights = [1.0] * n
    p = weighted_mean(correct_flags, weights)
    if p is None or p == 0.0 or p == 1.0:
        return None
    mean_all = weighted_mean(factor_values, weights)
    std_all = weighted_std(factor_values, weights, mean_all)
    if std_all is None or std_all == 0.0:
        return None
    ones = [v for v, c in zip(factor_values, correct_flags) if c == 1]
    zeros = [v for v, c in zip(factor_values, correct_flags) if c == 0]
    w1 = [w for w, c in zip(weights, correct_flags) if c == 1]
    w0 = [w for w, c in zip(weights, correct_flags) if c == 0]
    mean1 = weighted_mean(ones, w1)
    mean0 = weighted_mean(zeros, w0)
    if mean1 is None or mean0 is None:
        return None
    return (mean1 - mean0) / std_all * math.sqrt(p * (1.0 - p))


def beta_posterior_mean(correct, total, alpha=2.0, beta=2.0):
    """Shrunk accuracy estimate: Beta(alpha, beta) prior, (k+a)/(n+a+b).

    Default prior Beta(2, 2) — centred at 0.5 with the weight of four
    pseudo-observations. A bucket with 1/1 correct reports 0.60, not
    1.00; a bucket with 40/50 reports 0.78, barely moved from 0.80.
    """
    if total < 0 or correct < 0 or correct > total:
        raise ValueError("invalid counts: %r/%r" % (correct, total))
    return (correct + alpha) / (total + alpha + beta)


def fit_platt(scores, labels, iterations=1000, lr=0.5):
    """Fit P(correct | score) = sigmoid(a*score + b) by gradient descent.

    ``labels`` are 1 (correct) / 0 (wrong). Returns (a, b) or None when
    the fit is degenerate (a single class, or fewer than 10 points —
    Platt on fewer points is noise, not a fit). 1000 iterations at
    lr 0.5: the loss is smooth (Lipschitz ~0.5 for scores in [0, 1]),
    so this converges where 200 iterations at lr 0.1 underfits
    badly (a stuck near 1.6 on separable data whose MLE slope is
    ~15). On perfectly separable data the MLE slope is unbounded, so
    the fit stops at a large finite slope — the map is a diagnostic,
    and its holdout Brier is what the calibrator trusts.
    """
    n = len(scores)
    if n < 10 or len(set(labels)) < 2:
        return None
    a, b = 1.0, 0.0
    for _ in range(iterations):
        ga = 0.0
        gb = 0.0
        for s, y in zip(scores, labels):
            p = _sigmoid(a * s + b)
            err = p - y
            ga += err * s
            gb += err
        a -= lr * ga / n
        b -= lr * gb / n
    return (a, b)


def platt_probability(score, platt):
    """Calibrated probability of correctness for a raw score."""
    if platt is None:
        return None
    a, b = platt
    return _sigmoid(a * score + b)


def brier_score(probabilities, labels):
    """Mean squared gap between predicted probability and outcome."""
    if not probabilities:
        return None
    return sum((p - y) ** 2 for p, y in zip(probabilities, labels)) \
        / len(probabilities)


def error_rate(labels):
    """Misclassification rate: fraction wrong among correct/wrong labels.

    ``labels`` are 1 (correct) / 0 (wrong). Unknowns must be excluded
    by the caller — they are never counted as wrong.
    """
    if not labels:
        return None
    return 1.0 - sum(labels) / len(labels)


def population_stability_index(reference, current, bins=10):
    """PSI between two samples of scores in [0, 1].

    10 equal-width bins; proportions floored at 1e-4 to avoid log(0).
    Returns None when either sample has fewer than 30 points — the
    0.1/0.25 bands assume reasonable bin sizes and noise inflates PSI
    on small samples.
    """
    if len(reference) < 30 or len(current) < 30:
        return None
    def proportions(values):
        counts = [0] * bins
        for v in values:
            idx = min(bins - 1, max(0, int(v * bins)))
            counts[idx] += 1
        total = len(values)
        return [max(c / total, 1e-4) for c in counts]
    expected = proportions(reference)
    actual = proportions(current)
    return sum((a - e) * math.log(a / e)
               for a, e in zip(actual, expected))


def psi_band(psi):
    """Interpret a PSI value per the credit-scorecard convention."""
    if psi is None:
        return "insufficient data"
    if psi < 0.1:
        return "stable"
    if psi < 0.25:
        return "moderate drift"
    return "significant drift"


def ddm_status(errors):
    """Drift Detection Method over an error stream (0/1, in time order).

    Returns {"status": "stable"|"warning"|"drift", "p": ..., "p_min": ...}.
    Warning: p_t + s_t >= p_min + 2*s_min. Drift: >= p_min + 3*s_min.
    Needs at least 30 points before it can fire — before that the
    running minimum is meaningless. Burn-in: the minimum is tracked
    only from t >= 30, and only at points with nonzero variance. An
    error-free start otherwise pins p_min = s_min = 0, which makes the
    drift threshold 0 and any later error rate read as drift
    (cold-start false alarm, Dec 2026: 40 outcomes, first two correct,
    p_min 0.0, final p 0.325, loop frozen on a falling error rate).
    """
    if len(errors) < 30:
        return {"status": "insufficient data",
                "p": (sum(errors) / len(errors)) if errors else None,
                "p_min": None}
    p_min = None
    s_min = None
    p_t = 0.0
    s_t = 0.0
    for t, err in enumerate(errors, start=1):
        p_t = sum(errors[:t]) / t
        s_t = math.sqrt(p_t * (1.0 - p_t) / t) if t > 0 else 0.0
        if t >= 30 and s_t > 0 and (
                p_min is None or (p_t + s_t) < (p_min + s_min)):
            p_min, s_min = p_t, s_t
    if p_min is None:
        # No error has occurred anywhere in the stream.
        return {"status": "stable", "p": p_t, "p_min": 0.0}
    if p_t + s_t >= p_min + 3 * s_min:
        status = "drift"
    elif p_t + s_t >= p_min + 2 * s_min:
        status = "warning"
    else:
        status = "stable"
    return {"status": status, "p": p_t, "p_min": p_min}


def expected_calibration_error(probabilities, labels, bins=10):
    """ECE / MCE over ``bins`` equal-width probability bins (A1).

    ``probabilities`` are predicted P(correct) in [0, 1], ``labels``
    are 1 (correct) / 0 (wrong). ECE = sum_b (n_b/N) * |acc(b) -
    conf(b)|; MCE is the worst bin. Returns {"ece", "mce", "bins"}
    with per-bin (lo, hi, n, mean_prob, accuracy), or None when the
    input is empty. A perfectly calibrated but constant predictor
    scores ECE 0 with AUC 0.5 — report AUC alongside (see ``auc``).
    """
    n = len(probabilities)
    if n == 0:
        return None
    bin_rows = []
    ece = 0.0
    mce = 0.0
    for b in range(bins):
        lo = b / bins
        hi = (b + 1) / bins
        members = [(p, y) for p, y in zip(probabilities, labels)
                   if (lo <= p < hi) or (b == bins - 1 and p == 1.0)]
        if not members:
            bin_rows.append({"bin": (lo, hi), "n": 0, "mean_prob": None,
                             "accuracy": None})
            continue
        mean_prob = sum(p for p, _ in members) / len(members)
        accuracy = sum(y for _, y in members) / len(members)
        gap = abs(accuracy - mean_prob)
        ece += (len(members) / n) * gap
        mce = max(mce, gap)
        bin_rows.append({"bin": (lo, hi), "n": len(members),
                         "mean_prob": mean_prob, "accuracy": accuracy})
    return {"ece": ece, "mce": mce, "bins": bin_rows}


def auc(scores, labels):
    """Ranking quality: area under the ROC curve (Mann-Whitney U).

    ``labels`` are 1 (correct) / 0 (wrong). Returns None when either
    class is absent. A score that ranks correct decisions above wrong
    ones scores near 1.0; a constant score scores 0.5.
    """
    pos = [s for s, y in zip(scores, labels) if y == 1]
    neg = [s for s, y in zip(scores, labels) if y == 0]
    if not pos or not neg:
        return None
    wins = 0.0
    for p in pos:
        for q in neg:
            if p > q:
                wins += 1.0
            elif p == q:
                wins += 0.5
    return wins / (len(pos) * len(neg))


def log_loss(probabilities, labels, eps=1e-15):
    """Mean log-loss (cross-entropy) of predicted probabilities."""
    if not probabilities:
        return None
    total = 0.0
    for p, y in zip(probabilities, labels):
        p = min(max(p, eps), 1.0 - eps)
        total += -(y * math.log(p) + (1 - y) * math.log(1 - p))
    return total / len(probabilities)


def decay_weight(age_ms, half_life_ms=90 * 24 * 60 * 60 * 1000):
    """Exponential time-decay weight for evidence (A6, forgetting).

    Default half-life 90 days: evidence 90 days old counts half,
    180 days old a quarter. A candidate that *was* good does not
    coast forever. Returns a weight in (0, 1].
    """
    if age_ms <= 0:
        return 1.0
    return 0.5 ** (age_ms / half_life_ms)
