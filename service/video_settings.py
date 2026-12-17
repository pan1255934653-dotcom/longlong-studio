"""Simple video controls, provider-specific inputs, and standard output dimensions."""
import comfy_graph
import workspace_media
import workspace_runtime
import workflow_templates
from copy import deepcopy
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

QUALITY = ('720P', '1080P')
TYPES = {'runninghub', 'comfyui', 'autodl', 'geeknow', 'minimax', 'compshare-h3', 'openai', 'dreamina-cli'}



def resolutions(w):
    if w.get('adapter') == 'xilin-h3-v1':
        # Saved parameter copies may still contain the plugin's older enum.
        spec = next((s for s in workflow_templates.XILIN_SPECS.values() if s['workflowId'] == w.get('workflowId')), None)
        if spec:
            return spec['resolutions']
    return w.get('contract', {}).get('resolutions', [])


def dimensions(quality, ratio):
    if quality not in QUALITY:
        raise ValueError('分辨率请选择 720P 或 1080P。')
    sizes = {'16:9': (16, 9), '9:16': (9, 16), '1:1': (1, 1), '4:3': (4, 3), '3:4': (3, 4), '21:9': (21, 9)}
    if ratio not in sizes:
        raise ValueError('标准分辨率请选择 16:9、9:16、1:1、4:3、3:4 或 21:9 画幅。')
    a, b = sizes[ratio]; short = int(quality[:-1])
    factor = short / min(a, b)
    return [round(a * factor / 2) * 2, round(b * factor / 2) * 2]


def duration_field(c, w):
    if c['type']=='dreamina-cli':
        return dict(key='duration',label='时长（秒）',type='number',default='',min=1,max=120,step=1,
                    placeholder='留空跟随镜头',hint='以模型支持时长为准。')
    if c['type']=='openai':
        return dict(key='duration',label='时长（秒）',type='number',default='',min=1,max=120,step=1,placeholder='沿用连接默认',hint=f'留空使用连接默认 {c.get("videoSeconds",8)} 秒；需符合所用模型的时长档位。')
    spec = w.get('contract', {}); graph = w.get('prompt', {})
    if spec.get('mode') == 'motion':
        return None
    maximum = spec.get('maxDuration')
    if spec.get('mode') == 'h3' or any(n['class_type'] in comfy_graph.H3_NODES for n in graph.values()):
        maximum = 15
    if c['type'] == 'autodl' and w.get('workflowId') in {'minimax_h3_v1', 'minimax_h3_z0901', 'minimax_h3_z0902', 'minimax_h3_z0903', __import__('reference_providers').H3}:
        maximum = 15
    if c['type'] in {'geeknow', 'minimax'}:
        maximum = 15
    if c['type'] == 'compshare-h3':
        maximum = 30
    if c['type'] in {'comfyui', 'runninghub'} and not any(b['source'] == 'duration' for b in w.get('bindings', [])):
        return None
    minimum = (5 if c.get('videoModel') == 'MiniMax-H3-Max' else 4) if c['type'] == 'minimax' else 1
    integer = c['type'] in {'autodl', 'geeknow', 'minimax', 'compshare-h3'}
    if c['type'] == 'compshare-h3':
        minimum = 4
    return dict(key='duration', label='时长（秒）', type='number', default='', min=minimum,
                step=1 if integer else .1, **({'max': maximum} if maximum else {}),
                placeholder='留空跟随镜头', hint=f'{minimum}–{maximum} 秒；留空跟随镜头' if maximum else '留空跟随镜头')


