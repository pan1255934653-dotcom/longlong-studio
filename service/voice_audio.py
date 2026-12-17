"""Resolve TTS delivery before submission and apply frozen effects locally."""
import workspace_media
import workspace_runtime
from copy import deepcopy
from pathlib import Path
import shutil
import subprocess
import tempfile

import voice_identity as VI
import asset_voices as AV


def prepare(project, shot, parameters, manual=''):
    overrides = (shot or {}).get('assetOverrides')
    rows = VI.turns(project, (shot or {}).get('dialogue', ''), overrides)
    selected = parameters.get('ttsSpeaker', '')
    selected_asset = None
    mode = parameters.get('ttsSpeechMode', '') or ('dialogue' if manual.strip() else '')
    if mode and mode not in VI.MODES: raise ValueError('请选择有效的发声方式。')
    if selected:
        matched = [r for r in rows if VI.key(r['label']) == VI.key(selected) or VI.key(r['speaker']) == VI.key(selected)]
        identities = {r['speakerId'] for r in matched if r['speakerId']}
        if len(identities) > 1: raise ValueError('所选角色名对应多个声音身份，请核对镜头名称映射。')
        if identities:
            selected_asset = next((a for a in project.get('assets', []) if a['id'] in identities), None)
        else: selected_asset, _ = VI.resolve(project, selected, overrides)
        rows = [r for r in rows if r['speakerId'] == selected_asset['id']] if selected_asset else matched
    identities = {r['speakerId'] or r['speaker'] for r in rows}
    single_asset = next((a for a in project.get('assets', []) if len(identities) == 1 and a['id'] in {r['speakerId'] for r in rows}), None)
    if len(identities) > 1:
        if not manual: raise ValueError('此镜有多个角色，请选择本次配音角色。')
        rows = []
    if mode: rows = [r for r in rows if r['speechMode'] == mode]
    modes = {r['speechMode'] for r in rows}
    if not mode and 'inner' in modes and len(modes) > 1:
        raise ValueError('此角色同时有对白和内心声，请选择本次发声方式，分别生成。')
    mode = mode or (next(iter(modes)) if len(modes) == 1 else 'dialogue')
    if not rows and not manual: raise ValueError('所选角色或发声方式没有台词，请核对选择。')
    asset = next((a for a in project.get('assets', []) if rows and a['id'] == rows[0]['speakerId']), None)
    if asset is None: asset = selected_asset or (single_asset if manual.strip() else None)
    text = manual.strip() or '\n'.join(r['text'].strip('“”「」『』"') for r in rows)
    selection = dict(speakerId=asset['id'] if asset else None, speechMode=mode,
                     voiceMediaId=AV.media_id(project, asset) if asset else None,
                     effect=VI.effect(project) if mode == 'inner' else None)
    if selection['effect'] and not shutil.which('ffmpeg'):
        raise ValueError('内心声效果需要本机 ffmpeg，当前未找到；请安装后再生成。')
    return text, rows, selection


def finish(job, result, check):
    selection = job['request'].get('voiceSelection') or {}
    effect = selection.get('effect')
    if job['kind'] != 'audio' or job.get('assetId') or not effect: return result
    if result.get('voiceEffectApplied') == effect: return result
    result = deepcopy(result)
    originals = deepcopy(result.get('dryVoiceMedia') or result.get('media', []))
    result['dryVoiceMedia'] = originals
    rendered = []
    for media in originals:
        check()
        source = workspace_media.media_record(media['id'])
        if not source['mime'].startswith('audio/'): raise ValueError('内心声效果需要音频文件。')
        with tempfile.TemporaryDirectory(prefix='longlong-inner-voice-') as temp:
            output = Path(temp)/'inner.wav'
            subprocess.run([shutil.which('ffmpeg') or 'ffmpeg', '-v', 'error', '-y', '-i', str(workspace_runtime.store.DATA/'media'/source['file']),
                            '-vn', '-af', f'aecho=1:0.86:{effect["delayMs"]}:{effect["decay"]}', '-c:a', 'pcm_s16le', str(output)],
                           check=True, capture_output=True, timeout=120)
            check()
            converted = workspace_media.import_media_file(output, job['id']+'_inner.wav')
        rendered.append({**media, **converted})
    result.update(media=rendered, voiceEffectApplied=deepcopy(effect))
    return result
