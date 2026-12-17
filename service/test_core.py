import unittest
from pathlib import Path
from longlong import group, parse_chapters, parse
from storyboard import validate_generated_timeline
from script_sections import episode_structure
from segments import plan
from storyboard_rows import storyboard_table


def sample(name):
    return (Path(__file__).parent.parent / 'cli' / 'examples' / name).read_text(encoding='utf-8')


class CoreTests(unittest.TestCase):
    def test_chapters(self):
        self.assertEqual(len(parse_chapters(sample('script.txt'))), 2)

    def test_duplicate_episode_keys(self):
        episodes = episode_structure('EP1\nA\nEP1\nB')['episodes']
        self.assertNotEqual(episodes[0]['sourceKey'], episodes[1]['sourceKey'])

    def test_preserve_preamble(self):
        self.assertEqual(parse_chapters('Intro\nChapter 1\nA')[0]['script'], 'Intro')

    def test_prose(self):
        shots = parse(sample('prose.txt'))
        self.assertEqual(len(shots[0]['internalShots']), 2)

    def test_duration(self):
        result = group(sample('shots.csv'), 5)
        self.assertEqual([x['duration'] for x in result['shots']], [5, 4])
        self.assertEqual(result['durationDelta'], 0)
        self.assertEqual(result['internalShotCount'], 3)

    def test_scene_boundary(self):
        self.assertEqual(group(sample('shots.csv'), 15)['segmentCount'], 2)

    def test_small_capacity(self):
        with self.assertRaises(ValueError):
            group(sample('shots.csv'), 2)

    def test_invalid_duration(self):
        for value in ['0', '-1', 'NaN', 'inf', '']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                group('画面,时长\nA,' + value, 5)

    def test_bad_columns(self):
        with self.assertRaises(ValueError):
            storyboard_table([['画面','时长'], ['A']])

    def test_overlap(self):
        overlay = dict(shotType='insert', insertFor='a', insertAt=0, duration=1)
        with self.assertRaises(ValueError):
            validate_generated_timeline([dict(id='a',duration=4), overlay, overlay])

    def test_split(self):
        shot = group(sample('shots.csv'), 5)['shots'][0]
        result = plan([shot], dict(mode='split',splitAt=1))
        self.assertEqual([x['duration'] for x in result['shots']], [3, 2])
