"""Export selected shots using their real media, ranges, audio and editable drafts."""
import workspace_media
import workspace_runtime
import project_access
import workspace_state
from datetime import datetime
import hashlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import stat
import subprocess
import re
import sys
import tempfile
from threading import Lock
from uuid import uuid4
import zipfile
import zlib

import backup_media
import draft_images
from export_staging import draft_stage
import portable_draft
import review_handoff
from timeline_composition import audio_offset, dimensions, original_muted
from preview_cache import PreviewCache


MP4_CACHE = PreviewCache()
# pyJianYingDraft sets process-wide libmediainfo options while probing materials.
DRAFT_MEDIA_PROBE_LOCK = Lock()


def selected_shot(s, order):
    candidate=next((c for c in s['candidates'] if c['id']==s.get('selectedId')),None)
    if not candidate:raise ValueError(f'镜头{order}的选用候选缺失，请重新选用。')
    try:media=workspace_media.media_record(candidate['mediaId'])
    except ValueError:raise ValueError(f'镜头{order}素材缺失，请重新导入。') from None
    try:
        meta=workspace_media.inspect_media(media['id'], record=media)
        audio_file=audio_meta=None
        if s.get('audioMediaId'):
            try:audio=workspace_media.media_record(s['audioMediaId'])
            except ValueError:raise ValueError('独立音轨的文件不在了。展开「裁切与声音」重新导入，或改回视频原声。') from None
            if not audio['mime'].startswith('audio/'):raise ValueError('独立音轨需要音频文件。')
            audio_meta=workspace_media.inspect_media(audio['id'], record=audio)
            audio_file=audio['file']
        elif s.get('edit',{}).get('audioSource')=='independent':raise ValueError('独立音轨尚未绑定。')
    except ValueError as error:raise ValueError(f'镜头{order}：{error}') from None
    if not media['mime'].startswith(('image/','video/')):raise ValueError(f'镜头{order}需要图片或视频候选。')
    start=float(s.get('trimIn',0) or 0)
    end=float(s.get('trimOut',0) or 0)
    if not math.isfinite(start) or not math.isfinite(end) or min(start,end)<0:raise ValueError('入出点需要有限非负秒数。')
    if media['mime'].startswith('image/'):
        duration=float(s['duration'])
        start=0
    else:
        if (s.get('generationDuration') or s['duration'])!=s['duration'] and end<=0:
            raise ValueError(f'镜头{order}：生成的视频和计划时长不同。展开「裁切与声音」设好出点再导出。')
        duration=(end if end>0 else meta['duration'])-start
        if start<0 or duration<=0 or (end>0 and end>meta['duration']+.05):
            raise ValueError(f'镜头{order}的入出点超出实际媒体。')
    return dict(order=order,shot=s,candidate=candidate,media=media,metadata=meta,audioFile=audio_file,audioMetadata=audio_meta,start=start,duration=duration)


def selected_shots(ep):
    items = [selected_shot(s, order) for order,s in enumerate(ep['shots'],1) if s.get('selectedId')]
    if not items:raise ValueError('请先选用至少一个真实候选。')
    return items



def inspect_export(ep,project=None):
    """Report each inclusion/omission and the same validation used by every export."""
    rows=[];items=[]
    for index,shot in enumerate(ep['shots']):
        row=dict(shotId=shot['id'],order=index+1,title=shot['title'],plannedDuration=shot['duration'],selected=bool(shot.get('selectedId')))
        if not row['selected']:row['notice']='未选用，不包含在本次导出'
        else:
            try:
                item=selected_shot(shot,index+1)
                items.append(item)
                row.update(mediaDuration=item['metadata']['duration'] if item['media']['mime'].startswith('video/') else None,
                           isImage=item['media']['mime'].startswith('image/'),duration=item['duration'])
            except ValueError as error:row['error']=str(error)
        rows.append(row)
    errors=[r['error'] for r in rows if r.get('error')];duration=None
    timeline_error=None;total=None
    if not errors:
        try:items,total=layout_timeline(items)
        except ValueError as error:timeline_error=str(error)
        try:
            if project is not None:dimensions(project)
            if timeline_error:raise ValueError(timeline_error)
            duration=total
        except ValueError as error:errors.append(str(error))
    result=dict(scope='selected_shots',totalShots=len(rows),includedShots=sum(r['selected'] for r in rows),rows=rows,errors=errors,duration=duration)
    result['checklist']=consistency_checklist(ep,project,result,items if total is not None else [],total)
    return result


