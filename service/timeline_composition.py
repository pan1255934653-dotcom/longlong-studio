"""Resolve export canvas size and shot audio settings, including legacy edit fields."""
from fractions import Fraction

from project_metadata import RATIO


def dimensions(p):
    # Stored projects may use decimal or reduced ratios (2.39:1 and 239:100).
    value=p.get('ratio')
    match=RATIO.fullmatch(value.strip()) if isinstance(value,str) else None
    if not match:return 1920,1080  # Legacy projects without a numeric ratio.
    width,height=map(Fraction,match.groups())
    if not width or not height:raise ValueError('导出画幅的宽和高都必须大于零。')
    # Keep the existing 1080-pixel short side; bound bespoke panoramic canvases.
    scale=min(1080/min(width,height),3840/max(width,height))
    if min(width,height)*scale<2:
        raise ValueError('项目画幅过于狭长，无法在 3840 像素内生成有效的成片画布。')
    return 2*round(width*scale/2),2*round(height*scale/2)


def original_muted(item):
    s=item['shot']
    return bool(s.get('audioMediaId') or s.get('muteOriginal',item['track']==1))


def audio_offset(shot):
    return float(shot.get('audioOffset', shot.get('edit', {}).get('audioOffset', 0)) or 0)


def sound(shot):
    source = ('independent' if shot.get('audioMediaId') else
              'muted' if shot.get('muteOriginal', shot.get('shotType') == 'insert') else 'original')
    return dict(source=source, mediaId=shot.get('audioMediaId') if source == 'independent' else None,
                offset=audio_offset(shot) if source == 'independent' else 0)


def apply_sound(shot, value):
    shot.update(audioMediaId=value['mediaId'], audioOffset=value['offset'], muteOriginal=value['source'] != 'original')
    shot['edit'] = dict(shot.get('edit') or {}, audioSource=value['source'],
                        audioMediaId=value['mediaId'], audioOffset=value['offset'])
