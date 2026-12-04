import base64
import json
import sys
import tempfile
import unittest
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


class SafetyTests(unittest.TestCase):
    def test_output_folder_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'keep.txt').write_text('x')
            with self.assertRaises(SystemExit):
                common.prepare_output(temp)


if __name__ == '__main__':
    unittest.main()
