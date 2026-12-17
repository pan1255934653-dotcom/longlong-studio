"""Novel/chapter and storyboard import available to API clients without the UI."""
import workspace_runtime
from timestamps import utc_timestamp
import project_access
import workspace_state
from copy import deepcopy
import csv
import io
import storyboard_result
import json
import re
from uuid import uuid4

import job_status
import episodes as E
import project_metadata as PM
from script_sections import parse_chapters
from storyboard_rows import FIELDS, header_field, storyboard_shot, storyboard_table
import storyboard as SB


def text_storyboard_row(text):
    """Read explicit field labels without asking a model to redesign a shot."""
    fields, prefix, current = {}, [], None
    for line in text.splitlines():
        label = re.match(r'^\s*([^:：]{1,24})[:：]\s*(.*)$', line)
        field = header_field(label[1]) if label else None
        if field in FIELDS:
            current = field
            fields.setdefault(field, []).append(label[2])
        elif current:
            fields[current].append(line)
        else:
            prefix.append(line)
    if not fields:
        return text
    row = {key: '\n'.join(lines).strip() for key, lines in fields.items()}
    before = '\n'.join(prefix).strip()
    if before:
        heading, _, rest = before.partition('\n')
        if re.fullmatch(r'(?:镜头|SH|Shot)\s*\d+.*', heading, re.I):
            row.setdefault('title', heading)
            before = rest.strip()
        if before:
            row['action'] = '\n'.join(filter(None, [before, row.get('action')]))
    row['source'] = text
    return row


def parse_storyboard(text, fmt='auto', existing_ids=(), details=None):
    clean = re.sub(r'^```(?:json|csv|markdown|md)?\s*\n?|\n?```$', '', text.lstrip('\ufeff').strip(), flags=re.I)
    import storyboard_prose as SP
    if fmt in {'auto','text'} and SP.GROUP.search(clean):
        if details is not None:details.update(defaultDurationCount=0,separation='screenplay')
        return SB.shots_from(SP.parse(clean),existing_ids)
    separator = r'(?m)^[ \t]*-+[ \t]*\r?$'
    first_line = clean.split('\n', 1)[0]
    has_table_header = False
    if fmt == 'auto' and re.search(separator, clean) and not clean.startswith(('[', '{', '|')):
        try:
            has_table_header = any(header_field(cell) for cell in next(csv.reader([first_line], delimiter='\t' if '\t' in first_line else ','), []))
        except csv.Error:
            pass  # A long prose line is not a CSV header; keep explicit boundaries.
    separated_text = fmt == 'auto' and re.search(separator, clean) and not has_table_header
    if fmt == 'json' or (fmt == 'auto' and clean.startswith(('[', '{'))):
        try:
            parsed = json.loads(clean)
        except json.JSONDecodeError as error:
            raise ValueError(f'分镜 JSON 格式不完整或不正确，请检查第{error.lineno}行第{error.colno}列。') from None
        if not isinstance(parsed, (list, dict)):
            raise ValueError('JSON需要shots分镜数组。')
        rows = parsed if isinstance(parsed, list) else next((parsed[k] for k in ('shots', 'storyboard', 'items') if k in parsed), None)
        if not isinstance(rows, list):
            raise ValueError('JSON需要shots分镜数组。')
    elif fmt == 'markdown' or (fmt == 'auto' and clean.lstrip().startswith('|')):
        table = [[cell.strip().replace('\\|', '|') for cell in re.split(r'(?<!\\)\|', line.strip().strip('|'))] for line in clean.splitlines() if line.strip().startswith('|')]
        table = [row for row in table if not all(re.fullmatch(r':?-+:?', cell) for cell in row)]
        if len(table) < 2:
            raise ValueError('Markdown表格需要表头和分镜行。')
        rows, info = storyboard_table(table)
        if details is not None:
            details.update(table=info)
    elif fmt in {'csv', 'tsv'} or (fmt == 'auto' and not separated_text and any(mark in first_line for mark in (',', '\t'))):
        try:
            delimiter = '\t' if fmt == 'tsv' or (fmt == 'auto' and '\t' in clean.split('\n', 1)[0]) else ','
            table = list(csv.reader(io.StringIO(clean), delimiter=delimiter, strict=True))
        except csv.Error:
            raise ValueError('CSV引号或换行格式不正确。') from None
        rows, info = storyboard_table(table)
        if details is not None:
            details.update(table=info)
    elif fmt in {'auto', 'text'}:
        if re.search(separator, clean):
            # Explicit boundaries take precedence over blank lines within a shot.
            rows = [part.strip() for part in re.split(separator, clean) if part.strip()]
            if details is not None:
                details['separation'] = 'delimiter'
        else:
            rows = [p.strip() for p in re.split(r'\n\s*\n|(?m:\n(?=\s*(?:镜头|SH|Shot)\s*\d+))', clean) if p.strip()]
        rows = [text_storyboard_row(part) for part in rows]
    else:
        raise ValueError('分镜格式支持auto、json、csv、markdown或text。')
    if not rows:
        raise ValueError('没有解析出分镜。')
    if any(isinstance(row, dict) and not any(str(k).strip().casefold() in {a for aliases in FIELDS.values() for a in aliases} for k in row) for row in rows):
        raise ValueError('分镜记录未包含可识别的画面、台词或镜头字段。')
    if details is not None:
        details['defaultDurationCount'] = sum(not isinstance(row, dict) or not any(str(key).strip().casefold() in FIELDS['duration'] for key in row) for row in rows)
    parsed = [storyboard_shot(row, index) for index, row in enumerate(rows)]
    shots = SB.shots_from(parsed, existing_ids)
    for shot, row in zip(shots, parsed):
        if row.get('prompt','').strip():
            shot.update(prompt=row['prompt'],promptOrigin='imported')
        if row.get('notes'):
            shot['notes'] = row['notes']
    return shots


