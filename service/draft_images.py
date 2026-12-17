"""Image playback media for editable timelines and 30 fps previews."""
import json
import math
import shutil
import subprocess

from PIL import Image

from portable_draft import create_private_draft_file, finish_playback_file


GIF_INPUT = ['-stream_loop', '-1', '-ignore_loop', '1', '-min_delay', '1']
ALPHA_MOV = ['-c:v', 'prores_ks', '-profile:v', '4444', '-pix_fmt', 'yuva444p10le', '-alpha_bits', '16']


def still_for_draft(image, source, directory):
    target = directory / (source.name + '.png')
    if not target.exists():
        create_private_draft_file(target)
        image.convert('RGBA').save(target)
        finish_playback_file(source, target)
    return target


def webp_playback(source, duration, directory):
    # Some MediaInfo builds cannot read WebP dimensions, even for valid files.
    # Keep the original in the handoff and register a portable playback copy.
    try:
        with Image.open(source) as image:
            if not getattr(image, 'is_animated', False):
                return still_for_draft(image, source, directory)
            frames = math.ceil(duration * 30) + 1
            target = directory / f'{source.name}.{frames}f.mov'
            if target.exists():
                return target
            create_private_draft_file(target)
            width, height = image.size
            command = ['ffmpeg', '-v', 'error', '-nostdin', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgba',
                       '-s:v', f'{width}x{height}', '-r', '30', '-i', 'pipe:0', '-an', *ALPHA_MOV, str(target)]
            with subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL) as encoder:
                try:
                    frame_end_ms = next_frame = 0
                    for output_frame in range(frames):
                        while output_frame * 1000 >= frame_end_ms * 30:
                            image.seek(next_frame)
                            rgba = image.convert('RGBA').tobytes()
                            frame_end_ms += max(1, int(image.info.get('duration') or 100))
                            next_frame = (next_frame + 1) % image.n_frames
                        encoder.stdin.write(rgba)
                    encoder.stdin.close()
                    if encoder.wait(timeout=900):
                        raise ValueError('WebP 动图无法转换为剪映播放素材。')
                finally:
                    if encoder.poll() is None:
                        encoder.kill()
            finish_playback_file(source, target)
            return target
    except (Image.DecompressionBombError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError('无法读取 WebP 或生成剪映播放素材，请核对文件与 FFmpeg。') from error


def gif_for_draft(source, duration):
    try:
        with Image.open(source) as image:
            if not getattr(image, 'is_animated', False):
                return still_for_draft(image, source, source.parent)
    except (Image.DecompressionBombError, OSError) as error:
        raise ValueError('GIF 无法按原尺寸解码，请检查素材。') from error

    # Keep the whole shot editable as one segment. An extra frame covers sub-frame
    # plans and the editor library's millisecond-rounded measurement of the MOV.
    frames = math.ceil(duration*30) + 1
    target = source.with_name(f'{source.name}.{frames}f.mov')
    if not target.exists():
        if not shutil.which('ffmpeg'):
            raise ValueError('需要 FFmpeg 将动图导入剪映。')
        create_private_draft_file(target)
        result = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', *GIF_INPUT,
                                 '-i', str(source), '-an', '-vf', 'fps=30', '-frames:v', str(frames),
                                 *ALPHA_MOV, str(target)], capture_output=True, timeout=900)
        if result.returncode:
            raise ValueError('动图无法转换为剪映播放素材，请检查 GIF 文件。')
        finish_playback_file(source,target)
    return target

def preview_alpha(source, codec):
    """Keep ordinary opaque inserts on the compact H.264 intermediate."""
    if codec in ('h264', 'mpeg4', 'mpeg2video', 'mjpeg'):
        return False, []
    result = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                             '-show_entries', 'stream=pix_fmt:stream_tags=alpha_mode',
                             '-of', 'json', str(source)], capture_output=True, timeout=30)
    streams = json.loads(result.stdout).get('streams', []) if not result.returncode else []
    if not streams:
        raise ValueError('无法读取插镜的像素格式，请检查素材。')
    stream = streams[0]
    if str(stream.get('tags', {}).get('alpha_mode')) == '1' and codec in ('vp8','vp9'):
        return True, ['-c:v','libvpx-vp9' if codec=='vp9' else 'libvpx']
    fmt = stream.get('pix_fmt','')
    return fmt=='pal8' or fmt.startswith(('yuva','gbrap','rgba','bgra','argb','abgr','ya','ayuv')), []