def detail(c, w=None):
    import builtin_capabilities as B
    w = w or {}
    if c['type'] not in TYPES or w.get('kind', 'video') != 'video':
        raise ValueError('当前路线不支持视频参数设置。')
    if c['type'] in {'runninghub', 'comfyui'} and not w:
        raise ValueError('请先选择视频工作流。')
    if (w and w.get('type') != c['type']) or (w.get('connectionId') and c['type'] in {'runninghub', 'comfyui'} and w['connectionId'] != c['id']):
        raise ValueError('工作流与所选账号不匹配。')
    original = B.workflow_detail(w) if w.get('prompt') or w.get('contract') else dict(workflow=w, fields=[], inputs={})
    fields = [dict(key='videoQuality', label='成片分辨率', type='string', default='', options=['', *QUALITY],
                   optionLabels={'': '工作流默认', '720P': '720P', '1080P': '1080P'})]
    duration = duration_field(c, w)
    if duration:
        fields.append(duration)
    # Workflow canvas dimensions stay in the workflow editor; native API sizes are exposed below.
    advanced = [dict(f, advanced=True) for f in original['fields'] if f['key'] not in {'videoQuality', 'duration', 'resolution', 'width', 'height'}]
    if c['type'] in {'minimax', 'compshare-h3', 'geeknow', 'openai'}:
        advanced.append(dict(key='model', label='模型（留空沿用连接）', type='string', default='', advanced=True))
    model_resolutions = {}
    if c['type']=='dreamina-cli':
        from dreamina_cli import account_info
        account = account_info(c)
        options = account['modelLabels']
        model_resolutions = account.get('modelResolutions', {})
        current = c['videoModel']
        if not options:
            raise ValueError('Dreamina 暂未返回视频模型，请检查账号授权。')
        default = '沿用账号默认 · ' + options[current] if current in options else '请选择模型 · 原默认模型暂不可用'
        fields.insert(0, dict(key='model', label='视频模型', type='string', default='',
                              options=['', *options], optionLabels={'': default, **options}))
        choices = list(dict.fromkeys(['', '480p', '720p', '1080p', '4k',
                                     *(v for values in model_resolutions.values() for v in values)]))
        fields.append(dict(key='resolution', label='原生生成分辨率', type='string', default='',
                           options=choices,
                           optionLabels={'': '自动 · 720P', '480p': '480P', '720p': '720P', '1080p': '1080P', '4k': '4K'}))
    if c['type'] == 'compshare-h3':
        values = ['', '480P', '768P', '1080P', '2K', '4K']
        fields.append(dict(key='resolution', label='原生生成分辨率', type='string', default='', options=values,
                           optionLabels={'': '自动 · '+c.get('resolution', '768P')}))
        advanced.extend([
            dict(key='useContextIr', label='Context-IR（16–30 秒必须开启）', type='boolean', default=c.get('useContextIr', True), advanced=True),
            dict(key='aigcWatermark', label='添加 AIGC 水印', type='boolean', default=c.get('aigcWatermark', False), advanced=True),
        ])
    if c['type']=='openai':
        fields.append(dict(key='size',label='生成尺寸',type='string',default='',placeholder='宽x高，留空沿用连接'))
    if c['type'] in {'dreamina-cli', 'compshare-h3', 'openai'}:
        output = next(f for f in fields if f['key'] == 'videoQuality')
        output.update(label='下载后缩放尺寸', advanced=True,
                      optionLabels={'': '保持生成尺寸', '720P': '缩放至 720P', '1080P': '缩放至 1080P'})
    for f in advanced:
        if f['key'].startswith('node:') and f.get('input') == 'value':
            for n in w.get('prompt', {}).values():
                field = comfy_graph.UPSCALERS.get(n['class_type'])
                if field and n['inputs'].get(field) == [f.get('nodeId'), 0]:
                    f['label'] = '二采倍率（选定分辨率后自动设置）'
    note = '按所选画幅自动处理为标准尺寸；原始视频保留。'
    if c['type'] in {'minimax', 'compshare-h3', 'openai'} or c['type'] == 'geeknow' and c.get('adapter', 'grok-json') != 'grok-json':
        note += ' 原生生成规格沿用接口配置，取回后处理为所选尺寸。'
    elif c['type'] == 'geeknow' and c.get('adapter', 'grok-json') == 'grok-json':
        note += ' 此路线最高生成 720P，选择 1080P 会自动放大。'
    elif resolutions(w) and not any(re.search(r'10[08][08]p', v, re.I) for v in resolutions(w)):
        note += ' 此路线没有原生 1080P 档，选择后自动放大。'
    if c['type'] in {'dreamina-cli', 'compshare-h3', 'openai'}:
        note = '下载后仅缩放和裁切，清晰度仍按原生生成规格；原始视频保留。'
    if not duration:
        note += ' 时长由工作流或参考视频决定。'
    return {**original, 'fields': fields + advanced, 'videoSettings': True, 'providerId': c['id'], 'note': note,
            **({'modelResolutions': model_resolutions} if c['type'] == 'dreamina-cli' else {})}


def native_resolution(choices, quality, ratio):
    a, b = map(int, ratio.split(':'))
    portrait = a < b
    choices = [v for v in choices if ('竖' in v) == portrait]
    target = int(quality[:-1])
    ranked = sorted((int(re.match(r'(\d+)', v)[1]), v) for v in choices if re.match(r'\d+', v))
    if not ranked:
        raise ValueError('此路线没有匹配画幅的分辨率。')
    return next((v for height, v in ranked if height >= target), ranked[-1][1])