def consistency_checklist(ep,project,inspection,items,total):
    """Check authored coverage/version evidence, never claim observed speech QA."""
    import generation_contracts as GC
    import segments
    warnings=[];order=[];dialogue=[];versions=[];unselected=[]
    uncovered=set()
    by_id={i['shot']['id']:i for i in items}
    if len({s['id'] for s in ep['shots']})!=len(ep['shots']):warnings.append('镜头编号重复，请核对顺序。')
    for index,shot in enumerate(ep['shots'],1):
        item=by_id.get(shot['id']);candidate=next((c for c in shot['candidates'] if c['id']==shot.get('selectedId')),None)
        order.append(dict(order=index,shotId=shot['id'],title=shot['title'],selected=bool(candidate),
                          targetStart=item['targetStart'] if item else None,track=item['track'] if item else None))
        unused=[c['id'] for c in shot['candidates'] if c['id']!=shot.get('selectedId')]
        if unused or not candidate:unselected.append(dict(shotId=shot['id'],candidateIds=unused,missingSelection=not bool(candidate)))
        planned=[r for r in segments.timeline(shot) if r.get('dialogue','').strip()]
        if not shot.get('internalShots') and shot.get('dialogue','').strip():
            planned=[dict(start=0,end=float(shot['duration']),dialogue=shot['dialogue'])]
        for row in planned:
            coverage='omitted' if not item else 'covered'
            if item and shot.get('internalShots') and (item['start']>row['start'] or item['start']+item['duration']<row['end']):coverage='trimmed'
            dialogue.append(dict(shotId=shot['id'],text=row['dialogue'],coverage=coverage))
            if coverage!='covered':uncovered.add(shot['id'])
        if shot['id'] in uncovered:warnings.append(f'镜头{index}的计划台词未全部包含在导出范围。')
        if candidate:
            snapshot=candidate.get('inputSnapshot') or {};request=candidate.get('requestSnapshot') or {}
            changes=GC.changed_references(dict(snapshot=snapshot,request=request),project,shot) if project and 'references' in snapshot else None
            versions.append(dict(shotId=shot['id'],candidateId=candidate['id'],mediaId=candidate.get('mediaId'),
                                 status='changed' if changes else 'matched' if changes is not None else 'unknown',changedReferences=changes or [],
                                 sha256=item['media']['sha256'] if item else None))
            if changes:warnings.append(f'镜头{index}的选用素材引用已换版，请复核。')
        if not candidate:warnings.append(f'镜头{index}未选用候选。')
    planned_total=round(sum(float(s['duration']) for s in ep['shots'] if s.get('shotType','main')!='insert'),6)
    if total is not None and abs(total-planned_total)>.05:warnings.append('导出时长合计与全集计划不同，请核对缺镜及裁切。')
    notes=review_handoff.review_rows(ep,items)
    pending=sum(r['included'] and r['candidateScope'] in ('selected','unspecified') and
                r['issue'].get('source')!='prompt' and not r['issue'].get('resolved') for r in notes)
    if pending:warnings.append(f'本次导出的镜头有 {pending} 条未处理审片意见，详见交接说明。')
    return dict(status='blocked' if inspection['errors'] else 'review' if warnings else 'checked',
                order=order,duration=dict(planned=planned_total,exported=total),dialogue=dict(basis='planned-not-observed',rows=dialogue),
                mediaVersions=versions,unselectedCandidates=unselected,pendingReviewNotes=pending,warnings=warnings,errors=inspection['errors'])


def timeline(ep):
    """Main shots advance the clock; inserts cover a range of their main shot."""
    return layout_timeline(selected_shots(ep))


def layout_timeline(items):
    if not items:raise ValueError('请先选用至少一个真实候选。')
    cursor=0;main={};inserts=[]
    for item in items:
        s=item['shot']
        if s.get('shotType','main')=='insert':inserts.append(item);continue
        item.update(targetStart=cursor,track=0)
        main[s['id']]=item;cursor=round(cursor+item['duration'],6)
    for item in inserts:
        s=item['shot'];parent=main.get(s.get('insertFor'))
        if not parent:raise ValueError(f'插入镜头{item["order"]}需要关联本集已选用的主镜。')
        offset=s.get('insertAt',0)
        if isinstance(offset,bool) or not isinstance(offset,(int,float)) or not math.isfinite(offset) or offset<0:raise ValueError('insertAt需要有限非负秒数。')
        if offset+item['duration']>parent['duration']+.000001:raise ValueError(f'插入镜头{item["order"]}超出主镜范围，请调整插入时间或入出点。')
        item.update(targetStart=round(parent['targetStart']+offset,6),track=1)
    ordered=sorted(inserts,key=lambda x:x['targetStart'])
    for first,second in zip(ordered,ordered[1:]):
        if first['targetStart']+first['duration']>second['targetStart']+.000001:raise ValueError('第二视频轨的插入片段重叠，请调整insertAt或入出点。')
    return items,cursor


