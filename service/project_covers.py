"""Local video-frame selection for project cards; never changes source media."""
import project_access
from functools import lru_cache
from collections import OrderedDict
import hashlib
import io
import json
import math
from pathlib import Path
import subprocess
from threading import Lock
import time

from PIL import Image, ImageFilter, ImageOps, ImageStat
from card_covers import fingerprint

_lock = Lock()
_previews = OrderedDict()
MAX_CLIPS = 3
POSITIONS = (.15, .38, .62, .85)
# Uploaded playlists must not fetch URLs or read another project's local files.
INPUT_LIMITS = ['-protocol_whitelist', 'file,pipe', '-format_whitelist', 'mov,matroska,webm,ogg']


def project_shots(project):
    for episode in project.get('episodes', []):
        owner = project if episode['id'] == project.get('activeEpisodeId') else episode
        yield from owner.get('shots', [])


def sources(project, records):
    """Prefer chosen clips; otherwise use the latest available video per shot."""
    media = records if isinstance(records, dict) else {m['id']: m for m in records}
    chosen, available, images = [], [], []
    for shot in project_shots(project):
        candidates = shot.get('candidates', [])
        selected = next((c for c in candidates if c['id'] == shot.get('selectedId')), {})
        record = media.get(selected.get('mediaId'), {})
        if record.get('mime', '').startswith('video/'):chosen.append(record)
        if record.get('mime', '').startswith('image/'):images.append(record)
        video = next((media[c['mediaId']] for c in reversed(candidates)
                      if media.get(c.get('mediaId'), {}).get('mime', '').startswith('video/')), None)
        if video:available.append(video)
    images.extend(media[a['mediaId']] for a in project.get('assets', [])
                  if media.get(a.get('mediaId'), {}).get('mime', '').startswith('image/'))
    videos = list({m['id']: m for m in chosen or available}.values())
    if len(videos) > MAX_CLIPS:
        videos = [videos[math.floor(i * (len(videos) - 1) / (MAX_CLIPS - 1) + .5)] for i in range(MAX_CLIPS)]
    return videos, images[0] if images else None


def description(project, records):
    videos, fallback = sources(project, records)
    if videos:
        return dict(video=True, version='|'.join(m['id'] + ':' + (m.get('sha256') or '') for m in videos))
    return dict(id=fallback['id'], sha256=fallback.get('sha256')) if fallback else None


def quality(frame):
    """Score visible detail/exposure, rejecting blank and heavily clipped frames."""
    gray = ImageOps.fit(frame.convert('L'), (160, 90))
    histogram = gray.histogram()
    count = gray.width * gray.height
    dark, light = sum(histogram[:18]) / count, sum(histogram[239:]) / count
    stats = ImageStat.Stat(gray)
    mean, contrast = stats.mean[0], stats.stddev[0]
    if mean < 24 or mean > 232 or contrast < 10 or dark > .78 or light > .78:return None
    edges = gray.filter(ImageFilter.FIND_EDGES).crop((1, 1, 159, 89))
    detail = ImageStat.Stat(edges).mean[0]
    exposure = max(0, 1 - abs(mean - 128) / 128)
    score = .45 * min(detail / 18, 1) + .25 * min(contrast / 60, 1) + .30 * exposure - .35 * (dark + light)
    histogram = [sum(histogram[i:i+16]) / count for i in range(0, 256, 16)]
    return score, histogram


def choose(frames):
    rated = [(frame, quality(frame)) for frame in frames]
    rated = [(frame, rating) for frame, rating in rated if rating is not None]
    if not rated:return None
    average = [sum(rating[1][i] for _, rating in rated) / len(rated) for i in range(16)]
    # A small representativeness term breaks ties between similarly clear frames.
    return max(rated, key=lambda item: item[1][0] - .12 * sum(abs(a-b) for a,b in zip(item[1][1], average)))[0]