def prepare_generated_draft(data):
    import jobs
    job = jobs.get_job(data['sourceJobId'])
    if job.get('operation') != 'split' or job.get('assetId') or job.get('canvasNodeId'):
        raise ValueError('此结果不是本集生成的分镜方案。')
    if job['projectId'] != data['projectId'] or job['episodeId'] != data['episodeId']:
        raise ValueError('生成结果不属于当前分集。')
    running = job['status'] in job_status.ACTIVE
    if job.get('applied') or running or not (job['status'] == 'done' or job.get('kind') == 'text' and job.get('partial')):
        raise ValueError('请打开已结束或暂停、已有正文且尚未确认的分镜结果。')
    current = workspace_runtime.store.load_state()
    if data.get('revision') != current['revision']:
        return dict(error='工作区已有新版本，请刷新后重试。'), 409
    project = project_access.find_project(current['state'], job['projectId'])
    episode = workspace_state.owner(project, job['episodeId'])
    drafts = [episode.get('storyboardDraft'), *episode.get('storyboardImportHistory', [])]
    existing = next((d for d in drafts if d and d.get('sourceJobId') == job['id']), None)
    if existing:
        return dict(revision=current['revision'], draftId=existing['id']), 200
    unresolved = {}
    try:
        parts = storyboard_result.generated_parts(job)
    except ValueError as error:
        # Keep an invalid response editable too. Never silently adopt fragments
        # or rewrite the frozen result just to make the review page render.
        parts = []
        text = (job.get('result') or {}).get('text') or job.get('partial') or ''
        unresolved = dict(sourceText=text, originalText=text, parseError=str(error))
    draft = dict(id=uuid4().hex, sourceJobId=job['id'], sourceResultSha256=storyboard_result.result_hash(job),
                 importedAt=utc_timestamp(), parts=parts,
                 originalParts=deepcopy(parts), name='AI 分镜 · ' + job.get('createdAt', '')[:16].replace('T', ' '), **unresolved)
    active = episode.get('storyboardDraft')
    history = episode.setdefault('storyboardImportHistory', [])
    if active and not active.get('confirmedAt'):
        # An arriving result must never replace text the user is already editing.
        history.append(draft)
    else:
        if active: history.append(active)
        episode['storyboardDraft'] = draft
    saved = workspace_runtime.store.save_state(current['revision'], current['state'])
    if saved is None:
        return dict(error='保存期间工作区已变化，请重试。'), 409
    return dict(revision=saved, draftId=draft['id']), 200