def subtitle_cues(item):
    """Draft dialogue timings, clipped to the actual selected source range.

    Internal offsets remain authored plans, not observed speech/camera cuts.
    Legacy single-view subtitles continue spanning their selected clip.
    """
    s=item['shot']
    if not s.get('internalShots'):
        return [(item['targetStart'],item['duration'],s['dialogue'])] if s.get('dialogue','').strip() else []
    import segments
    cues=[];source_start=item['start'];source_end=source_start+item['duration']
    for row in segments.timeline(s):
        start=max(source_start,row['start']);end=min(source_end,row['end'])
        if end>start and row.get('dialogue','').strip():
            cues.append((round(item['targetStart']+start-source_start,6),round(end-start,6),row['dialogue']))
    return cues


def episode_name(p,ep):
    return p.get('episode','') if ep is p else ep.get('name','')


def draft_materials(content,now):
    """Register the bundled media in the client's editable media bin."""
    records=[];seen=set()
    for kind in ('videos','audios'):
        for m in content['materials'].get(kind,[]):
            path=m['path']
            if path in seen:continue
            seen.add(path)
            records.append(dict(id=uuid4().hex,file_Path=path,type=0,
                metetype='music' if kind=='audios' else m['type'],
                extra_info=m.get('material_name') or m.get('name') or Path(path).name,
                duration=m['duration'],width=m.get('width',0),height=m.get('height',0),
                create_time=now//1000000,import_time=now//1000000,import_time_ms=now,
                item_source=1,md5='',roughcut_time_range=dict(start=-1,duration=-1),
                sub_time_range=dict(start=-1,duration=-1)))
    return records


def copy_draft_media(record, folder, copied):
    """Pin each copied source to the workspace record used to plan this export."""
    name, expected = record['file'], record['sha256']
    target = folder/name
    if name not in copied:
        source = workspace_runtime.store.DATA/'media'/name
        copied[name] = portable_draft.copy_draft_file(source, target)
    if copied[name] != expected:
        raise ValueError('导出期间源素材发生变化，请重新核对选用的素材。')
    return target


