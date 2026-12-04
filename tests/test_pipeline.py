import base64
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

import common  # noqa: E402
import speak  # noqa: E402
import timeline  # noqa: E402

try:
    import jieba  # noqa: F401
    HAS_JIEBA = True
except ImportError:
    HAS_JIEBA = False


def project(segments, **extra):
    return common.merge(common.DEFAULTS, dict(segments=segments, **extra))


def words(text, step=0.2):
    chars = common.norm(text)
    return [(c, i * step, (i + 1) * step) for i, c in enumerate(chars)]


class CaptionTests(unittest.TestCase):
    def test_splits_on_punctuation(self):
        got = timeline.split_captions({'text': '不想走大团，也不想起早贪黑。'}, 13)
        self.assertEqual(got, ['不想走大团', '也不想起早贪黑'])

    def test_manual_captions_must_match_text(self):
        with self.assertRaises(SystemExit):
            timeline.split_captions({'text': '龙脊梯田', 'captions': ['龙脊']}, 13)

    @unittest.skipUnless(HAS_JIEBA, 'jieba not installed')
    def test_long_clause_keeps_words_whole(self):
        got = timeline.split_captions({'text': '全程没有任何的强制购物和隐形消费'}, 10)
        self.assertEqual(''.join(got), '全程没有任何的强制购物和隐形消费')
        self.assertTrue(all(len(x) <= 10 for x in got))
        for word in ('任何', '强制', '购物', '隐形', '消费'):
            self.assertTrue(any(word in x for x in got), word)


class TimelineTests(unittest.TestCase):
    def test_shots_cover_video_and_follow_anchors(self):
        data = project([
            {'text': '想带家人看海。', 'shots': [{'src': 'a'}, {'src': 'b'}]},
            {'text': '龙脊梯田、漓江、西街。', 'shots': [{'src': 'c'}, {'src': 'd', 'at': '漓江'}, {'src': 'e', 'at': '西街'}]},
        ])
        text = '想带家人看海龙脊梯田漓江西街'
        plan = timeline.build(data, words(text), len(text) * 0.2)
        shots = plan['shots']
        self.assertEqual(shots[0]['start'], 0)
        self.assertEqual(sum(s['frames'] for s in shots), plan['frames'])
        for a, b in zip(shots, shots[1:]):
            self.assertAlmostEqual(a['end'], b['start'])
        self.assertAlmostEqual(shots[3]['start'], text.index('漓') * 0.2, delta=1 / 30)
        self.assertEqual([c['text'] for c in plan['captions']][-3:], ['龙脊梯田', '漓江', '西街'])
        for a, b in zip(plan['captions'], plan['captions'][1:]):
            self.assertLessEqual(a['end'], b['start'] + 1e-9)

    def test_spoken_respelling_keeps_display_text(self):
        data = project([{'text': '到逢简水乡。', 'speak': '到冯简水乡。', 'shots': [{'src': 'a'}]}])
        plan = timeline.build(data, words('到冯简水乡'), 1.0)
        self.assertEqual(plan['captions'][0]['text'], '到逢简水乡')

    def test_wrong_voice_is_rejected(self):
        data = project([{'text': '龙脊梯田风景', 'shots': [{'src': 'a'}]}])
        with self.assertRaises(SystemExit):
            timeline.build(data, words('今天天气很好'), 1.2)

    def test_srt_stamp(self):
        self.assertEqual(timeline.stamp(3661.5), '01:01:01,500')
        self.assertEqual(timeline.stamp(61.25, ass=True), '0:01:01.25')


