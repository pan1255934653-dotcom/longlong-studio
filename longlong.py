"""Offline script and camera-plan tools. No providers or network."""
import argparse
import csv
import io
import json
import math
import pathlib
import sys

from script_sections import parse_chapters
from storyboard_rows import storyboard_table, storyboard_shot
from storyboard import new_shot
from storyboard_prose import parse
from segments import plan


def group(text, seconds):
    if not math.isfinite(seconds) or not 0 < seconds <= 3600:
        raise ValueError('段长需要在 0 到 3600 秒之间')
    records, _ = storyboard_table(list(csv.reader(io.StringIO(text), strict=True)))
    shots = []
    for i, row in enumerate(records):
        if 'duration' not in row:
            raise ValueError(f'请填写第 {i+1} 镜的时长')
        shot = new_shot(storyboard_shot(row, i))
        shots.append(shot)
    return plan(shots, {'capacity': seconds})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=['chapters', 'plan', 'prose'])
    cli.add_argument('file', type=pathlib.Path)
    cli.add_argument('--seconds', type=float, default=15)
    args = cli.parse_args()
    try:
        text = args.file.read_text(encoding='utf-8-sig')
        if not text.strip():
            raise ValueError('输入为空')
        if args.mode == 'chapters':
            out = parse_chapters(text)
        elif args.mode == 'prose':
            out = parse(text)
        else:
            out = group(text, args.seconds)
        print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError, csv.Error) as exc:
        cli.error(str(exc))


if __name__ == '__main__':
    main()
