"""Immutable frontend resources retained across API image switches."""
import os
from pathlib import Path
import re


PREFIX='/app-v/'
SUFFIXES={'.js','.css','.svg','.png','.jpg','.jpeg','.gif','.webp','.woff','.woff2','.ttf','.ico'}


def resolve(path,root,current):
    if not path.startswith(PREFIX):return None
    parts=path[len(PREFIX):].split('/')
    if len(parts)<2 or not re.fullmatch('[a-f0-9]{64}',parts[0]):return None
    if any(not part or part.startswith('.') or '\\' in part for part in parts[1:]):return None
    relative=Path(*parts[1:])
    if relative.suffix not in SUFFIXES:return None
    directory=os.environ.get('LONGLONG_ASSET_DIRECTORY')
    if directory:
        base=Path(directory)/parts[0]
    elif parts[0]==current['buildId']:
        base=root/'app'
    else:return None
    target=base/relative
    for item in (target,*target.parents):
        if item==base.parent:break
        if item.is_symlink():return None
    return target if target.is_file() and target.resolve().is_relative_to(base.resolve()) else None


def index(raw,root,current):
    def replace(match):
        path=match.group(2)
        relative=Path(path.lstrip('/'))
        if relative.suffix not in SUFFIXES or not (root/'app'/relative).is_file():return match.group(0)
        return match.group(1)+'"'+PREFIX+current['buildId']+'/'+relative.as_posix()+'"'
    return re.sub(rb'(src=|href=)"(/[^"?#]+)"',lambda match:replace_text(match,replace),raw)


def replace_text(match,replace):
    # Preserve Unicode HTML outside the tiny ASCII attribute match.
    class TextMatch:
        def group(self,index):return match.group(index).decode()
    return replace(TextMatch()).encode()
