"""Local face flags for editorial review. No recognition or automatic cropping."""
import workspace_media
import workspace_runtime
from timestamps import utc_timestamp
import project_access
import workspace_state
from workspace_transactions import begin_write
import json
import math
from pathlib import Path
import threading


DETECTOR='opencv-haar-frontal-profile-v1'
LOCK=threading.Lock()


def capability():
    try:
        import cv2
        ready=all((Path(cv2.data.haarcascades)/name).is_file() for name in ('haarcascade_frontalface_default.xml','haarcascade_profileface.xml'))
        return dict(available=ready,version=cv2.__version__,detector=DETECTOR)
    except ImportError:
        return dict(available=False,detector=DETECTOR,install='python -m pip install -r service/requirements.txt')


def classifiers():
    try:import cv2
    except ImportError:raise ValueError('请安装service/requirements.txt以启用本机查脸。') from None
    models=[cv2.CascadeClassifier(str(Path(cv2.data.haarcascades)/name)) for name in ('haarcascade_frontalface_default.xml','haarcascade_profileface.xml')]
    if any(model.empty() for model in models):raise ValueError('本机OpenCV人脸模型缺失。')
    return models


def boxes(frame,models):
    import cv2
    height,width=frame.shape[:2];scale=min(1,960/max(width,height))
    gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
    if scale<1:gray=cv2.resize(gray,None,fx=scale,fy=scale)
    gray=cv2.equalizeHist(gray);found=[]
    for model,flipped in ((models[0],False),(models[1],False),(models[1],True)):
        image=cv2.flip(gray,1) if flipped else gray
        for x,y,w,h in model.detectMultiScale(image,scaleFactor=1.1,minNeighbors=5,minSize=(20,20)):
            if flipped:x=gray.shape[1]-x-w
            box=dict(x=round(x/scale),y=round(y/scale),width=round(w/scale),height=round(h/scale))
            # Frontal/profile passes may flag the same region; keep one review box.
            if not any(abs(box['x']-b['x'])<box['width']*.25 and abs(box['y']-b['y'])<box['height']*.25 for b in found):found.append(box)
    return found


def scan(media_id,check=lambda:None,force=False):
    m=workspace_media.media_record(media_id)
    if not m['mime'].startswith(('image/','video/')):raise ValueError('查脸需要图片或视频。')
    with LOCK:
        check()
        with workspace_runtime.store.connect() as db:
            row=db.execute('SELECT data FROM face_checks WHERE media_id=? AND sha256=? AND detector=?',(media_id,m['sha256'],DETECTOR)).fetchone()
        if row and not force:
            cached=json.loads(row['data'])
            count=cached.get('expectedFrames',0)
            cached['expectedFrames']=int(count) if math.isfinite(count) and count>0 else 0
            return cached
        models=classifiers()
        import cv2
        path=str(workspace_runtime.store.DATA/'media'/m['file']);capture=cv2.VideoCapture(path)
        if not capture.isOpened():raise ValueError('查脸无法打开媒体。')
        flags=[];frames=0;count=capture.get(cv2.CAP_PROP_FRAME_COUNT);fps=capture.get(cv2.CAP_PROP_FPS)
        # Image demuxers can report a negative sentinel or NaN for frame count.
        # Zero denotes unavailable metadata, never a negative progress total.
        expected=int(count) if math.isfinite(count) and count>0 else 0
        fps=fps if math.isfinite(fps) and fps>0 else 25
        previous_time=-1;duration=0
        try:
            while True:
                check();ok,frame=capture.read()
                if not ok:break
                current=capture.get(cv2.CAP_PROP_POS_MSEC)/1000
                if not math.isfinite(current) or current<0 or current<=previous_time:current=frames/fps
                previous_time=current;regions=boxes(frame,models);duration=current+1/fps
                if regions:
                    if flags and flags[-1]['lastFrame']==frames-1:
                        flag=flags[-1];flag['end']=round(duration,6);flag['lastFrame']=frames
                    else:
                        flag=dict(start=round(current,6),end=round(duration,6),firstFrame=frames,lastFrame=frames,frames=[]);flags.append(flag)
                    flag['frames'].append(dict(frame=frames,time=round(current,6),boxes=regions))
                frames+=1
        finally:capture.release()
        if not frames:raise ValueError('查脸没有解码出任何画面。')
        complete=not expected or frames>=expected
        result=dict(mediaId=media_id,sha256=m['sha256'],detector=DETECTOR,status='complete' if complete else 'incomplete',
                    framesScanned=frames,expectedFrames=expected,duration=round(duration,6),coverage='all_decoded_frames',
                    faceFlags=flags,requiresReview=bool(flags) or not complete,checkedAt=utc_timestamp(),
                    note='机器标记供复核；未检出不代表排除局部脸、遮挡脸或侧脸，不是人工无脸验收。')
        if complete:
            with workspace_runtime.store.connect() as db:
                written=db.execute('INSERT OR REPLACE INTO face_checks SELECT ?,?,?,? '
                                   'WHERE EXISTS (SELECT 1 FROM media WHERE id=? AND sha256=?)',
                                   (media_id,m['sha256'],DETECTOR,json.dumps(result,ensure_ascii=False),media_id,m['sha256']))
                if not written.rowcount:
                    raise ValueError('素材已删除或更新，本次检测结果未保存。')
        return result


def inspect_result(job,result,check):
    """Keep completed media even when optional local analysis is unavailable."""
    if (job.get('snapshot',{}).get('shot') or {}).get('shotType')!='insert':return result
    for media in result.get('media',[]):
        if media.get('faceCheck',{}).get('status')=='complete':continue
        check()
        try:report=scan(media['id'],check)
        except Exception as error:
            from job_errors import Stopped
            if isinstance(error,Stopped):raise
            report=dict(status='failed',requiresReview=True,error=str(error),faceFlags=[])
        media['faceCheck']=report;media['faceFlags']=report['faceFlags']
    return result


def inspect_candidate(data):
    report=scan(data['mediaId'],force=bool(data.get('force')))
    result=dict(faceCheck=report,faceFlags=report['faceFlags'])
    if data.get('candidateId'):
        with workspace_runtime.store.connect() as db:
            begin_write(db)
            row=db.execute('SELECT revision,state FROM workspace WHERE id=1').fetchone();state=workspace_state.normalize(json.loads(row['state']))
            p=project_access.find_project(state,data['projectId']);ep=workspace_state.working_episode(p,data.get('episodeId'))
            shot=next((s for s in ep['shots'] if s['id']==data.get('shotId')),None)
            candidate=next((c for c in (shot or {}).get('candidates',[]) if c['id']==data['candidateId']),None)
            if not candidate or candidate['mediaId']!=data['mediaId']:raise ValueError('候选已改变，请刷新后重新检查。')
            candidate.update(faceCheck=report,faceFlags=report['faceFlags']);workspace_state.normalize(state,sync=True)
            db.execute('UPDATE workspace SET revision=revision+1,state=? WHERE id=1',(json.dumps(state,ensure_ascii=False),))
            result['revision']=row['revision']+1
    return result