def preview(data):
    warnings = []
    if data.get('sourcePlanId'):
        current=workspace_runtime.store.load_state();project=project_access.find_project(current['state'],data['projectId'])
        ep=workspace_state.owner(project,data['episodeId']);draft=ep.get('storyboardDraft',{})
        parts=reviewed_plan_parts(draft,data,warnings)
        return dict(kind='storyboard',shots=[s for part in parts for s in part['shots']],warnings=warnings)
    if data.get('sourceJobId'):
        import jobs
        job = jobs.get_job(data['sourceJobId'])
        if job['projectId'] != data.get('projectId') or job['episodeId'] != data.get('episodeId'):
            raise ValueError('生成结果不属于当前分集。')
        ep = workspace_state.owner(project_access.find_project(workspace_runtime.store.load_state()['state'], job['projectId']), job['episodeId'])
        draft = ep.get('storyboardDraft', {})
        if draft.get('id') != data.get('draftId') or draft.get('sourceJobId') != job['id'] or draft.get('parts') != data.get('parts') or draft.get('sourceText') != data.get('sourceText') or draft.get('reviewText') != data.get('reviewText'):
            raise ValueError('请先保存当前分镜修改。')
        if data.get('allowWarnings') is True:
            parts = storyboard_result.reviewed_parts(draft, job, allow_warnings=True, warnings=warnings)
            result = dict(kind='storyboard', shots=[s for part in parts for s in part['shots']], warnings=warnings)
            # Only fully parsed corrections convert the editor. Warning cases
            # keep their source intact through preview and confirmation.
            if not warnings:
                if 'sourceText' in draft:
                    result['parts'] = parts
                elif re.match(r'^镜头\s*\d+\s*[：:]', draft.get('reviewText', '')):
                    import storyboard_prose as SP
                    result.update(parts=parts, proseText=SP.format_parts(parts))
            return result
        if 'sourceText' in draft:
            if draft.get('sourceResultSha256') != storyboard_result.result_hash(job):
                raise ValueError('生成结果已变化，请重新打开这版分镜。')
            if not isinstance(draft['sourceText'], str) or not draft['sourceText'].strip():
                raise ValueError('请保留需要核对的分镜正文。')
            edited_job = {**job, 'result': {**(job.get('result') or {}), 'text': draft['sourceText']}}
            parts = storyboard_result.generated_parts(edited_job)
            return dict(kind='storyboard', parts=parts, shots=[s for part in parts for s in part['shots']])
        parts=storyboard_result.reviewed_parts(draft, job)
        result=dict(kind='storyboard', shots=[s for part in parts for s in part['shots']])
        # Migrate an old edited field list only after parsing its saved edits.
        if 'reviewText' in draft and re.match(r'^镜头\s*\d+\s*[：:]',draft['reviewText']):
            import storyboard_prose as SP
            result.update(parts=parts,proseText=SP.format_parts(parts))
        return result
    text = data.get('text')
    if not isinstance(text, str) or not text.strip():
        raise ValueError('请提供需要导入的正文。')
    kind = data.get('kind', 'storyboard')
    metadata = PM.detect(text, data.get('filename', ''))
    if kind == 'chapters':
        return dict(kind=kind, episodes=parse_chapters(text), metadata=metadata)
    if kind == 'script':
        p = project_access.find_project(workspace_runtime.store.load_state()['state'], data['projectId']) if data.get('projectId') else {}
        return dict(kind=kind, script=text, metadata=metadata, suggestedMetadata=PM.suggest(text, data.get('filename', ''), metadata), episodeStructure=E.import_preview(data, p, E.occupied_episode_ids(p) if p else ()))
    if kind == 'storyboard':
        existing=[]
        if data.get('projectId'):
            p=project_access.find_project(workspace_runtime.store.load_state()['state'],data['projectId'])
            existing=[s['id'] for s in workspace_state.working_episode(p,data.get('episodeId'))['shots'] if s.get('shotType','main')=='main']
        details = {}
        try:
            shots = parse_storyboard(text, data.get('format', 'auto'), existing, details)
        except ValueError as error:
            if data.get('allowWarnings') is not True:
                raise
            warnings.append(str(error))
            shots = storyboard_result.warning_shots(text, warnings=warnings, existing_ids=existing)
        details['warnings'] = warnings
        return dict(kind=kind, shots=shots, metadata=metadata, suggestedMetadata=PM.suggest(text, data.get('filename', ''), metadata), **details)
    raise ValueError('导入类型支持script、chapters或storyboard。')


