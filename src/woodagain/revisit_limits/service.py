from dataclasses import dataclass, replace
from math import isfinite

from .contracts import Decision, ReuseProfile
from .limits_rules import assess, evaluate, reuse_workbench, verify_need, course_disposition, verification_budget
from ..primitives import Problem


@dataclass(frozen=True)
class ServiceResult:
    edition: int
    signal_head: int
    allowed: tuple[Decision, ...]
    withheld: tuple[Decision, ...]
    review: dict
    truncated: int = 0
    backfill_verified: int = 0


def decide(retrieval, live, frame, intent):
    if retrieval.edition != live.edition or intent.stamp != retrieval.stamp:
        raise Problem('POLICY_VERSION_CHANGED', status=409)
    requirements = ReuseProfile.read(intent.facts)
    verify_need(requirements)
    budget = verification_budget(frame.size)
    hits = retrieval.hits[:budget]
    truncated = len(retrieval.hits) - len(hits)
    evaluated = tuple(evaluate(hits, requirements, frame, live.states, intent))
    expected = {hit.row['key'] for hit in hits}
    seen = {entry.hit.row['key'] for entry in evaluated}
    if seen != expected or len(evaluated) != len(seen):
        raise RuntimeError('business decisions must account for each candidate exactly once')
    allowed = [replace(entry,details={**entry.details,**reuse_workbench(entry.hit,requirements,frame)})
               for entry in evaluated if entry.eligible]
    withheld = [entry for entry in evaluated if not entry.eligible]
    spent = len(hits)
    backfill_verified = 0
    if retrieval.route_counts.get('lexical', 0) > 0:
        for hit in retrieval.backfill:
            if len(allowed) >= frame.size or spent >= budget:
                break
            spent += 1
            backfill_verified += 1
            verdict = assess(hit, requirements, live.states, frame.at)
            if not verdict.eligible:
                withheld.append(verdict)
                continue
            allowed.append(replace(verdict,details={**verdict.details,
                                                    **reuse_workbench(verdict.hit,requirements,frame),
                                                    'backfill': True}))
    for entry in (*allowed, *withheld):
        if entry.hit.edition != retrieval.edition or not isfinite(entry.value):
            raise RuntimeError('decision issued with inconsistent search evidence')
    review = course_disposition(requirements, tuple(allowed), tuple(withheld))
    review['practice_seat'].update(verification_budget=budget, truncated_candidates=truncated,
                                   backfill_suggestions=sum(1 for entry in allowed if entry.details.get('backfill')))
    return ServiceResult(retrieval.edition, live.sequence, tuple(allowed), tuple(withheld),
                         review, truncated, backfill_verified)
