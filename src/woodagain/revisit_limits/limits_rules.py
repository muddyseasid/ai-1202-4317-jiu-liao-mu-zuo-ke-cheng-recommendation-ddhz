from ..primitives import Problem
from collections import Counter

from .contracts import allow, refuse


def unseen_exposures(es, member, instant):
    return {impression['receipt'] for impression in es if impression['arm'] == member and instant-impression['at'] < 7*86400}


def verification_budget(size):
    """每单核验预算：各路召回的融合候选与补缺共用，随请求的结果数量上限伸缩。"""
    return max(8, size*2)


def assess(hit, artisan, states, instant):
    """核验单个候选班次，返回可报或拒收的裁决。"""
    sheet = hit.row['fields']
    matched = set(artisan.materials) & set(sheet['materials'])
    if not matched or not set(sheet['tools']).issubset(artisan.tools):
        return refuse(hit, 'MATERIAL_OR_TOOL_UNAVAILABLE')
    if sheet['skill'] > artisan.skill or sheet['hours'] > artisan.hours or sheet['free_seats'] == 0:
        return refuse(hit, 'SESSION_NOT_BOOKABLE')
    observed = states.get(hit.row['key'])
    dates = unseen_exposures(observed.exposure if observed else (), artisan.profile, instant)
    if len(dates) >= artisan.frequency_cap:
        return refuse(hit, 'RECENT_EXPOSURE_LIMIT', times=len(dates))
    base = len(matched)/max(1,len(set(sheet['materials'])))
    score = base*2 + hit.score - len(dates)*0.8
    return allow(hit, 'SESSION_SUGGESTED', score, facilitator=sheet['facilitator'],
                 material_overlap=sorted(matched), prior_impressions=len(dates))


def evaluate(hits, artisan, frame, states, intent):
    qualified, no_session = [], []
    for hit in hits:
        verdict = assess(hit, artisan, states, frame.at)
        (qualified if verdict.eligible else no_session).append(verdict)
    seen = Counter()
    picked = []
    while qualified:
        best = min(qualified, key=lambda entry: (seen[entry.details['facilitator']],-entry.value,entry.hit.row['key']))
        qualified.remove(best)
        seen[best.details['facilitator']] += 1
        picked.append(best)
    return picked + no_session


def facilitator_usage(entries):
    groups = Counter(course.details['facilitator'] for course in entries)
    return {'facilitators': dict(sorted(groups.items())), 'bookable_sessions': sum(groups.values())}



def reuse_workbench(hit, requirements, frame):
    """Only materials supplied by this attendee count toward the fit."""
    listing = hit.row
    row = listing['fields']
    value = len(set(row['materials']) & set(requirements.materials))
    return {
        'covered_material_types': round(value, 6),
        'published_materials': row['materials'],
        'listing_revision': listing['revision'],
        'record_opens': listing['opens'],
        'record_closes': listing['closes'],
    }


def verify_need(self):
    if not self.materials or not self.tools:
        raise Problem('MATERIAL_TOOL_LIST_REQUIRED')



def course_disposition(requirements, confirmed, excluded):
    review = {
        'max_prior_exposures': requirements.frequency_cap,
        'materials_available': len(requirements.materials),
        'available_hours': requirements.hours,
    }
    effects = {reason:0 for reason in ('RECENT_EXPOSURE_LIMIT', 'SESSION_NOT_BOOKABLE')}
    measurements = {}
    for decision in confirmed:
        part = decision.details.get('prior_impressions')
        if part is not None:
            measurements[decision.hit.row['key']] = part
    for deferred in excluded:
        restriction = deferred.reason
        if restriction in effects:
            effects[restriction] += 1
    review['dispositions'] = effects
    review['observed_prior_impressions'] = measurements
    review['material_checks_complete'] = all(item.hit.row['revision']>0 for item in confirmed)
    review['facilitator_usage'] = facilitator_usage(confirmed)
    return {'practice_seat':review}