def reviewed_plan_parts(draft, data, warnings=None):
    import storyboard_prose as SP
    if not draft or draft.get('id')!=data.get('draftId') or draft.get('sourcePlanId')!=data.get('sourcePlanId'):
        raise ValueError('正在编辑的分镜方案已变化，请重新打开正文。')
    if draft.get('parts')!=data.get('parts') or draft.get('reviewText')!=data.get('reviewText'):
        raise ValueError('请先保存当前分镜正文。')
    bases=[s for part in draft['parts'] for s in part['shots']]
    if data.get('allowWarnings') is True:
        report=SP.review(draft['reviewText'],bases)
        rows=report['shots']
        if warnings is not None:warnings.extend(i['message'] for i in report['issues'])
        for row in rows:
            row['issues']=[issue for issue in row.get('issues',[]) if issue.get('source')!='import_format']
            row['issues'].extend(SB.issue(i['message'],source='import_format') for i in report['issues'])
    else:
        rows=SP.parse(draft['reviewText'],bases)
    # Keep reference/candidate ownership on unchanged shots; old plans remain recoverable.
    shots=[{**SB.new_shot(row),**row} for row in rows]
    originals={s['id']:(i,s) for i,s in enumerate(bases,1)}
    for shot in shots:
        previous=originals.get(shot['id'])
        if previous and SP.format_shot(shot)!=SP.format_shot(previous[1],previous[0]):
            shot.update(stale=True,staleReason='分镜正文已修改，请核对视频提示词和候选。')
            if shot.get('promptOrigin')=='draft':
                shot.pop('prompt',None);shot.pop('promptDoc',None)
    SB.validate_generated_timeline(shots)
    return [{**deepcopy(draft['parts'][0]),'shots':shots}]


