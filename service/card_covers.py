"""Size-limited previews for project covers and uncropped asset cards."""
from functools import lru_cache
import hashlib
import io
import os
from threading import Lock

from PIL import Image, ImageOps

# One decode at a time bounds peak RAM when several employees open the same list.
_decode_lock = Lock()
_MAX_PIXELS = 32_000_000
_MAX_PREVIEW_BYTES = 512 * 1024


def fingerprint(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=32)
def _render(path, digest, expected, variant):
    with path.open('rb') as source:
        if fingerprint(os.fstat(source.fileno())) != expected:
            raise ValueError('封面源文件已更改，请刷新。')
        if digest:
            hasher = hashlib.sha256()
            for block in iter(lambda: source.read(1024 * 1024), b''):
                hasher.update(block)
            if hasher.hexdigest() != digest:
                raise ValueError('封面与素材记录不一致。')
            source.seek(0)
        try:
            return _encode(source, expected[2], variant)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            # Browsers can display some legacy or truncated inputs that Pillow
            # cannot transform. The original stays on the protected media path.
            return None


def _encode(source, source_bytes, variant):
    with Image.open(source, formats=('PNG', 'JPEG', 'WEBP')) as original:
        if original.width * original.height > _MAX_PIXELS or getattr(original, 'is_animated', False):
            return None
        # Converting high-bit-depth grayscale directly to RGB clips most
        # values to white. Keep these and unusual colour spaces native.
        if original.format == 'PNG' and not original.info.get('icc_profile') and 'srgb' not in original.info:
            if 'gamma' in original.info or 'chromaticity' in original.info:
                return None
        if original.mode not in {'1', 'L', 'LA', 'P', 'PA', 'RGB', 'RGBA'}:
            return None
        if original.info.get('icc_profile') and original.mode not in {'RGB', 'RGBA'}:
            return None
        oriented = ImageOps.exif_transpose(original)
        alpha = oriented.has_transparency_data
        mode = 'RGBA' if alpha else 'RGB'
        if variant == 'asset':
            if max(oriented.size) <= 512:
                return None
            preview = oriented.convert(mode)
            preview.thumbnail((512, 512), Image.Resampling.LANCZOS)
        else:
            # Limit the crop itself to available source pixels, including panoramas.
            width = min(768, oriented.width, oriented.height * 16 // 9)
            height = max(1, round(width * 9 / 16))
            if width < 1 or (oriented.width <= 768 and oriented.height <= 432):
                return None
            preview = ImageOps.fit(oriented.convert(mode), (width, height), method=Image.Resampling.LANCZOS)
        output = io.BytesIO()
        profile = original.info.get('icc_profile')
        options = {'icc_profile': profile} if profile else {}
        if alpha:
            preview.save(output, 'WEBP', quality=86, method=2, **options)
            mime = 'image/webp'
        else:
            preview.save(output, 'JPEG', quality=86, **options)
            mime = 'image/jpeg'
        data = output.getvalue()
        if len(data) >= source_bytes or len(data) > _MAX_PREVIEW_BYTES:
            return None
        return data, mime


def preview(path, media, variant='cover'):
    if media['mime'] not in {'image/jpeg', 'image/png', 'image/webp'}:
        return None
    with _decode_lock:
        version = fingerprint(path.stat())
        if version[2] < 64 * 1024:
            return None
        result = _render(path, media['sha256'], version, variant)
        if fingerprint(path.stat()) != version:
            raise ValueError('封面源文件已更改，请刷新。')
        return result