def _run(command, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:raise TimeoutError('封面抽帧超时。')
    return subprocess.run(command, capture_output=True, timeout=min(remaining, 4), check=True).stdout


class PartialFrames(Exception):
    """A transient extraction failure must not enter the file-fingerprint cache."""


@lru_cache(maxsize=32)
def _frames(path, digest, expected):
    deadline = time.monotonic() + 8
    # Verify the registered source once per fingerprint; cache only derivatives.
    with path.open('rb') as source:
        hasher = hashlib.sha256()
        for block in iter(lambda: source.read(1024 * 1024), b''):
            hasher.update(block)
            if time.monotonic() > deadline:raise TimeoutError('封面读取超时。')
        if digest and hasher.hexdigest() != digest:raise ValueError('封面源文件与素材记录不一致。')
    probe = json.loads(_run(['ffprobe', '-v', 'error', *INPUT_LIMITS, '-show_entries', 'format=duration', '-of', 'json', str(path)], deadline))
    duration = float(probe.get('format', {}).get('duration') or 0)
    if not math.isfinite(duration) or duration <= 0:return ()
    frames = []
    for fraction in POSITIONS:
        try:
            raw = _run(['ffmpeg', '-v', 'error', '-nostdin', '-threads', '1', '-ss', str(duration * fraction),
                        *INPUT_LIMITS, '-i', str(path), '-map', '0:v:0', '-frames:v', '1', '-an', '-sn',
                        '-vf', 'scale=768:432:force_original_aspect_ratio=decrease', '-threads', '1',
                        '-f', 'image2pipe', '-vcodec', 'mjpeg', '-pix_fmt', 'yuvj420p', '-q:v', '3', 'pipe:1'], deadline)
            frames.append(raw)
        except (OSError, ValueError, subprocess.SubprocessError, TimeoutError):
            continue
    if fingerprint(path.stat()) != expected:raise ValueError('封面源文件已更改。')
    if len(frames) != len(POSITIONS):
        raise PartialFrames(tuple(frames))
    return tuple(frames)


def preview(root, videos):
    """At most three clips, four positions each; concurrent readers share cache."""
    frames = []
    with _lock:
        inputs = []
        complete = True
        for media in videos:
            path = Path(root) / media['file']
            try:
                inputs.append((path, media.get('sha256'), fingerprint(path.stat())))
            except OSError:
                complete = False
        key = tuple(inputs)
        if complete and key in _previews:
            _previews.move_to_end(key)
            return _previews[key]
        for path, digest, version in inputs:
            try:
                try:
                    encoded = _frames(path, digest, version)
                except PartialFrames as error:
                    encoded = error.args[0]
                    complete = False
                if fingerprint(path.stat()) != version:
                    raise ValueError('封面源文件已更改。')
                # A seek past the final displayed frame legitimately produces no bytes.
                for raw in filter(None, encoded):
                    with Image.open(io.BytesIO(raw)) as image:
                        frames.append(ImageOps.fit(image.convert('RGB'), (768, 432), method=Image.Resampling.LANCZOS))
            except (OSError, ValueError, subprocess.SubprocessError, TimeoutError):
                complete = False
        best = choose(frames)
        if best is None:
            return None
        output = io.BytesIO()
        best.save(output, 'JPEG', quality=86)
        data = output.getvalue()
        if complete:
            _previews[key] = data
            if len(_previews) > 32:
                _previews.popitem(last=False)
        return data


def serve(handler, store, project_id):
    import media_types
    import workspace_state
    from urllib.parse import quote

    def read():
        with store.connect() as db:
            db.execute('BEGIN')
            project = project_access.find_project(project_access.raw_state(db), project_id)
            workspace_state.normalize(dict(projects=[project]), readonly_mirrors=True)
            identifiers = {c.get('mediaId') for shot in project_shots(project) for c in shot.get('candidates', [])}
            identifiers.update(a.get('mediaId') for a in project.get('assets', []))
            ids = list(identifiers - {None})
            records = {}
            for i in range(0, len(ids), 400):
                batch = ids[i:i+400]
                query = 'SELECT * FROM media WHERE id IN (' + ','.join('?' for _ in batch) + ')'
                for row in db.execute(query, batch):
                    records[row['id']] = media_types.registered_media(row)
            videos, fallback = sources(project, records)
            signature = [(m['id'], m.get('sha256')) for m in videos + ([fallback] if fallback else [])]
            return videos, fallback, signature

    videos, fallback, signature = read()
    data = preview(store.DATA / 'media', videos)
    # Rendering can take seconds: revocation and account disabling must still win.
    if not store.AUTH.authorize(handler, '/api/projects/cover', 'GET'):return
    project_access.begin(handler, store)
    _, current_fallback, current_signature = read()
    if signature != current_signature:
        return handler.send_bytes(b'', 'image/png', 409, {'Cache-Control': 'private, no-store'})
    if data:
        return handler.send_bytes(data, 'image/jpeg', extra={'Cache-Control': 'private, no-store'})
    if current_fallback:
        return handler.send_bytes(b'', 'image/png', 302, {'Cache-Control': 'private, no-store',
            'Location': '/media/' + quote(current_fallback['id'], safe='') + '?preview=cover'})
    # The card's existing project-title background remains visible when no frame qualifies.
    output = io.BytesIO()
    Image.new('RGBA', (1, 1)).save(output, 'PNG')
    return handler.send_bytes(output.getvalue(), 'image/png', extra={'Cache-Control': 'private, no-store'})