def edit_plan(data, confirm=False):
    import storyboard_prose as SP
    current=workspace_runtime.store.load_state()
    if data.get('revision')!=current['revision']:
        return dict(error='工作区已有新版本，请刷新后重试。'),409
    project=project_access.find_project(current['state'],data['projectId']);workspace_state.sync(project)
    ep=workspace_state.owner(project,data['episodeId']);plans=workspace_state.ensure_plans(ep)
    source=next((p for p in plans if p['id']==data.get('sourcePlanId')),None)
    if not source:raise ValueError('原分镜方案不存在。')
    if not confirm:
        parts=[dict(name=source['name'],shots=deepcopy(source['shots']),storyboardContext=deepcopy(source.get('storyboardContext',{})))]
        draft=dict(id=uuid4().hex,sourcePlanId=source['id'],parts=parts,reviewText=SP.format_parts(parts),
                   importedAt=utc_timestamp(),name='正文编辑 · '+source['name'])
        if ep.get('storyboardDraft'):ep.setdefault('storyboardImportHistory',[]).append(ep['storyboardDraft'])
        ep['storyboardDraft']=draft
        result=dict(draftId=draft['id'])
    else:
        draft=ep.get('storyboardDraft',{})
        if draft.get('id')==data.get('draftId') and draft.get('confirmedAt'):
            return dict(revision=current['revision'],shotIds=draft['shotIds'],planId=draft['planId']),200
        parts=reviewed_plan_parts(draft,data)
        plan=dict(id=uuid4().hex,name='正文修订 '+str(len(plans)),createdAt=utc_timestamp(),
                  sourceScript=source.get('sourceScript',ep.get('script','')),sourcePlanId=source['id'],
                  shots=[s for part in parts for s in part['shots']],storyboardContext=deepcopy(source.get('storyboardContext',{})))
        plans.append(plan);ep.update(activePlanId=plan['id'],shots=deepcopy(plan['shots']),storyboardContext=deepcopy(plan['storyboardContext']))
        if ep['id']==project.get('activeEpisodeId'):workspace_state.activate(project,ep['id'])
        result=dict(planId=plan['id'],shotIds=[s['id'] for s in plan['shots']])
        draft.update(confirmedAt=utc_timestamp(),**result)
    revision=workspace_runtime.store.save_state(current['revision'],current['state'])
    if revision is None:return dict(error='保存期间工作区已变化，请重试。'),409
    return dict(revision=revision,kind='storyboard',episodeId=ep['id'],**result),200


