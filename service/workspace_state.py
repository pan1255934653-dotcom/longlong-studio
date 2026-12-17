"""Workspace JSON, active episode working copies and frozen job destinations."""
from timestamps import utc_timestamp
from copy import deepcopy
import json

from workspace_changes import copy_json_tree


MIRRORED_FIELDS = ('script', 'scriptRevisions', 'shots')


def episode_id(project, episode=None):
    return project.get('activeEpisodeId') if episode is None or episode is project or episode.get('id')==project.get('id') else episode.get('id')


def owner(project, identifier=None):
    key = identifier or project.get('activeEpisodeId')
    ep = next((e for e in project.get('episodes', []) if e['id'] == key), None)
    if ep is None:
        raise ValueError('原分集已删除或不存在，请先从回收站恢复分集。')
    return ep


def sync(project):
    ep = next((e for e in project.get('episodes', []) if e['id'] == project.get('activeEpisodeId')), None)
    if ep:
        ep.update({k: deepcopy(project.get(k, '' if k == 'script' else [])) for k in MIRRORED_FIELDS})
        ep['name'] = project.get('episode', ep['name'])
        sync_plan(ep)


def activate(project, identifier):
    ep = owner(project, identifier) if identifier else None
    project['activeEpisodeId'] = ep['id'] if ep else None
    project['episode'] = ep['name'] if ep else ''
    for key in MIRRORED_FIELDS:
        project[key] = deepcopy(ep.get(key, '' if key == 'script' else [])) if ep else ('' if key == 'script' else [])


def sync_plan(ep, clone=copy_json_tree):
    plan = next((x for x in ep.get('plans', []) if x['id'] == ep.get('activePlanId')), None)
    if plan:
        plan['shots'] = clone(ep.get('shots', []))
        plan['storyboardContext'] = clone(ep.get('storyboardContext', {}))


def ensure_plans(ep):
    if not ep.get('plans'):
        ep['activePlanId'] = ep['id'] + '-plan'
        ep['plans'] = [dict(id=ep['activePlanId'], name='原有分镜', shots=deepcopy(ep.get('shots', [])),
                           storyboardContext=deepcopy(ep.get('storyboardContext', {})),
                           sourceScript=ep.get('script', ''), createdAt=utc_timestamp())]
    sync_plan(ep)
    return ep['plans']


def job_scoped(job):
    return not (job.get('assetId') or job.get('canvasNodeId') or job.get('operation') == 'memory')


def job_episode(project, job):
    if not job_scoped(job):
        return project
    ep = owner(project, job.get('episodeId'))
    plan_id = job.get('planId')
    if not plan_id and job.get('targetId') and not any(s['id']==job['targetId'] for s in ep.get('shots', [])):
        historical=next((plan for plan in ep.get('plans', []) if any(s['id']==job['targetId'] for s in plan['shots'])), None)
        if historical:return historical
    if plan_id and job.get('operation') not in {'split', 'novel', 'assets'} and plan_id != ep.get('activePlanId', ep['id'] + '-plan'):
        plan = next((x for x in ep.get('plans', []) if x['id'] == plan_id), None)
        if plan is None:
            raise ValueError('原分镜方案不存在，任务结果仍保留。')
        return plan
    return working_episode(project, ep['id'])


def identify_review_notes(shots):
    """Give old notes a repeatable identity for concurrent editing and their episode mirrors."""
    for shot in shots:
        notes = shot.get('issues')
        if notes is None:
            continue
        if not isinstance(notes, list):
            notes = shot['issues'] = [notes]
        if all(isinstance(note, dict) and note.get('id') not in (None, '') for note in notes):
            continue
        used = {note['id'] for note in notes if isinstance(note, dict) and isinstance(note.get('id'), str)}
        for index, note in enumerate(notes):
            if isinstance(note, str):
                note = notes[index] = {'text': note}
            elif not isinstance(note, dict):
                note = notes[index] = {'text': json.dumps(note, ensure_ascii=False), 'legacyValue': note}
            if note.get('id') not in (None, ''):
                continue
            identifier = f"legacy-review-{shot['id']}-{index + 1}"
            while identifier in used:
                identifier += '-'
            note['id'] = identifier
            used.add(identifier)


def normalize(state, sync=False, *, readonly_mirrors=False):
    # Only the private before-image of a save can share its episode/plan views.
    clone = (lambda value: value) if readonly_mirrors else copy_json_tree
    for p in state.get('projects', []):
        p.setdefault('recycleBin', [])
        p.setdefault('canvas', {'nodes': [], 'edges': [], 'zoom': 1, 'pan': {'x': 0, 'y': 0}})
        if not p.get('episodes') and not p.get('episodesInitialized'):
            eid = p['id'] + '-ep1'
            p['episodes'] = [dict(id=eid, name=p.get('episode', '第01集'), **{k: deepcopy(p.get(k, [] if k != 'script' else '')) for k in MIRRORED_FIELDS})]
            p['activeEpisodeId'] = eid
        p['episodesInitialized'] = True
        if not p['episodes']:
            activate(p, None)
        active = next((e for e in p['episodes'] if e['id'] == p.get('activeEpisodeId')), p['episodes'][0] if p['episodes'] else None)
        if active:
            p['activeEpisodeId'] = active['id']
        if sync and active:
            active.update({k: clone(p.get(k, active.get(k))) for k in MIRRORED_FIELDS})
            active['name'] = p.get('episode', active['name'])
        elif active:
            # Root fields remain a compatible working copy of the active episode.
            for k in MIRRORED_FIELDS:
                if k not in p:p[k]=deepcopy(active.get(k, [] if k != 'script' else ''))
        if sync:
            for e in p['episodes']: sync_plan(e, clone)
        identify_review_notes(p.get('shots', []))
        for episode in p['episodes']:
            identify_review_notes(episode.get('shots', []))
            for plan in episode.get('plans', []):
                identify_review_notes(plan.get('shots', []))
        p.setdefault('archived', False)
        p.setdefault('budget',None)
        p.setdefault('spent',0)
        p.setdefault('spentUnknown',0)
        for a in p.get('assets', []):
            a.setdefault('aliases', [])
            a.setdefault('versions', [])
    return state


def working_episode(p, episode_id=None):
    if not p.get('episodes'):
        raise ValueError('请先导入剧本或新建分集。')
    if not episode_id or episode_id == p.get('activeEpisodeId'):
        return p
    ep = next((e for e in p.get('episodes', []) if e['id'] == episode_id), None)
    if ep is None:
        raise ValueError('分集不存在。')
    return ep


def storyboard_context(p,ep):
    # Active-episode working copies mirror only MIRRORED_FIELDS; shared metadata stays
    # on its owning episode so switching tabs cannot overwrite another plan.
    if ep is p:ep=next(e for e in p['episodes'] if e['id']==p['activeEpisodeId'])
    return ep.get('storyboardContext',{})
