"""Counterfactual evaluation of routing policies from logged decisions.

The loop's data is bandit feedback: an outcome is observed only for the
action actually taken. A new policy (new weights) cannot be judged on
actions it would have taken but the logging policy did not — those
rewards were never observed. The estimators here are honest about that.

Logging policy: the v1.0 scorer is a deterministic argmax — propensity
1.0 for the action taken, 0.0 for everything else. Under a deterministic
logging policy, inverse propensity scoring (IPS) is degenerate: for any
action the logger never took, the IPS weight is target/0, undefined
(Lawrence, Gajane & Riezler on counterfactual learning for MT). The
consequence is structural, not a bug to patch around: with deterministic
logs, the only unbiased offline estimate is *replay* — count only the
rounds where the target policy would have taken the same action as the
logger. Everything else is extrapolation, and this module says so.

What this module implements:
* ``replay_value`` — the agreement-subset estimate: mean reward over
  logged rounds where the target policy agrees with the logged action,
  plus support coverage (the fraction of rounds where they agree).
  Valid only as an estimate *on the agreement subset*; coverage below
  0.5 is reported as weak support.
* ``snips_value`` — self-normalized IPS. With logged propensities it
  reweights by target_prob / logged_propensity and normalizes by the
  sum of weights (lower variance than raw IPS at the cost of a small
  bias). With deterministic logs the weights are 1 on agreement rows
  and 0 elsewhere, so SNIPS == replay; the function still computes it
  so the same code path works once exploration is enabled.
* ``choose_exploratory`` — epsilon-greedy exploration over a ranking:
  with probability epsilon pick a uniform random non-top candidate
  (propensity epsilon/(k-1)), otherwise the top candidate (propensity
  1-epsilon). Exploration is OFF by default (epsilon=0): it routes
  suboptimally on purpose to buy data about untried actions, so it must
  be switched on deliberately by the operator, never silently. Logged
  propensities from exploration are what make future IPS/SNIPS
  estimates non-degenerate.

A "policy" here is a function ``policy(ranking) -> action`` where a
ranking is the scorer's list of {candidate, score, decision} dicts.
"""

import random

# Replay support below this fraction is reported as weak: the estimate
# covers too little of the logged data to speak for the policy.
MIN_SUPPORT_COVERAGE = 0.5


def replay_value(logged, target_policy):
    """Replay evaluation of ``target_policy`` on logged rounds.

    ``logged`` is a list of dicts with keys: ``ranking`` (the scorer's
    ranking list), ``action`` (the action taken), ``reward`` (0/1).
    Returns {"value", "n_support", "n_total", "coverage", "valid"}.
    ``value`` is the mean reward over agreement rounds, or None when
    there are no agreement rounds.
    """
    total = len(logged)
    if total == 0:
        return {"value": None, "n_support": 0, "n_total": 0,
                "coverage": 0.0, "valid": False}
    rewards = []
    for row in logged:
        target = target_policy(row["ranking"])
        if target == row["action"]:
            rewards.append(row["reward"])
    n_support = len(rewards)
    coverage = n_support / total
    return {
        "value": (sum(rewards) / n_support) if n_support else None,
        "n_support": n_support,
        "n_total": total,
        "coverage": coverage,
        "valid": coverage >= MIN_SUPPORT_COVERAGE,
    }