def prepare(job):
    if job['kind'] != 'video':
        return
    req = job['request']; c = req['provider']; w = req.get('workflow') or {}
    workflow_adapter = c['type'] in {'comfyui', 'runninghub'} or w.get('adapter') in {'xilin-h3-v1', 'autodl-native-v1'}
    quality = req['parameters'].get('videoQuality', w.get('parameters', {}).get('videoQuality'))
    if quality in (None, ''):
        if 'videoQuality' in req['parameters'] and not workflow_adapter:
            # New simple forms use blank fields to follow the shot. Native APIs
            # do not all normalize blanks as the workflow adapters already do.
            req['parameters'] = {k: v for k, v in req['parameters'].items() if v not in (None, '')}
        return  # Older jobs and defaults keep their original graph and output.
    if c['type'] not in TYPES:
        raise ValueError('此服务尚未适配标准视频分辨率。')
    params = {k: v for k, v in {**w.get('parameters', {}), **req['parameters']}.items() if v not in (None, '')}
    ratio = params.get('ratio') or req['compiled'].get('ratio', '16:9')
    width, height = dimensions(quality, ratio)
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        raise ValueError('标准视频尺寸需要本机 ffmpeg 和 ffprobe，请安装后再生成。')
    field = duration_field(c, w)
    if field:
        duration = params.get('duration', req['compiled'].get('duration', 6))
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration < field['min'] or duration > field.get('max', math.inf) or field['step'] == 1 and duration != int(duration):
            raise ValueError('时长不符合当前工作流范围：' + field['hint'])
    params['ratio'] = ratio
    if w.get('adapter') == 'xilin-h3-v1':
        params['resolution'] = native_resolution(resolutions(w), quality, ratio)
    elif w.get('adapter') == 'autodl-native-v1':
        import cloud_workflows as C
        if w['contract']['mode'] == 'h3':
            params['resolution'] = native_resolution(C.RESOLUTIONS, quality, ratio)
        # Motion routes keep their fixed native canvas and duration.
    elif c['type'] == 'autodl':
        import reference_providers as R
        if w.get('workflowId') == R.H3 or c.get('workflowId') == R.H3:
            params['resolution'] = '768p' + ('竖' if ratio == '9:16' else '横')
    elif c['type'] == 'geeknow' and c.get('adapter', 'grok-json') == 'grok-json':
        params['resolution'] = '720P'
    elif c['type'] == 'compshare-h3':
        params['resolution'] = params.get('resolution') or ('1080P' if quality == '1080P' else '768P')
    # Other native API routes retain their supported provider resolution. Local
    # normalization provides the requested output without inventing API options.
    # Workflow adapters merge saved defaults again. Retain explicit resets until
    # they perform their own merge, otherwise a blank duration revives a default.
    resets = {k: v for k, v in req['parameters'].items() if v in (None, '') and k not in {'videoQuality', 'resolution', 'ratio'}} if workflow_adapter else {}
    req['parameters'] = {**params, **resets}
    req['videoOutput'] = dict(version=1, quality=quality, width=width, height=height, fit='cover')


def normalize_result(job, result, check, update):
    """Resume locally from downloaded originals; never submit a provider task."""
    target = job['request'].get('videoOutput')
    if job['kind'] != 'video' or not target:
        return result
    result = deepcopy(result)
    for i, media in enumerate(result.get('media', [])):
        check()
        if not media.get('mime', '').startswith('video/'):
            continue
        if media.get('standardVideo') == target:
            continue
        source = workspace_media.media_record(media.get('sourceMediaId') or media['id'])
        info = workspace_media.inspect_media(source['id'])
        width, height = target['width'], target['height']
        if not info['width'] or not info['height'] or info['duration'] <= 0:
            raise ValueError('下载结果没有可用的视频画面。')
        if (info['width'], info['height']) == (width, height):
            result['media'][i] = {**media, 'standardVideo': target}
        else:
            with tempfile.TemporaryDirectory(prefix='longlong-video-') as folder:
                output = Path(folder) / 'standard.mp4'
                vf = f'scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2:flags=lanczos,crop={width}:{height},setsar=1'
                cmd = ['ffmpeg', '-y', '-v', 'error', '-i', str(workspace_runtime.store.DATA / 'media' / source['file']), '-map', '0:v:0', '-map', '0:a?', '-vf', vf,
                       '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', str(output)]
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                deadline = time.monotonic() + 900
                try:
                    while True:
                        check()
                        if time.monotonic() > deadline:
                            raise ValueError('视频尺寸处理超时，原视频已保留，可继续取回处理。')
                        try:
                            proc.communicate(timeout=.5)
                            break
                        except subprocess.TimeoutExpired:
                            pass
                    if proc.returncode:
                        raise ValueError('视频尺寸处理失败，原视频已保留，可继续取回处理。')
                finally:
                    if proc.poll() is None:
                        proc.kill(); proc.communicate()
                check()
                if output.stat().st_size > workspace_runtime.store.MAX_MEDIA:
                    raise ValueError('标准尺寸视频超过本机单文件大小限制，原视频已保留。')
                normalized = workspace_media.import_media_file(output, Path(source['name']).stem + '-' + target['quality'] + '.mp4')
                checked = workspace_media.inspect_media(normalized['id'])
                if (checked['width'], checked['height']) != (width, height) or checked['audioTracks'] != info['audioTracks'] or abs(checked['duration'] - info['duration']) > .2:
                    raise ValueError('标准尺寸或音轨时长校验未通过，原视频已保留。')
                result['media'][i] = {**media, **normalized, 'sourceMediaId': source['id'], 'standardVideo': target}
        update(result=deepcopy(result))
    return result