class SpeakTests(unittest.TestCase):
    def stream(self, final=True):
        events = [{'event': 'audio', 'audio': base64.b64encode(b'\x01\x00' * 10).decode()},
                  {'event': 'alignment', 'words': [{'word': '海', 'startTime': 0, 'endTime': 0.2}]}]
        if final:
            events.append({'event': 'final', 'reason': speak.CLOSED})
        return [json.dumps(e) for e in events]

    def test_stream_needs_closing_event(self):
        pcm, got, _ = speak.parse_stream(self.stream())
        self.assertEqual((len(pcm), got[0][0]), (20, '海'))
        with self.assertRaises(ValueError):
            speak.parse_stream(self.stream(final=False))

    def test_dry_run_sends_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'project.json'
            path.write_text(json.dumps({'segments': [{'text': '看海'}]}), encoding='utf-8')
            original, speak.call = speak.call, lambda *a: self.fail('network call in dry run')
            try:
                speak.main(['--project', str(path), '--out', str(Path(temp) / 'voice')])
            finally:
                speak.call = original
            self.assertFalse((Path(temp) / 'voice').exists())


class PhotoTests(unittest.TestCase):
    def test_phone_photo_orientation_is_applied(self):
        import render
        from PIL import Image
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'phone.jpg'
            exif = Image.Exif()
            exif[274] = 6
            Image.new('RGB', (120, 80)).save(path, exif=exif)
            self.assertEqual(render.open_photo({'src': str(path)}).size, (80, 120))


class FitTests(unittest.TestCase):
    def test_blur_fit_keeps_sharp_box_inside_canvas(self):
        import render
        from PIL import Image
        picture = Image.new('RGB', (160, 90), (200, 200, 200))
        shot = {'src': 'x.jpg', 'fit': 'blur'}
        canvas = render.compose(picture, shot, 108, 192)
        height, top = render.frame_box(shot, 108, 192)
        self.assertEqual(canvas.size, (108, 192))
        self.assertEqual(canvas.getpixel((54, top + height // 2)), (200, 200, 200))
        self.assertLess(canvas.getpixel((54, 2))[0], 150)
        with self.assertRaises(SystemExit):
            render.fit_mode({'fit': 'stretch'})


class PaceTests(unittest.TestCase):
    def test_short_phrases_are_measured_together(self):
        import pace
        self.assertEqual(pace.group([(2, 0, 1), (2, 1, 2), (6, 2, 3), (2, 3, 4)]), [[0, 1], [2, 3]])

    def test_slow_opening_is_flagged(self):
        import pace
        phrases = [(6, 0, 2.0), (6, 2.1, 3.3), (6, 3.4, 4.6), (6, 4.7, 5.9)]
        middle, off = pace.uneven(pace.measure(phrases))
        self.assertAlmostEqual(middle, 5.0)
        self.assertEqual([u['members'] for u in off], [[0]])

    @unittest.skipUnless(shutil.which('ffmpeg') or os.environ.get('FFMPEG_DIR'), 'ffmpeg not available')
    def test_leveling_evens_rate_and_keeps_timestamps_ordered(self):
        import pace
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'voice.wav'
            with wave.open(str(source), 'wb') as out:
                out.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
                out.writeframes(struct.pack('<h', 3000) * int(24000 * 5.8))
            data = project([{'text': '想去广东看看，一路都是美食。', 'shots': []},
                            {'text': '海边住上一晚。', 'shots': []}])
            spans = [(0.0, 1.6), (2.2, 3.4), (4.0, 5.2)]
            chars = common.norm('想去广东看看一路都是美食海边住上一晚')
            timed = [(c, a + i % 6 * (b - a) / 6, a + (i % 6 + 1) * (b - a) / 6)
                     for i, c in enumerate(chars) for a, b in [spans[i // 6]]]
            pcm, rate, moved, report = pace.level(common.FFmpeg(), source, timed, pace.phrases_of(data, timed))
            self.assertLess(report['range_after'][1] - report['range_after'][0],
                            report['range_before'][1] - report['range_before'][0])
            self.assertEqual(report['still_uneven'], [])
            self.assertTrue(all(a[1] <= b[1] for a, b in zip(moved, moved[1:])))
            self.assertLessEqual(moved[-1][2], len(pcm) / 2 / rate + 0.01)


class SafetyTests(unittest.TestCase):
    def test_output_folder_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'keep.txt').write_text('x')
            with self.assertRaises(SystemExit):
                common.prepare_output(temp)


if __name__ == '__main__':
    unittest.main()