def make_draft(p,ep,parent):
    try:
        import pyJianYingDraft as draft
    except ImportError:
        raise ValueError('剪映导出依赖未安装。请按README安装requirements并用项目.venv运行服务。') from None
    inspection=inspect_export(ep,p)
    if inspection['errors']:raise ValueError('；'.join(inspection['errors']))
    items,total=timeline(ep)
    name='龙龙AI_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid4().hex[:12]
    folder=Path(parent).expanduser().resolve();folder.mkdir(parents=True,exist_ok=True)
    width,height=dimensions(p)
    script=draft.DraftFolder(str(folder)).create_draft(name,width,height,30)
    path=folder/name
    # Jianying 6+ opens draft_info.json; the library's legacy filename fails
    # in the real macOS client before media parsing begins.
    script.save_path=str(path/'draft_info.json')
    display_name=' · '.join(x for x in (p['name'],episode_name(p,ep)) if x)
    script.content.update(id=str(uuid4()).upper(),name=display_name)
    (path/'media').mkdir()
    video_track=script.append_track(draft.TrackSpec(draft.TrackType.video,'龙龙AI分镜'))
    insert_track=script.append_track(draft.TrackSpec(draft.TrackType.video,'插入特写')) if any(i['track']==1 for i in items) else None
    audio_tracks={}
    subtitle_track=script.append_track(draft.TrackSpec(draft.TrackType.text,'对白草稿'))
    insert_subtitles=None;manifest=[];copied={}
    for item in items:
        cursor=round(item['targetStart']*1000000)
        s=item['shot'];m=item['media'];duration=round(item['duration']*1000000);start=round(item['start']*1000000)
        file=copy_draft_media(m,path/'media',copied)
        playback = file
        if m['mime'] == 'image/gif':
            playback = draft_images.gif_for_draft(file, item['duration'])
        elif m['mime'] == 'image/webp':
            playback = draft_images.webp_playback(file, item['duration'], file.parent)
        with DRAFT_MEDIA_PROBE_LOCK:
            video_material = draft.VideoMaterial(str(playback))
        if m['mime'].startswith('video/') and 0 < start + duration - video_material.duration < 1000:
            # MediaInfo rounds to milliseconds. Extend the material only if the
            # video stream itself covers the requested cut, keeping the edit at 1x.
            probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                                    'stream=duration', '-of', 'csv=p=0', str(playback)],
                                   capture_output=True, text=True, timeout=30)
            precise = probe.stdout.strip()
            if probe.returncode == 0 and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', precise):
                stream_us = round(float(precise) * 1_000_000)
                if start + duration <= stream_us:
                    video_material.duration = stream_us
        segment=draft.VideoSegment(video_material,draft.Timerange(cursor,duration),source_timerange=None if m['mime'].startswith('image/') else draft.Timerange(start,duration),volume=0 if original_muted(item) else 1)
        script.add_segment(segment,insert_track if item['track'] else video_track)
        if s.get('audioMediaId'):
            if item['track'] not in audio_tracks:audio_tracks[item['track']]=script.append_track(draft.TrackSpec(draft.TrackType.audio,'特写声音' if item['track'] else '独立声音'))
            a=workspace_media.media_record(s['audioMediaId']);ameta=workspace_media.inspect_media(a['id']);afile=copy_draft_media(a,path/'media',copied)
            offset=audio_offset(s)
            source_offset=max(0,-round(offset*1000000));target_offset=max(0,round(offset*1000000))
            aduration=min(duration-target_offset,round(ameta['duration']*1000000)-source_offset)
            if aduration>0:
                with DRAFT_MEDIA_PROBE_LOCK:
                    audio_material = draft.AudioMaterial(str(afile))
                aduration = min(aduration, audio_material.duration - source_offset)
                if aduration > 0:
                    target_range = draft.Timerange(cursor + target_offset, aduration)
                    source_range = draft.Timerange(source_offset, aduration)
                    script.add_segment(draft.AudioSegment(audio_material, target_range, source_timerange=source_range),
                                       audio_tracks[item['track']])
        for cue_start,cue_duration,dialogue in subtitle_cues(item):
            if item['track'] and insert_subtitles is None:insert_subtitles=script.append_track(draft.TrackSpec(draft.TrackType.text,'特写对白草稿'))
            text=draft.TextSegment(dialogue,draft.Timerange(round(cue_start*1000000),round(cue_duration*1000000)),style=draft.TextStyle(size=5,color=(1,1,1),align=1,auto_wrapping=True),clip_settings=draft.ClipSettings(transform_y=-.8))
            script.add_segment(text,insert_subtitles if item['track'] else subtitle_track)
        import segments
        manifest.append(dict(internalPlanning=dict(basis='planned-not-observed',shots=segments.timeline(s)),shotId=s['id'],
                             order=item['order'],title=s['title'],issues=s.get('issues',[]),candidateId=item['candidate']['id'],
                             sourceIn=item['start'],duration=item['duration'],targetStart=item['targetStart'],track=item['track'],
                             insertFor=s.get('insertFor'),file='media/'+m['file'],sha256=m['sha256']))
        if playback != file:
            manifest[-1]['playbackFile'] = playback.relative_to(path).as_posix()
    script.save()
    content=json.loads((path/'draft_info.json').read_text())
    now=int(datetime.now().timestamp()*1000000)
    records=draft_materials(content,now)
    size=sum(Path(r['file_Path']).stat().st_size for r in records)
    meta_path=path/'draft_meta_info.json';meta=json.loads(meta_path.read_text())
    meta.update(draft_name=display_name,draft_fold_path=str(path),draft_root_path=str(folder),draft_json_file=str(path/'draft_info.json'),draft_id=uuid4().hex,draft_timeline_materials_size=size,draft_timeline_materials_size_=size,tm_draft_create=now,tm_draft_modified=now,tm_duration=round(total*1000000))
    for group in meta['draft_materials']:
        if group['type']==0:group['value']=records
    meta_path.write_text(json.dumps(meta,ensure_ascii=False))
    notes=review_handoff.review_rows(ep,items)
    repairs=review_handoff.repair_rows(ep,items,p)
    (path/'龙龙AI_交接清单.json').write_text(json.dumps(dict(project=p['name'],episode=episode_name(p,ep),totalShots=len(ep['shots']),includedShots=len(items),duration=total,shots=manifest,reviewNotes=notes,reviewRepairs=repairs),ensure_ascii=False,indent=2))
    (path/'龙龙AI_一致性检查.json').write_text(json.dumps(inspection['checklist'],ensure_ascii=False,indent=2),encoding='utf-8')
    (path/'交接说明.txt').write_text('本草稿由公开的pyJianYingDraft生成，包含实际素材、顺序、入出点、独立声音和字幕草稿。\n段内字幕按规划时点与实际入出点裁切，不代表已对齐真实发声。\n在剪映打开后核对实际声音、字幕时点与构图。\n'+review_handoff.review_text(notes,repairs),encoding='utf-8')
    return path


def draft_roots():
    return [str(path) for path in portable_draft.default_roots()]


