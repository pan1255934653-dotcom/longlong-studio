"""Choose a supported HTTP content coding and stream large workspace reads."""
from functools import lru_cache
import gzip
import io

try:
    import brotli
except ImportError:  # The minimal local installation can still use gzip.
    brotli = None


def negotiate(header, *, allow_brotli):
    qualities = {}
    for item in header.lower().split(','):
        name, *parameters = item.strip().split(';')
        quality = 1.0
        for parameter in parameters:
            key, _, value = parameter.strip().partition('=')
            if key.strip() == 'q':
                try:
                    quality = float(value)
                except ValueError:
                    quality = 0.0
        qualities[name.strip()] = quality if 0 < quality <= 1 else 0.0

    gzip_quality = qualities.get('gzip', qualities.get('*', 0))
    # Keep the established gzip fallback for wildcard-only clients.
    br_quality = qualities.get('br', 0) if allow_brotli and brotli is not None else 0
    if qualities.get('identity', 0) > max(gzip_quality, br_quality):
        return None
    if br_quality and br_quality >= gzip_quality:
        return 'br'
    return 'gzip' if gzip_quality else None


def brotli_body(chunks, *, quality=4):
    compressor = brotli.Compressor(mode=brotli.MODE_TEXT, quality=quality)
    output = io.BytesIO()
    for chunk in chunks:
        output.write(compressor.process(chunk))
    output.write(compressor.finish())
    return output.getvalue()


# Two encodings of the shipped UI fit here. Large or binary assets bypass this cache.
@lru_cache(maxsize=96)
def _encoded_asset(path, encoding, fingerprint):
    raw = path.read_bytes()
    # This result is reused, so spend more CPU once than for a dynamic response.
    return brotli_body((raw,), quality=6) if encoding == 'br' else gzip.compress(raw, compresslevel=6, mtime=0)


def asset_body(path, encoding):
    if encoding and path.suffix in {'.js', '.css', '.svg'}:
        stat = path.stat()
        if 1024 <= stat.st_size <= 512 * 1024:
            # In a local checkout a file can be edited while the server stays up.
            fingerprint = (stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns, stat.st_size)
            return _encoded_asset(path, encoding, fingerprint), {'Content-Encoding': encoding}
    return path.read_bytes(), {}
