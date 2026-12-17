"""Character voice samples, including the older separate voice assets."""
import asset_identity
from timestamps import utc_timestamp
from copy import deepcopy
from uuid import uuid4
import voice_identity as VI

VOICE_KEYS = ('audioId', 'voiceMediaId', 'audioMediaId')


def linked_voice(project, asset):
    voices = [a for a in project['assets'] if a.get('kind') == 'voice' and not a.get('legacySpeechMode')]
    if asset.get('voiceAssetId'):
        explicit = next((a for a in voices if a['id'] == asset['voiceAssetId']), None)
        if explicit: return explicit
    matches = [v for v in voices if v.get('voiceOwnerId') == asset['id'] and not v.get('legacySpeechMode')]
    if matches: return next((v for v in matches if v.get('mediaId')), matches[0])
    return asset_identity.resolve_asset(asset['name'], voices)


def media_id(project, asset):
    asset = VI.owner(project, asset)
    if asset.get('kind') == 'voice': return asset.get('mediaId')
    direct = next((asset[k] for k in VOICE_KEYS if asset.get(k)), None)
    return direct or (linked_voice(project, asset) or {}).get('mediaId')


def description(project, asset):
    asset = VI.owner(project, asset)
    voice = linked_voice(project, asset) if asset.get('kind') == 'character' else asset
    explicit = asset.get('voice') or (voice or {}).get('voice') or (voice or {}).get('description')
    if explicit: return explicit
    if asset.get('kind') == 'character' and asset.get('description'):
        return '根据人物设定设计自然中文音色：' + asset.get('name', '')[:32] + '。' + asset['description'][:420]
    return ''


def versions(project, asset):
    asset = VI.owner(project, asset)
    name = asset['name'].strip().casefold()
    records = [a for a in project['assets'] if a.get('kind') == 'voice' and
               (VI.owner(project, a)['id'] == asset['id'] or a['id'] == asset.get('voiceAssetId') or
                name in [a['name'].strip().casefold(), *[x.strip().casefold() for x in a.get('aliases', [])]])]
    found = deepcopy(asset.get('voiceVersions', [])) if asset.get('kind') == 'character' else []
    for record in records:
        values = deepcopy(record.get('versions', []))
        if record.get('mediaId'): values.append(dict(mediaId=record['mediaId'], name='已导入声音'))
        for value in values:
            if record.get('legacySpeechMode'): value.setdefault('legacySpeechMode', record['legacySpeechMode'])
        found.extend(values)
    if asset.get('kind') == 'character':
        found.extend(dict(mediaId=asset[k], name='人物声音样本') for k in VOICE_KEYS if asset.get(k))
    unique = {}
    for v in found:
        if v.get('mediaId'): unique.setdefault(v['mediaId'], v)
    return list(unique.values())


def adopt(project, asset, job, result):
    asset = VI.owner(project, asset)
    current = media_id(project, asset)
    values = versions(project, asset)
    for media in result.get('media', []):
        if not media['mime'].startswith('audio/'): raise ValueError('音色结果不是音频。')
        if any(v['mediaId'] == media['id'] for v in values): continue
        values.append(dict(id=uuid4().hex, mediaId=media['id'], name='生成音色',
                           jobId=job['id'], createdAt=utc_timestamp(), voiceId=result.get('voiceId'),
                           voiceDescription=job['request']['prompt'],
                           providerType=job['request']['provider']['type'], providerId=job['providerId'],
                           targetModel=result.get('targetModel')))
    asset['voiceVersions' if asset.get('kind') == 'character' else 'versions'] = values
    # A new candidate must not replace a sound selected while it was generating.
    if result.get('media') and current == job['snapshot'].get('voiceMediaId'):
        chosen = result['media'][0]['id']
        if asset.get('kind') == 'character':
            asset['audioId'] = chosen
            for key in VOICE_KEYS[1:]: asset.pop(key, None)
        else:
            asset['mediaId'] = chosen
            asset['currentVersionId'] = next(v['id'] for v in values if v['mediaId'] == chosen)