def snips_value(logged, target_policy):
    """Self-normalized IPS estimate of ``target_policy``.

    Each logged row needs ``propensity`` (the probability the logging
    policy assigned to the action it took) and ``reward``. The target
    policy is deterministic here, so its probability is 1 for the action
    it would take and 0 otherwise. Rows where the target disagrees get
    weight 0. Returns {"value", "n_support", "n_total", "coverage",
    "valid", "note"}. With deterministic logs this equals replay; the
    note says so.
    """
    total = len(logged)
    if total == 0:
        return {"value": None, "n_support": 0, "n_total": 0,
                "coverage": 0.0, "valid": False,
                "note": "no logged rounds"}
    weighted = 0.0
    weight_sum = 0.0
    n_support = 0
    deterministic = True
    for row in logged:
        target = target_policy(row["ranking"])
        propensity = row.get("propensity", 1.0)
        if propensity != 1.0:
            deterministic = False
        if target != row["action"]:
            continue
        if propensity <= 0:
            continue
        weight = 1.0 / propensity
        weighted += weight * row["reward"]
        weight_sum += weight
        n_support += 1
    coverage = n_support / total
    note = ("deterministic logging policy: SNIPS == replay; values for "
            "actions never taken are unidentified"
            if deterministic else
            "stochastic logging policy: IPS weights applied")
    return {
        "value": (weighted / weight_sum) if weight_sum else None,
        "n_support": n_support,
        "n_total": total,
        "coverage": coverage,
        "valid": coverage >= MIN_SUPPORT_COVERAGE and weight_sum > 0,
        "note": note,
    }


def choose_exploratory(ranking, epsilon=0.0, rng=None):
    """Pick an action from a ranking with epsilon-greedy exploration.

    ``ranking`` is a list of action names ordered best-first (the
    scorer's ranking). Returns (action, propensity): the top action
    with propensity 1-epsilon, or a uniform random non-top action with
    propensity epsilon/(k-1). epsilon=0 is pure exploitation (the
    scorer's own choice, propensity 1.0). The caller must record the
    returned propensity alongside the decision — without it, future
    counterfactual evaluation is invalid.
    """
    rng = rng or random.Random()
    if not ranking:
        return None, 0.0
    if len(ranking) == 1 or epsilon <= 0.0:
        return ranking[0], 1.0
    if epsilon >= 1.0:
        choice = rng.choice(ranking)
        return choice, 1.0 / len(ranking)
    if rng.random() < epsilon:
        choice = rng.choice(ranking[1:])
        return choice, epsilon / (len(ranking) - 1)
    return ranking[0], 1.0 - epsilon


def thompson_choice(candidates, posteriors=None, rng=None):
    """Pick an action by Thompson sampling over Beta posteriors.

    ``candidates`` is a list of action names. ``posteriors`` maps an
    action to (alpha, beta) — Beta(1+wins, 1+losses); actions with no
    posterior use the uniform prior Beta(1, 1). Each action draws one
    sample from its posterior (``random.betavariate`` — stdlib) and
    the highest draw wins. Uncertain actions sometimes draw high and
    get tried; known-poor ones rarely do. Returns (action, samples)
    where samples maps each action to its draw. Exploration only ever
    runs among candidates that already passed the scorer's hard gates
    — the caller must filter first; Thompson sampling never overrides
    a gate.
    """
    rng = rng or random.Random()
    posteriors = posteriors or {}
    if not candidates:
        return None, {}
    samples = {}
    for action in candidates:
        alpha, beta = posteriors.get(action, (1.0, 1.0))
        samples[action] = rng.betavariate(alpha, beta)
    best = max(candidates, key=lambda a: samples[a])
    return best, samples


def posteriors_from_checked(rows):
    """Beta posteriors per candidate from checked outcome rows.

    ``rows`` are dicts with ``candidate`` and ``verdict`` ('correct'
    counts as a win, 'wrong' as a loss). Returns {candidate:
    (alpha, beta)} with alpha = 1 + wins, beta = 1 + losses. The
    posterior mean is the shrunk success rate; the width is the
    uncertainty Thompson sampling explores.
    """
    posteriors = {}
    for row in rows:
        candidate = row.get("candidate")
        verdict = row.get("verdict")
        if candidate is None or verdict not in ("correct", "wrong"):
            continue
        alpha, beta = posteriors.get(candidate, (1.0, 1.0))
        if verdict == "correct":
            alpha += 1.0
        else:
            beta += 1.0
        posteriors[candidate] = (alpha, beta)
    return posteriors