def install(data):
    p = project_access.find_project(workspace_runtime.store.load_state()['state'], data['projectId'])
    ep = workspace_state.working_episode(p, data.get('episodeId'))
    chosen = data.get('draftRoot')
    if not chosen:
        roots = draft_roots()
        if len(roots) != 1:
            raise ValueError('请选择运行龙龙AI主机上的剪映草稿目录；在其他电脑剪辑请下载剪映草稿 ZIP。')
        chosen = roots[0]
    root = Path(chosen).expanduser().resolve()
    portable_draft.library_index(root)
    with draft_stage(root) as temporary:
        stage = make_draft(p, ep, temporary)
        destination = root / stage.name
        paths = {str(file).replace('\\', '/'):str(destination/'media'/file.name)
                 for file in (stage/'media').iterdir()}
        result = portable_draft.register_draft(
            stage, destination, portable_draft.read_json(stage/'draft_info.json'),
            portable_draft.read_json(stage/'draft_meta_info.json'), paths)
    opened = False
    if data.get('open') and sys.platform == 'darwin':
        try:
            opened = subprocess.run(['/usr/bin/open', '-b', 'com.lemon.lvpro'], capture_output=True).returncode == 0
        except OSError:
            pass  # The registered draft is still available from the editor's library.
    return dict(result, opened=opened)


def preview_signature(project, plan):
    def source(meta):
        return meta['mediaId'], meta['sha256'], tuple(meta['fileFingerprint'])

    items, total = plan
    clips = []
    for item in items:
        meta = item['metadata']
        audio = item['audioMetadata']
        clips.append((item['track'], item['targetStart'], item['start'], item['duration'],
                      item['media']['file'], item['media']['mime'], source(meta), bool(meta['audioTracks']),
                      original_muted(item), (item['audioFile'], source(audio), audio_offset(item['shot'])) if audio else None))
    return dimensions(project), total, tuple(clips)


def cached_mp4(p, ep, workspace_instance):
    # Validate actual inputs even on a hit. Unrelated workspace saves leave the
    # rendered timeline intact, while a different workspace instance stays isolated.
    plan = timeline(ep)
    signature = preview_signature(p, plan)
    episode_id = p.get('activeEpisodeId') if ep is p else ep['id']
    key = (str(workspace_runtime.store.DATA), workspace_instance, p['id'], episode_id, signature)
    def render(output):
        render_mp4(p, ep, output, plan=plan)
        if preview_signature(p, timeline(ep)) != signature:
            raise ValueError('素材在导出期间发生变化，请重新预览。')
    return MP4_CACHE.open(key, render)


