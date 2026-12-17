"""Child-process bridge for info.json + main.py generation plugins.

This is process isolation, not an OS sandbox. Only install trusted Python code.
Plugin stdout/logs stay out of the JSON protocol and workspace database.
"""
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import json
import os
import re
from pathlib import Path
import sys
import types


def run(payload):
    entry=Path(payload.pop('pluginEntry')); secrets=payload.pop('pluginSecrets',{})
    params=dict(payload['parameters']); phase='load'
    context={**payload, 'plugin_params':params,
        'first_frame_path':payload.get('first_frame'), 'end_frame_path':payload.get('last_frame'),
        'reference_audios':payload.get('reference_audio',[]),
        'reference_videos':payload.get('reference_video',[]),
        'viewer_index':0,'unique_name':payload.get('shot_id') or 'result',
        'generation_round':0,'output_position':[0],
        'project_path':payload['output_dir'],'progress_callback':lambda *args,**kwargs:None}
    images=[r for r in payload.get('reference_image_manifest',[]) if r.get('role') not in {'first_frame','last_frame'}]
    context['reference_images']={i:r['path'] for i,r in enumerate(images)}
    context['reference_image_labels']={i:r.get('name','') for i,r in enumerate(images)}
    # A few legacy packages use this helper during module initialization.
    shim=types.ModuleType('plugin_utils')
    shim.load_plugin_config=lambda *args,**kwargs:dict(params,**secrets)
    sys.modules['plugin_utils']=shim
    sys.path.insert(0,str(entry.parent))
    try:
        # Discard unbounded/secret-bearing third-party logs, including import-time output.
        with open(os.devnull,'w') as discarded, redirect_stdout(discarded), redirect_stderr(discarded):
            spec=importlib.util.spec_from_file_location('longlong_imported_plugin',entry)
            module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
            if callable(getattr(module,'load_params',None)):module.load_params(dict(params,**secrets))
            else:context['plugin_params']=dict(params,**secrets)
            phase='generate'
            result=module.generate(context)
        if isinstance(result,str):result={'files':[result]}
        if isinstance(result,list):result={'files':result}
        if not isinstance(result,dict):raise ValueError('generate需要返回文件列表或结果对象。')
        # Return only the host protocol fields, not a plugin's debug context.
        return {k:result[k] for k in ('files','paths','text','usage') if k in result}
    except Exception as exc:
        message=str(exc).replace('PLUGIN_ERROR:::','')
        for secret in secrets.values():
            for value in [secret,*secret.splitlines()]:
                if value:message=message.replace(value,'[密钥已隐藏]')
        if '已转入后台低频追踪' in message:
            match=re.search(r'任务ID:\s*([\w-]+)',message)
            message='插件前台等待超时；独立进程结束后无法继续其内部后台线程。请在供应商平台查询'+('任务 '+match[1] if match else '该任务')
        return {'bridgeError':(message or type(exc).__name__)[:1200],'phase':phase}


if __name__=='__main__':
    payload=json.load(sys.stdin)
    print(json.dumps(run(payload),ensure_ascii=False))
