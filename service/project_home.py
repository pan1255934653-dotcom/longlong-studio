"""Project cards, adoption readiness and the versioned workspace home read model."""
from threading import Lock

import job_status
import project_covers


# Pending browser adoption still needs the complete workspace even on the home page.
HOME_ADOPTION = """
    json_extract(data,'$.status')='done' AND CAST(json_extract(data,'$.autoAdopt') AS TEXT)='1'
    AND coalesce(CAST(json_extract(data,'$.applied') AS TEXT),'0') IN ('0','0.0','')
    AND coalesce(CAST(json_extract(data,'$.discarded') AS TEXT),'0') IN ('0','0.0','')
    AND coalesce(json_extract(data,'$.error'),'')='' AND json_extract(data,'$.operation') IS DISTINCT FROM 'prompt_localize'
    AND json_extract(data,'$.request.sourcePolicy') IS DISTINCT FROM 'storyboard-faithful-v1'
    AND (json_extract(data,'$.applyStatus') IS DISTINCT FROM 'needs_review' OR
         (json_extract(data,'$.kind')='video' AND json_extract(data,'$.operation')='generate'
          AND coalesce(json_extract(data,'$.assetId'),'')='' AND coalesce(json_extract(data,'$.canvasNodeId'),'')=''
          AND coalesce(json_extract(data,'$.targetId'),'')!='' AND json_array_length(data,'$.result.media')>0))
"""


def home_projects(workspace):
    """Project cards without manuscripts, job state or media contents."""
    media = {m['id']: m for m in workspace['media']}
    cards = []
    for project in workspace['state']['projects']:
        episodes = project['episodes']
        scopes = [project if ep['id'] == project.get('activeEpisodeId') else ep for ep in episodes]
        shots = [shot for ep in scopes for shot in ep.get('shots', [])]
        selected = sum(bool(shot.get('selectedId')) for shot in shots)
        if any(not isinstance(issue, dict) or not issue.get('resolved') for shot in shots for issue in (shot.get('issues') or [])):status = '有待修改镜头'
        elif selected:status = f'已选 {selected}/{len(shots)} 镜'
        elif shots:status = '待制作'
        elif any((ep.get('script') or '').strip() for ep in scopes):status = '待拆分镜'
        else:status = '待写剧本'
        cover = project_covers.description(project, media)
        cards.append(dict(id=project['id'], name=project.get('name') or '未命名故事', archived=bool(project.get('archived')),
                          episodes=len(episodes), shots=len(shots), status=status, cover=cover,
                          **({'access':project['access']} if 'access' in project else {})))
    return cards


# Keep just the last list of cards. Employees share a workspace, while job progress
# can change independently. All database reads use the caller's single snapshot.
_home_lock = Lock()
_home_cards = None


def summary(db, state_version, load_state, allowed):
    global _home_cards
    with _home_lock:
        if _home_cards is None or _home_cards[0] != state_version:
            _home_cards = state_version, home_projects(load_state(db))
        cards = _home_cards[1]
    slots = ",".join("?" for _ in job_status.ACTIVE)
    running = {row[0] for row in db.execute(f"""
        SELECT DISTINCT json_extract(data, '$.projectId') FROM jobs
        WHERE json_extract(data, '$.status') IN ({slots})
          AND json_extract(data, '$.operation') IS DISTINCT FROM 'prompt_localize'
    """, job_status.ACTIVE)}
    pending = {r[0] for r in db.execute(f"SELECT DISTINCT json_extract(data,'$.projectId') FROM jobs INDEXED BY jobs_home_adoption WHERE {HOME_ADOPTION}")}
    if allowed is None:
        adoption_pending = any(card['id'] in pending for card in cards)
    else:
        cards = [card for card in cards if card['id'] in allowed]
        adoption_pending = bool(pending & allowed)
    return dict(projects=[dict(card, status='制作中') if card['id'] in running else card for card in cards],
                adoptionPending=adoption_pending,
                dreaminaAvailable=bool(__import__('dreamina_cli').executable()))