def timeline_units(item, rate):
    """Round absolute boundaries so fractional cuts cannot accumulate rounding error."""
    start_us = round(item['targetStart'] * 1_000_000)
    end_us = round(round(item['targetStart'] + item['duration'], 6) * 1_000_000)
    return ((end_us * rate + 500_000) // 1_000_000
            - (start_us * rate + 500_000) // 1_000_000)


def preview_video_start(source):
    probe = subprocess.run(['ffprobe','-v','error','-select_streams','v:0','-show_entries',
                            'stream=start_time:format=start_time','-of','json',str(source)],
                           capture_output=True,timeout=30)
    if probe.returncode:
        raise ValueError('无法读取所选视频的起始时间。')
    result = json.loads(probe.stdout)
    if not result.get('streams'):
        raise ValueError('所选素材没有可导出的画面。')
    def start(section):
        value = section.get('start_time')
        return 0 if value in (None, 'N/A') else float(value)
    return max(0, start(result['streams'][0]) - start(result.get('format', {})))


def render_mp4(p,ep,output=None,*,plan=None):
    if not shutil.which('ffmpeg'):raise ValueError('请安装ffmpeg后再导出顺序预览片。')
    items,total=plan if plan is not None else timeline(ep);width,height=dimensions(p)
    with tempfile.TemporaryDirectory(prefix='longlong-export-') as temp:
        temp=Path(temp);clips=[];inserts=[];video_starts={}
        # Preserve sub-frame selections at their authored timestamps when adjacent cuts
        # map to the same output frame. The ordinary timeline stays on the 30 fps grid.
        has_subframe_shot = any(timeline_units(item,30)==0 for item in items if not item['track'])
        for i,item in enumerate(items):
            # AAC priming packets shift the concat timeline and overlap at cuts.
            # Keep temporary audio as PCM; encode AAC only in the final MP4.
            s=item['shot'];m=item['media'];source=workspace_runtime.store.DATA/'media'/m['file'];out=temp/f'{i:05d}.mov'
            cmd=['ffmpeg','-y','-v','error','-abort_on','empty_output_stream']
            video_lead = 0
            if m['mime'].startswith('video/'):
                if source not in video_starts:
                    video_starts[source] = preview_video_start(source)
                video_lead = max(0, video_starts[source] - item['start'])
            has_alpha = m['mime'] in ('image/gif','image/webp')
            if item['track'] and not has_alpha:
                has_alpha, decoder = draft_images.preview_alpha(source, item['metadata'].get('videoCodec'))
                cmd+=decoder
            if m['mime']=='image/gif':cmd+=[*draft_images.GIF_INPUT,'-i',str(source)]
            elif m['mime']=='image/webp':
                playback=draft_images.webp_playback(source,item['duration'],temp)
                if playback.suffix=='.png':cmd+=['-loop','1']
                cmd+=['-i',str(playback)]
            elif m['mime'].startswith('image/'):cmd+=['-loop','1','-i',str(source)]
            else:
                # Keep the frame already on screen when a trim starts between source frames.
                cmd+=['-ss',str(item['start'])]
                if item['start']>0: cmd+=['-noaccurate_seek']
                cmd+=['-i',str(source)]
            audio_file=item['audioFile']
            if audio_file:
                cmd+=['-i',str(workspace_runtime.store.DATA/'media'/audio_file)];audio='1:a:0'
            elif original_muted(item) or not item['metadata']['audioTracks']:
                cmd+=['-f','lavfi','-i','anullsrc=r=48000:cl=stereo'];audio='1:a:0'
            else:audio='0:a:0'
            # Each segment owns its entire slot, even when its source audio ends early.
            audio_filters=[]
            if audio_file:
                offset=audio_offset(s)
                if offset>=0:audio_filters.append(f'adelay={round(offset*1000)}:all=1')
                else:audio_filters.extend([f'atrim=start={-offset}','asetpts=PTS-STARTPTS'])
            samples=timeline_units(item,48000)
            audio_filters.extend(['aresample=48000:first_pts=0','apad',f'atrim=end_sample={samples}','asetpts=N/SR/TB'])
            cmd+=['-af',','.join(audio_filters)]
            fit=f'scale={width}:{height}:force_original_aspect_ratio=decrease'
            pad=f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2'
            filters=f'{fit},{pad},setsar=1'
            video_codec=['-c:v','libx264','-preset','veryfast','-pix_fmt','yuv420p']
            if has_alpha:
                filters=f'format=rgba,{fit},{pad}:color=black@0,setsar=1'
                if item['track']:
                    video_codec=['-c:v','qtrle','-pix_fmt','argb']
                else:
                    filters+=f'[fg];color=c=black:s={width}x{height}:r=30[bg];[bg][fg]overlay=shortest=1'
            if m['mime']=='image/gif':filters='fps=30,'+filters
            frames=max(1,timeline_units(item,30))
            if item['start']>0 or video_lead>0:
                filters+=f",trim=end={item['duration']},fps=30:start_time=0:round=up,tpad=stop_mode=clone:stop=-1"
            else:
                filters+=f",trim=duration={item['duration']},tpad=stop_mode=clone:stop=-1,fps=30"
            filters+=f",trim=end_frame={frames},setpts=N/(30*TB)"
            if video_lead and not item['track']:
                filters+=f",drawbox=c=black:t=fill:enable='lt(t,{video_lead})'"
            cmd+=['-map','0:v:0','-map',audio,'-vf',filters,'-r','30',
                  *video_codec,'-c:a','pcm_s16le','-ar','48000','-ac','2',str(out)]
            result=subprocess.run(cmd,capture_output=True,timeout=900)
            if result.returncode:raise ValueError(f'镜头{item["order"]}无法导出，请检查素材、声音和选区入出点。')
            if item['track']:inserts.append((item,out,video_lead))
            else:clips.append((out,item['duration'] if has_subframe_shot else frames/30))
        listfile=temp/'list.txt'
        listfile.write_text('\n'.join(f"file '{clip.name}'\nduration {duration:.6f}" for clip,duration in clips))
        out=temp/('preview.mov' if inserts else 'preview.mp4')
        result=subprocess.run(['ffmpeg','-y','-v','error','-f','concat','-safe','0','-i',str(listfile),'-c:v','copy','-af','asetpts=N/SR/TB','-c:a','pcm_s16le' if inserts else 'aac','-movflags','+faststart',str(out)],capture_output=True,timeout=900)
        if result.returncode:raise ValueError('预览片拼接失败，已选源素材保持不变。')
        if inserts:
            cmd=['ffmpeg','-y','-v','error','-i',str(out)]
            base_filter='settb=AVTB' if has_subframe_shot else 'fps=30:round=near'
            filters=[f'[0:v]{base_filter}[base]'];video='base';audios=['0:a']
            for index,(item,clip,video_lead) in enumerate(inserts,1):
                cmd+=['-i',str(clip)];start=item['targetStart'];end=start+item['duration']
                if has_subframe_shot:
                    insert_time = f'settb=AVTB,setpts=PTS-STARTPTS+{start:.6f}/TB'
                else:
                    # Align secondary events with the main display grid so the final
                    # encoder cannot assign an off-grid overlay to an earlier frame.
                    # Use the same nearest-microsecond comparison as overlay enable.
                    # k is visible when round(k * 1_000_000 / 30) >= start_us.
                    start_us = round(start*1_000_000)
                    first_frame = (start_us*30 - 15 + 999_999)//1_000_000
                    insert_time = f'settb=1/30,setpts=PTS-STARTPTS+{first_frame}'
                filters.append(f'[{index}:v]{insert_time}[insert{index}]')
                start_us = round((start+video_lead)*1_000_000)
                end_us = round(end*1_000_000)
                enabled = f'gte(round(t*1000000),{start_us})*lt(round(t*1000000),{end_us})'
                filters.append(f"[{video}][insert{index}]overlay=eof_action=repeat:repeatlast=1:enable='{enabled}'[v{index}]")
                video=f'v{index}'
                if item['shot'].get('audioMediaId') or not original_muted(item):
                    filters.append(f'[{index}:a]adelay={round(start*1000)}:all=1[a{index}]');audios.append(f'a{index}')
            audio='0:a'
            if len(audios)>1:
                # amix on FFmpeg 5 can drop a short final PCM block. Keep all samples
                # through the AAC boundary; the output ends at the authored duration.
                filters.append('[0:a]asetnsamples=n=1024:p=1[main_audio]')
                audios[0]='main_audio'
                filters.append(''.join(f'[{a}]' for a in audios)+f'amix=inputs={len(audios)}:duration=first:normalize=0[mix]');audio='[mix]'
            final=temp/'composite.mp4'
            cmd+=['-filter_complex',';'.join(filters),'-map',f'[{video}]','-map',audio,'-t',str(total),'-c:v','libx264','-preset','veryfast','-pix_fmt','yuv420p']
            if has_subframe_shot:
                cmd+=['-fps_mode:v','vfr','-enc_time_base:v','1:90000']
            cmd+=['-c:a','aac','-movflags','+faststart',str(final)]
            result=subprocess.run(cmd,capture_output=True,timeout=900)
            if result.returncode:raise ValueError('插入特写合成失败，源素材保持不变。')
            out=final
        if output is None:return out.read_bytes()
        with out.open('rb') as source:shutil.copyfileobj(source,output,length=1024*1024)
        return None


def add_portable_import(path, destination):
    content=json.loads((path/'draft_info.json').read_text())
    meta = portable_draft.read_json(path/'draft_meta_info.json')
    paths = {}
    records = []
    for file in sorted((path/'media').iterdir()):
        relative = file.relative_to(path)
        final = str(destination/relative)
        paths[str(file).replace('\\','/')] = final
        records.append(dict(originalPath=final, relativePath=relative.as_posix(),
                            size=file.stat().st_size, sha256=portable_draft.digest(file)))
    portable_draft.write_staged_draft(path, destination, content, meta, paths)
    portable_draft.write_json(path/portable_draft.MANIFEST,
        dict(format='longlong-portable-draft',version=1,media=records))
    shutil.copyfile(Path(portable_draft.__file__),path/'import_jianying.py')
    (path/'导入剪映.cmd').write_bytes(('''@echo off
chcp 65001 >nul
cd /d "%~dp0"
py -3 --version >nul 2>nul
if not errorlevel 1 (
  py -3 "%~dp0import_jianying.py" --interactive
) else (
  python --version >nul 2>nul
  if errorlevel 1 (
    echo 需要 Python 3.10 或更新版本：https://www.python.org/downloads/
  ) else (
    python "%~dp0import_jianying.py" --interactive
  )
)
pause
''').replace('\n','\r\n').encode('utf-8'))
    command=path/'导入剪映.command'
    command.write_text('''#!/bin/sh
cd "$(dirname "$0")" || exit 1
python3 ./import_jianying.py --interactive
status=$?
if [ -t 0 ]; then
    printf '\\n按回车关闭窗口。'
    read -r ignored
fi
exit "$status"
''',encoding='utf-8');command.chmod(0o755)
    guide=path/'交接说明.txt'
    review_guide=guide.read_text(encoding='utf-8') if guide.exists() else ''
    guide.write_text('''跨电脑导入：
1. 完整解压ZIP，保留media目录；不要只复制两个JSON文件。
2. 保存工作并退出剪映，双击“导入剪映.cmd”（Windows）或“导入剪映.command”（macOS）。本地工具需要Python 3.10+，不需要安装龙龙AI服务或额外Python库，也不会联网。
3. 核对草稿目录：通常会找到默认目录；自定义位置请填写剪映设置中的“草稿位置”。导入只新增一份草稿，素材路径改为本机实际路径，原索引会备份。
4. 打开剪映，从草稿列表进入新工程；核对素材、原声/独立音轨、字幕与构图。导入后新工程素材在剪映草稿目录内，下载的解压包可以另行归档。
Linux 导出时，若素材所在挂载不提供访问控制信息，会把新建的素材副本设为仅创建者可读。若草稿输出目录无法核验权限，请在本地工作卷导出；导入时请选择剪辑电脑的本地草稿库。
ZIP 无法携带逐用户访问规则，这类素材条目只标记为属主可读。请在剪辑账号的私有目录解压；解压工具和接收方磁盘决定最终访问权限。
命令行也可运行：python import_jianying.py --draft-root "剪映设置中的草稿目录"
首次使用剪映请先创建一个空草稿，使草稿目录和索引建立；不要将本地服务器的数据目录填在这里。

'''+review_guide,encoding='utf-8')
    return {r['relativePath']:r['sha256'] for r in records}


def draft_zip_compression(file):
    # Sample sizable movies before spending CPU re-compressing encoded footage.
    if file.suffix.lower() in {'.mp4', '.mov', '.webm'}:
        size = file.stat().st_size
        if size >= 1024*1024:
            with file.open('rb') as source:
                for quarter in (1, 2, 3):
                    source.seek(size*quarter//4)
                    sample = source.read(32768)
                    if len(zlib.compress(sample, 1)) < len(sample)*.98:
                        break
                else:
                    return zipfile.ZIP_STORED
    return zipfile.ZIP_DEFLATED


def write_archive_media(archive, path, name, expected_sha, *, backup_record=None):
    """Bind the ZIP mode, copied bytes and digest to the same open file."""
    with path.open('rb') as source:
        before=os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError('素材不是常规文件，导出已取消。')
        display_name = backup_record['name'] if backup_record is not None else name
        expected_size=backup_record['size'] if backup_record is not None else None
        if expected_size is not None and before.st_size!=expected_size:
            raise ValueError('素材大小与登记不一致：'+display_name)
        info=zipfile.ZipInfo.from_file(path,name)
        info.file_size=before.st_size
        if backup_record is not None:
            # Preserve the administrator archive's original ZIP metadata and compression.
            backup_media.check_movie(path,Path(backup_record['name']).suffix.lower())
            info.compress_type=archive.compression
            info.external_attr=(before.st_mode & 0xffff)<<16
        else:
            info.compress_type=draft_zip_compression(path)
            info.create_system=3
            mode=0o400 if portable_draft.archive_media_privately(source) else before.st_mode & 0o666
            info.external_attr=(stat.S_IFREG | mode) << 16
        hashed=hashlib.sha256()
        copied=0
        with archive.open(info,'w') as target:
            while block:=source.read(1024*1024):
                copied+=len(block)
                if expected_size is not None and copied>expected_size:
                    raise ValueError('素材在备份期间变长：'+display_name)
                hashed.update(block)
                target.write(block)
        after=os.fstat(source.fileno())
        actual=hashed.hexdigest()
        if (not os.path.samestat(before,path.stat()) or before.st_ctime_ns!=after.st_ctime_ns
                or (expected_size is not None and copied!=expected_size)
                or (expected_sha and expected_sha.lower()!=actual)):
            raise ValueError('素材内容或访问权限已变化，导出已取消。请核对素材后重试。'+display_name)
        return actual


def export(p,ep,fmt,output=None):
    if fmt=='mp4':return render_mp4(p,ep,output=output)
    root=(workspace_runtime.store.DATA/'exports').resolve()
    root.mkdir(parents=True,exist_ok=True)
    buffer=output if output is not None else io.BytesIO()
    with draft_stage(root) as temporary:
        path=make_draft(p,ep,temporary)
        destination=root/path.name
        media_hashes=add_portable_import(path,destination)
        with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as z:
            for f in path.rglob('*'):
                if not f.is_file():continue
                name=path.name+'/'+f.relative_to(path).as_posix()
                if f.name=='导入剪映.command':
                    # Windows-hosted handoffs must remain executable on Mac.
                    info=zipfile.ZipInfo.from_file(f,name)
                    info.create_system=3
                    info.external_attr=0o100755<<16
                    z.writestr(info,f.read_bytes(),compress_type=zipfile.ZIP_DEFLATED)
                elif f.is_relative_to(path/'media'):
                    write_archive_media(z,f,name,media_hashes[f.relative_to(path).as_posix()])
                else:
                    z.write(f,name,compress_type=draft_zip_compression(f))
        buffer.flush()
        if destination.exists():
            raise ValueError('同名导出已存在，请重试。')
        path.rename(destination)
    return buffer.getvalue() if output is None else None