def import_content(data):
    stage = data.get('stage') if data.get('kind') == 'storyboard' else None
    if stage=='plan' or stage=='confirm' and data.get('sourcePlanId'):
        return edit_plan(data,confirm=stage=='confirm')
    if stage == 'generated':
        return prepare_generated_draft(data)
    if stage == 'confirm' and data.get('sourceJobId'):
        import jobs
        # Explicit confirmation can restore a previously discarded result, just
        # like the original revalidate action. Opening its draft adopts nothing.
        result = jobs.apply(data['sourceJobId'], revalidate=True, storyboard_review=data)
        adoption = result['job'].get('adoption', {})
        return dict(revision=result['revision'], kind='storyboard', episodeId=adoption.get('episodeId'),
                    shotIds=adoption.get('shotIds', []), planId=adoption.get('planId')), 200
    if stage not in {None, 'draft', 'confirm'}:
        raise ValueError('分镜导入阶段不正确。')
    if stage == 'draft':
        if not isinstance(data.get('text'), str) or not data['text'].strip():
            raise ValueError('请提供需要导入的分镜脚本。')
        content = dict(kind='storyboard')
    else:
        content = preview(data)
    # UI imports always provide all three settings. Legacy API-only callers can
    # still import into a deliberately preconfigured project without changing it.
    settings = PM.validate_settings(data['projectMetadata']) if 'projectMetadata' in data else None
    description = data.get('documentDescription')
    if description is not None and (not isinstance(description, str) or len(description) > 201):
        raise ValueError('文档简介格式不正确，请重新读取文件。')
    current = workspace_runtime.store.load_state()
    if data.get('revision') != current['revision']:
        return dict(error='工作区已有新版本，请刷新后重新导入。'), 409
    state = current['state']
    project = project_access.find_project(state, data['projectId'])
    if settings is not None:
        project.update(settings)
        automatic = project.get('projectMetadataAuto')
        if isinstance(automatic, dict):
            for key in settings:
                if key in data.get('manualMetadata', []):
                    automatic.pop(key, None)
                elif key in automatic:
                    automatic[key] = settings[key]
    kind = content['kind']
    if kind == 'script' and 'episodeMode' in data:
        result = E.import_script(project, data, content['episodeStructure'], E.occupied_episode_ids(project))
        if settings is not None: project.update(settings)
        # Keep document-wide metadata (including other Office sheets) when splitting.
        suggestions = PM.suggest(data['text'], data.get('filename', ''))
        if description and suggestions['description'].get('source') != '剧本简介':
            suggestions['description'] = dict(value=description, status='inferred', source='剧本简介')
        for key, value in (settings or {}).items():
            if suggestions[key]['value'] != value:
                suggestions[key] = dict(value=value, status='detected', source='导入设置')
        PM.apply_automatic(project, suggestions)
        revision = workspace_runtime.store.save_state(current['revision'], state)
        if revision is None: return dict(error='导入期间工作区已变化，请刷新后重试。'), 409
        return dict(revision=revision, kind=kind, projectId=project['id'], **result), 200
    destination = data.get('episodeId') or project['activeEpisodeId']
    if kind == 'storyboard' and stage:
        workspace_state.working_episode(project, destination)  # Validate the destination before saving a draft.
        draft_episode = next(e for e in project['episodes'] if e['id'] == destination)
        draft = draft_episode.get('storyboardDraft')
        if stage == 'draft':
            if draft:
                draft_episode.setdefault('storyboardImportHistory', []).append(deepcopy(draft))
            draft = dict(id=uuid4().hex, text=data['text'], originalText=data['text'],
                         format=data.get('format', 'auto'), filename=str(data.get('filename') or ''),
                         importedAt=utc_timestamp())
            draft_episode['storyboardDraft'] = draft
            saved = workspace_runtime.store.save_state(current['revision'], state)
            if saved is None:
                return dict(error='导入期间工作区已变化，请刷新后重试。'), 409
            return dict(revision=saved, kind=kind, stage=stage, projectId=project['id'],
                        episodeId=destination, draftId=draft['id']), 200
        if not draft or draft.get('id') != data.get('draftId'):
            raise ValueError('本集待确认的分镜已变化，请刷新后核对。')
        if draft.get('confirmedAt'):
            return dict(revision=current['revision'], kind=kind, stage=stage,
                        projectId=project['id'], episodeId=destination, imported=0,
                        shotIds=draft.get('shotIds', [])), 200
        if draft.get('text') != data.get('text') or draft.get('format', 'auto') != data.get('format', 'auto'):
            raise ValueError('分镜脚本尚未保存，请保存后重新确认。')
    if kind == 'chapters':
        was_empty = not project['episodes']
        project['originalText'] = data['text']
        project['originalFile'] = str(data.get('filename', ''))
        for index, part in enumerate(content['episodes']):
            new_id = uuid4().hex
            if index == 0:
                destination = new_id
            project['episodes'].append(dict(id=new_id, name=part['name'], script=part['script'], scriptRevisions=[], shots=[]))
        count = len(content['episodes'])
        if was_empty:
            workspace_state.activate(project, destination)
    elif kind == 'script':
        ep = workspace_state.working_episode(project, data.get('episodeId'))
        ep.setdefault('scriptRevisions', []).insert(0, dict(id=uuid4().hex, text=ep.get('script', ''), label='导入前剧本', createdAt=utc_timestamp()))
        ep['script'] = content['script']
        project['originalText'] = content['script']
        project['originalFile'] = str(data.get('filename', ''))
        count = 1
    else:
        ep = workspace_state.working_episode(project, data.get('episodeId'))
        ep['shots'].extend(deepcopy(content['shots']))
        count = len(content['shots'])
        if stage == 'confirm':
            draft_episode['storyboardDraft'].update(confirmedAt=utc_timestamp(),
                                         shotIds=[shot['id'] for shot in content['shots']])
    revision = workspace_runtime.store.save_state(current['revision'], state)
    if revision is None:
        return dict(error='导入期间工作区已变化，请刷新后重试。'), 409
    return dict(revision=revision, kind=kind, imported=count, projectId=project['id'], episodeId=destination,
                shotIds=[shot['id'] for shot in content.get('shots', [])]), 200
