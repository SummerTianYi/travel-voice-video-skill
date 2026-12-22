import base64
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

os.environ['TRAVEL_VIDEO_CONFIG'] = os.devnull + '.missing'   # tests ignore this machine's settings
import check  # noqa: E402
import common  # noqa: E402
import materials  # noqa: E402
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

    def sent_headers(self, key):
        """Headers of the request that would go out; the opener never touches the network."""
        seen = {}

        class Opener:
            def open(self, request, timeout):
                seen.update({name.lower(): value for name, value in request.header_items()})
                raise OSError('offline')

        with mock.patch.object(speak.urllib.request, 'build_opener', lambda *handlers: Opener()):
            speak.call('https://example.invalid/', {'text': '看海'}, key, False)
        return seen

    def test_key_is_sent_when_we_hold_it(self):
        self.assertEqual(self.sent_headers('secret')['x-api-key'], 'secret')

    def test_key_held_by_the_proxy_is_not_sent_by_us(self):
        self.assertNotIn('x-api-key', self.sent_headers(speak.INJECTED))

    def test_proxy_key_cannot_go_direct(self):
        with mock.patch.dict(os.environ, {'VOLCENGINE_API_KEY': speak.INJECTED}), \
                mock.patch.object(speak, 'call', lambda *a: self.fail('sent without the proxy')), \
                tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(SystemExit):
                speak.synthesize(project([{'text': '看海'}]), Path(temp) / 'voice', direct=True)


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


class ReadingTests(unittest.TestCase):
    def project(self, text):
        from common import DEFAULTS, merge
        return merge(DEFAULTS, {'segments': [{'text': text}]})

    def test_known_words_are_respelled_for_the_voice_only(self):
        import speak
        project = self.project('上太姥山看云海')
        _, body = speak.build_request(project)
        self.assertIn('太母山', body['text'])
        self.assertEqual(project['segments'][0]['text'], '上太姥山看云海')

    def test_pinyin_entries_go_to_the_dictionary(self):
        import speak
        _, body = speak.build_request(self.project('住在那琴半岛'))
        self.assertEqual(body['pronunciation_dictionary']['tone'], ['那琴/(na4)(qin2)'])

    def test_unlisted_tricky_character_is_flagged(self):
        from common import claim_warnings
        self.assertTrue(any('歙' in w for w in claim_warnings(self.project('走进歙县古城'))))
        self.assertFalse(any('容易读错' in w for w in claim_warnings(self.project('上太姥山看云海'))))


class PanTests(unittest.TestCase):
    def plan(self, size, seconds=2.5, box=(2160, 2880), **shot):
        import render
        return render.pan_plan(shot, size, box, seconds)

    def test_landscape_moves_left_to_right_only(self):
        scaled, start, end, moving = self.plan((1280, 853))
        self.assertTrue(moving)
        self.assertGreater(end[0], start[0])
        self.assertEqual(end[1], start[1])
        self.assertGreaterEqual(scaled[0] - 2160, end[0])

    def test_portrait_moves_top_to_bottom_only(self):
        _, start, end, moving = self.plan((800, 1200), box=(2160, 2160))
        self.assertTrue(moving)
        self.assertGreater(end[1], start[1])
        self.assertEqual(end[0], start[0])

    def test_speed_is_capped_and_follows_focus(self):
        import render
        _, start, end, _ = self.plan((4000, 1000), seconds=2, focus=[1.0, 0.5])
        self.assertEqual(end[0] - start[0], round(2160 * render.PAN_SPEED * 2))
        self.assertEqual(end[0], 4000 * 2880 // 1000 - 2160)

    def test_same_shape_as_window_still_has_room(self):
        _, start, end, moving = self.plan((900, 1200))
        self.assertTrue(moving)
        self.assertGreater(end[1], start[1])

    def test_reverse_runs_the_same_path_backwards(self):
        for size, box in (((1280, 853), (2160, 2880)), ((800, 1200), (2160, 2160))):
            _, start, end, _ = self.plan(size, box=box)
            _, back_start, back_end, _ = self.plan(size, box=box, direction='reverse')
            self.assertEqual((back_start, back_end), (end, start))

    def test_directions_vary_repeatably(self):
        import render
        def ways(**extra):
            shots = [dict({'src': f'{i}.jpg'}, **extra) for i in range(30)]
            render.choose_directions(shots)
            return [s.get('direction') for s in shots]
        chosen = ways()
        self.assertEqual(chosen, ways())
        self.assertEqual(set(chosen), {'forward', 'reverse'})
        self.assertFalse(any(len(set(chosen[i:i + 3])) == 1 for i in range(28)))
        self.assertEqual(set(ways(direction='forward')), {'forward'})
        self.assertEqual(set(ways(motion='still')), {None})

    def test_still_on_request(self):
        for shot in ({'motion': 'still'}, {'zoom': 'none'}):
            _, start, end, moving = self.plan((1280, 853), **shot)
            self.assertFalse(moving)
            self.assertEqual(start, end)

    @unittest.skipUnless(shutil.which('ffmpeg') or os.environ.get('FFMPEG_DIR'), 'ffmpeg not available')
    def test_rendered_photo_travels_without_zooming(self):
        import render
        from PIL import Image, ImageDraw
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            picture = Image.new('RGB', (1600, 600), (0, 0, 0))
            ImageDraw.Draw(picture).rectangle((700, 0, 899, 599), fill=(255, 255, 255))
            picture.save(temp / 'bar.png')
            ff = common.FFmpeg()
            video = {'width': 108, 'height': 192, 'fps': 10}
            render.render_shot(ff, {'src': str(temp / 'bar.png'), 'frames': 20}, video, temp / 'shot.mp4', temp)
            bars = []
            for number in (0, 19):
                ff.run('-i', temp / 'shot.mp4', '-vf', f'select=eq(n\\,{number})', '-frames:v', 1, temp / f'{number}.png')
                with Image.open(temp / f'{number}.png') as frame:
                    row = [x for x in range(108) if frame.convert('L').getpixel((x, 86)) > 128]
                bars.append((row[0], len(row)))
            self.assertLess(bars[1][0], bars[0][0])                # window moved right
            self.assertAlmostEqual(bars[0][1], bars[1][1], delta=2)  # same size: no zoom


class MatchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / 'match'
        self.register = {
            (self.root / 'tower.jpg').resolve(): {'usable': True, 'shows': ['广州塔']},
            (self.root / 'beach.jpg').resolve(): {'usable': True, 'shows': ['海边', '沙滩']},
            (self.root / 'stock.jpg').resolve(): {'usable': False, 'shows': ['火锅'], 'reason': '图库水印'},
        }

    def shot(self, name, says=None, segment=0, **extra):
        shot = dict(src=str(self.root / name), segment=segment, **extra)
        if says:
            shot['says'] = says
        return shot

    def verify(self, texts, shots, general=()):
        data = project([{'text': t, 'general': i in general} for i, t in enumerate(texts)])
        return materials.verify(data, shots, self.register)

    def test_matching_script_passes(self):
        shots = [self.shot('tower.jpg', '广州塔'), self.shot('beach.jpg', '沙滩')]
        self.assertEqual(self.verify(['夜里看广州塔，白天走沙滩。'], shots), [])

    def test_clause_without_picture_is_rejected(self):
        errors = self.verify(['夜里看广州塔，再去中山逛逛。'], [self.shot('tower.jpg', '广州塔')])
        self.assertEqual(len(errors), 1)
        self.assertIn('再去中山逛逛', errors[0])

    def test_wrong_picture_and_unusable_picture_are_rejected(self):
        self.assertIn('对不上', self.verify(['夜里看广州塔'], [self.shot('beach.jpg', '广州塔')])[0])
        self.assertIn('图库水印', self.verify(['来一锅牛肉火锅'], [self.shot('stock.jpg', '火锅')])[0])
        self.assertIn('没有登记', self.verify(['看广州塔'], [self.shot('other.jpg', '广州塔')])[0])

    def test_only_opening_and_closing_may_be_general(self):
        shots = [self.shot('beach.jpg', segment=i) for i in range(3)]
        self.assertEqual(self.verify(['出发吧', '看看沙滩', '欢迎咨询'],
                                     [shots[0], self.shot('beach.jpg', '沙滩', 1), shots[2]], general=(0, 2)), [])
        errors = self.verify(['出发吧', '再去中山', '欢迎咨询'], shots, general=(0, 1, 2))
        self.assertTrue(any('只有开场和结尾' in e for e in errors))
        self.assertTrue(any('再去中山' in e for e in errors))

    def test_clip_parts_must_contain_the_used_range(self):
        self.register[(self.root / 'hotel.mp4').resolve()] = {
            'usable': True, 'parts': [{'from': 0, 'to': 5, 'shows': ['泳池']}, {'from': 5, 'to': 12, 'shows': ['客房']}]}
        good = self.shot('hotel.mp4', '泳池', frames=60, fps=30, **{'in': 1.0})
        self.assertEqual(self.verify(['楼下有泳池'], [good]), [])
        self.assertIn('不在任何一个已登记的片段内', self.verify(['楼下有泳池'], [dict(good, **{'in': 4.0})])[0])
        self.assertIn('对不上', self.verify(['楼下有泳池'], [dict(good, **{'in': 6.0})])[0])

    def test_project_without_register_is_refused(self):
        import render
        with self.assertRaises(SystemExit):
            render.check_materials(project([{'text': '看海'}]), [])

    def test_rescan_keeps_judgements(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            (temp / 'assets').mkdir()
            Image.new('RGB', (64, 48)).save(temp / 'assets' / 'a.jpg')
            items, sheets = materials.scan(temp / 'assets', temp / 'materials.json')
            self.assertIsNone(items[0]['usable'])
            self.assertTrue(sheets[0].is_file())
            data = common.read_json(temp / 'materials.json')
            data['items'][0].update(usable=True, shows=['沙滩'])
            common.write_json(temp / 'materials.json', data)
            Image.new('RGB', (64, 48)).save(temp / 'assets' / 'b.jpg')
            items, _ = materials.scan(temp / 'assets', temp / 'materials.json')
            self.assertEqual([(i['file'], i['usable']) for i in items], [('a.jpg', True), ('b.jpg', None)])
            register = materials.load(temp / 'materials.json')
            self.assertEqual(register[(temp / 'assets' / 'a.jpg').resolve()]['shows'], ['沙滩'])


class VideoFirstTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / 'first'
        self.photo = (self.root / 'terrace.jpg').resolve()
        self.clip = (self.root / 'room.mp4').resolve()
        self.register = {
            self.photo: {'usable': True, 'shows': ['露台'], 'width': 1600, 'height': 1200},
            self.clip: {'usable': True, 'width': 1280, 'height': 720, 'seconds': 30,
                        'parts': [{'from': 0, 'to': 10, 'shows': ['客房']}, {'from': 10, 'to': 20, 'shows': ['露台']}]},
        }

    def check(self, shots):
        import render
        return render.footage_instead(project([{'text': '看露台'}]), shots, self.register)

    def shot(self, path, says=None, begin=0.0, seconds=2.0):
        shot = {'src': str(path), 'frames': round(seconds * 30), 'fps': 30, 'segment': 0, 'in': begin}
        if says:
            shot['says'] = says
        return shot

    def test_photo_is_refused_when_footage_shows_the_same_thing(self):
        errors, _ = self.check([self.shot(self.photo, '露台', seconds=3)])
        self.assertIn('room.mp4 10.0–20.0', errors[0])

    def test_photo_is_allowed_once_the_footage_is_used_up(self):
        taken = self.shot(self.clip, '露台', begin=10.0, seconds=9.0)
        self.assertEqual(self.check([taken, self.shot(self.photo, '露台', seconds=3)]), ([], []))

    def test_related_footage_does_not_replace_a_specific_photo(self):
        self.register[self.photo]['shows'] = ['露台', '日落']
        self.assertEqual(self.check([self.shot(self.photo, '露台看日落')]), ([], []))

    def test_general_photo_only_gets_a_reminder(self):
        errors, warnings = self.check([self.shot(self.photo)])
        self.assertEqual((errors, len(warnings)), ([], 1))

    def test_long_clip_must_be_registered_in_parts(self):
        del self.register[self.clip]['parts']
        self.register[self.clip]['shows'] = ['客房']
        data = project([{'text': '看客房'}])
        self.assertIn('分段登记', materials.verify(data, [self.shot(self.clip, '客房')], self.register)[0])

    def test_sideways_clip_gets_a_window_and_upright_clip_fills(self):
        import render
        self.assertEqual(render.fit_mode({'src': 'a.mp4', 'size': (1280, 720)}), 'blur')
        self.assertEqual(render.fit_mode({'src': 'a.mp4', 'size': (1080, 1920)}), 'cover')
        self.assertEqual(common.display_size({'width': 1920, 'height': 1080,
                                              'side_data_list': [{'rotation': -90}]}), (1080, 1920))

    def test_share_counts_screen_time(self):
        import render
        self.assertEqual(render.video_share([self.shot(self.clip, seconds=3), self.shot(self.photo, seconds=1)]), 0.75)

    @unittest.skipUnless(shutil.which('ffmpeg') or os.environ.get('FFMPEG_DIR'), 'ffmpeg not available')
    def test_scan_makes_a_timed_sheet_for_each_clip(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            (temp / 'assets').mkdir()
            common.FFmpeg().run('-f', 'lavfi', '-i', 'testsrc=s=320x180:r=10:d=3', '-pix_fmt', 'yuv420p',
                                temp / 'assets' / 'a.mp4')
            items, sheets = materials.scan(temp / 'assets', temp / 'materials.json')
            self.assertEqual((items[0]['width'], items[0]['seconds']), (320, 3.0))
            self.assertIn('materials_clip1.jpg', [s.name for s in sheets])


class LengthTests(unittest.TestCase):
    def test_shot_starts_when_its_words_are_spoken(self):
        text = '深圳湾畔看天际线再到中英街走一走'
        data = project([{'text': text, 'shots': [{'src': 'a', 'says': '天际线'}, {'src': 'b', 'says': '中英街'}]}])
        plan = timeline.build(data, words(text), len(text) * 0.2)
        self.assertAlmostEqual(plan['shots'][1]['start'], text.index('中') * 0.2, delta=1 / 30)

    def test_shot_starts_with_the_clause_that_names_it(self):
        data = project([{'text': '傍晚逛逛老街，晚上尝现做的海鲜。',
                         'shots': [{'src': 'a', 'says': '老街'}, {'src': 'b', 'says': '海鲜'}]}])
        chars = common.norm(data['segments'][0]['text'])
        plan = timeline.build(data, words(chars), len(chars) * 0.2)
        self.assertAlmostEqual(plan['shots'][1]['start'], chars.index('晚上') * 0.2, delta=1 / 30)

    def test_picture_cannot_drift_from_its_words(self):
        text = '深圳湾畔看天际线再到中英街走一走'
        data = project([{'text': text, 'shots': [{'src': 'a', 'says': '深圳', 'duration': 3.0},
                                                 {'src': 'b', 'says': '天际线', 'at': '走一走'}]}])
        with self.assertRaises(SystemExit):
            timeline.build(data, words(text), len(text) * 0.2)

    def test_length_and_short_shots_fail_the_check(self):
        pace = common.DEFAULTS['pace']
        good = {'shots': [{'start': 0, 'end': 2.5}]}
        self.assertEqual(check.pace_errors(pace, good, 30), [])
        self.assertEqual(len(check.pace_errors(pace, good, 42)), 1)
        self.assertEqual(len(check.pace_errors(pace, {'shots': [{'start': 0, 'end': 0.5}]}, 20)), 2)
        brief = {'shots': [{'src': 'a.jpg', 'start': 0, 'end': 1.5}]}
        self.assertEqual(len(check.pace_errors(pace, brief, 30)), 1)  # fine for a clip, not for a photo
        self.assertEqual(check.pace_errors(pace, {'shots': [{'src': 'a.mp4', 'start': 0, 'end': 1.1}]}, 30), [])

    def test_placeholder_notice_is_flagged(self):
        data = project([{'text': '看海'}], watermark={'lines': ['许可证号：待补']})
        self.assertTrue(any('占位' in w for w in common.claim_warnings(data)))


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

    def test_late_sentence_opening_is_moved_to_the_voice(self):
        """Timestamps as returned for a real narration: five characters squeezed into 0.3 s, half a second late."""
        import pace
        ends = [30.917, 30.977, 31.007, 31.067, 31.127, 31.277, 31.487, 31.637, 31.977]
        words = list(zip('西班牙葡萄牙十二天', [30.842, *ends], ends))
        phrases = [{'text': '蛋挞。', 'chars': 2}, {'text': '西班牙葡萄牙十二天，', 'chars': 9}]
        before = [('蛋', 29.425, 29.585), ('挞。', 29.585, 29.745)]
        found = [{'phrases': [0], 'first': 2943, 'last': 2996}, {'phrases': [1], 'first': 3030, 'last': 3196}]
        fixed, moved = pace.fix_onsets(before + words, found, phrases)
        self.assertEqual(moved, [['西班牙葡萄牙十二天，', 0.54]])
        self.assertEqual(fixed[:2], before)
        self.assertAlmostEqual(fixed[2][1], 30.30)
        self.assertEqual(fixed[7:], words[5:])       # normally timed characters keep their times
        for (_, start, end), (_, following, _) in zip(fixed[2:7], fixed[3:8]):
            self.assertAlmostEqual(end - start, 0.165, places=2)
            self.assertAlmostEqual(end, following)

    def test_slightly_late_opening_moves_only_the_first_characters(self):
        import pace
        ends = [25.295, 25.445, 25.605, 25.765, 25.935, 26.005, 26.155, 26.345, 26.475, 26.605]
        words = list(zip('走饿了就来一锅西班牙', [25.150, *ends], ends))
        found = [{'phrases': [0], 'first': 2503, 'last': 2700}]
        fixed, _ = pace.fix_onsets(words, found, [{'text': '走饿了就来一锅西班牙，', 'chars': 10}])
        self.assertAlmostEqual(fixed[0][1], 25.03)
        self.assertEqual(fixed[4:], words[4:])

    def test_onsets_that_are_right_or_implausible_are_left_alone(self):
        import pace
        phrases = [{'text': '看海。', 'chars': 2}]
        found = [{'phrases': [0], 'first': 100, 'last': 200}]
        for start in (0.97, 1.04, 2.5):
            words = [('看', start, start + 0.2), ('海。', start + 0.2, start + 0.4)]
            self.assertEqual(pace.fix_onsets(words, found, phrases), (words, []))

    @unittest.skipUnless(shutil.which('ffmpeg') or os.environ.get('FFMPEG_DIR'), 'ffmpeg not available')
    def test_levelled_caption_starts_with_the_voice_despite_a_late_timestamp(self):
        import pace
        pcm, rate, moved, report = self.level([(0.1, 1.6), (2.2, 3.4), (4.0, 5.2)],
                                              [(0.1, 1.6), (2.7, 3.4), (4.0, 5.2)])
        self.assertEqual([text for text, _ in report['late_onsets_fixed']], ['一路都是美食。'])
        gaps = [g for g in pace.silences(pace.loudness(pcm, rate)) if g[0] > 10]
        self.assertAlmostEqual(moved[6][1], gaps[0][1] * pace.FRAME, delta=0.03)

    def level(self, voiced, stamps):
        """Narration with TTS-like rumble under it: `voiced` is where sound really is, `stamps` what TTS reports."""
        import pace
        rate, length = 24000, voiced[-1][1] + 0.2
        samples = []
        for i in range(int(rate * length)):
            t = i / rate
            value = 600 * math.sin(2 * math.pi * 50 * t)
            if any(a <= t < b for a, b in voiced):
                value += 6000 * math.sin(2 * math.pi * 300 * t)
            samples.append(int(value))
        data = project([{'text': '想去广东看看，一路都是美食。', 'shots': []},
                        {'text': '海边住上一晚。', 'shots': []}])
        chars = common.norm('想去广东看看一路都是美食海边住上一晚')
        timed = [(c, a + i % 6 * (b - a) / 6, a + (i % 6 + 1) * (b - a) / 6)
                 for i, c in enumerate(chars) for a, b in [stamps[i // 6]]]
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'voice.wav'
            pace.write_pcm(source, struct.pack(f'<{len(samples)}h', *samples), rate)
            return pace.level(common.FFmpeg(), source, timed, pace.phrases_of(data, timed))

    @unittest.skipUnless(shutil.which('ffmpeg') or os.environ.get('FFMPEG_DIR'), 'ffmpeg not available')
    def test_leveling_evens_rate_and_pauses_despite_rumble_and_early_timestamps(self):
        import pace
        voiced = [(0.1, 1.6), (2.2, 3.2), (3.8, 5.0)]
        pcm, rate, moved, report = self.level(voiced, [(0.1, 1.6), (2.2, 2.9), (3.8, 5.0)])
        self.assertEqual(report['still_uneven'], [])
        self.assertEqual(report['run_on'], [])
        # Judged by the audio (6 characters per second there), not by the early timestamp (8.6).
        self.assertLess(report['range_before'][1], 6.5)
        self.assertLess(report['range_after'][1] / report['range_after'][0], 1.1)
        gaps = [(b - a) * pace.FRAME for a, b in pace.silences(pace.loudness(pcm, rate)) if a > 10 and b - a > 8]
        for gap, wanted in zip(gaps, [pace.PAUSE_COMMA, pace.PAUSE_STOP]):
            self.assertAlmostEqual(gap, wanted, delta=0.04)
        self.assertTrue(all(a[1] <= b[1] for a, b in zip(moved, moved[1:])))
        self.assertLessEqual(moved[-1][2], len(pcm) / 2 / rate + 0.01)

    @unittest.skipUnless(shutil.which('ffmpeg') or os.environ.get('FFMPEG_DIR'), 'ffmpeg not available')
    def test_continuous_speech_is_never_cut(self):
        _, _, _, report = self.level([(0.1, 2.5), (3.1, 4.3)], [(0.1, 1.3), (1.3, 2.5), (3.1, 4.3)])
        self.assertEqual(report['run_on'], ['想去广东看看，一路都是美食。'])


class FitTests(unittest.TestCase):
    PACE = common.DEFAULTS['pace']

    def footage(self, **clips):
        import fit
        return fit.Footage({Path(name + '.mp4').resolve(): {'usable': True, 'seconds': 40, 'parts': [
            {'from': a, 'to': b, 'shows': [tag]} for a, b, tag in parts]} for name, parts in clips.items()})

    def test_start_point_is_chosen_among_stretches_showing_the_words(self):
        footage = self.footage(hotel=[(0, 5, '客房'), (7, 12, '泳池')])
        shot = {'src': 'hotel.mp4', 'says': '露天泳池'}
        self.assertIsNone(footage.place(shot, 2.0))
        self.assertEqual(shot['in'], 7)
        again = {'src': 'hotel.mp4', 'says': '露天泳池'}
        footage.place(again, 2.0)
        self.assertEqual(again['in'], 9)   # never the same seconds twice

    def test_the_rarer_thing_named_picks_the_stretch(self):
        footage = self.footage(hotel=[(0, 6, '客房'), (7, 11, '露台'), (12, 18, '客房')])
        shot = {'src': 'hotel.mp4', 'says': '客房带露台'}
        footage.place(shot, 1.5)
        self.assertEqual(shot['in'], 7)

    def test_a_start_on_the_boundary_belongs_to_the_later_stretch(self):
        footage = self.footage(bridge=[(0, 2, '大桥'), (2, 3.7, '大桥')])
        group = [{'src': 'bridge.mp4', 'in': 0.0, 'says': '大桥'}, {'src': 'bridge.mp4', 'in': 2.0, 'says': '大桥'}]
        self.assertEqual([round(hard, 2) for _, hard in footage.limits(group, self.PACE)], [2.0, 1.7])

    def test_a_start_that_would_run_past_the_stretch_is_moved_back(self):
        footage = self.footage(food=[(4, 6, '海鲜')])
        shot = {'src': 'food.mp4', 'in': 5.5, 'says': '海鲜'}
        self.assertIsNone(footage.place(shot, 1.5))
        self.assertEqual(shot['in'], 4.5)
        self.assertIn('没有剩下', footage.place({'src': 'food.mp4', 'says': '海鲜'}, 1.5))

    def test_time_goes_to_the_shot_that_has_footage_for_it(self):
        import fit
        self.assertEqual(fit.share([1, 1], [(1.2, 1.2), (2.5, 8)], 3.2), [1.2, 2.0])

    def test_second_shot_of_the_same_words_is_dropped_when_too_short(self):
        import fit
        group = [{'src': 'a.mp4', 'says': '海鲜'}, {'src': 'b.mp4', 'says': '海鲜'}]
        self.assertEqual(len(fit.trim(group, 1.4, self.PACE)[0]), 1)
        self.assertEqual(len(fit.trim(group, 2.4, self.PACE)[0]), 2)

    def test_every_shortage_is_reported_at_once(self):
        footage = self.footage(a=[(0, 0.5, '大海')], b=[(0, 0.5, '客房')])
        data = project([{'text': '清晨去看一看大海。', 'shots': [{'src': 'a.mp4', 'says': '大海'}]},
                        {'text': '晚上住进海景客房。', 'shots': [{'src': 'b.mp4', 'says': '客房'}]}])
        words, length = timeline.estimate_words(data)
        with self.assertRaises(SystemExit) as caught:
            timeline.build(data, words, length, footage)
        self.assertIn('第 1 段', str(caught.exception))
        self.assertIn('第 2 段', str(caught.exception))

    def test_preview_timing_follows_the_levelled_pace(self):
        data = project([{'text': '一二三四五，六七八九十。', 'shots': []}])
        _, length = timeline.estimate_words(data, cps=5)
        self.assertAlmostEqual(length, 0.05 + 2.0 + common.PAUSE_COMMA + common.PAUSE_STOP)


class MemoryTests(unittest.TestCase):
    def register(self, folder, items):
        path = folder / 'materials.json'
        common.write_json(path, {'folder': '.', 'items': items})
        return path

    def test_notes_are_recorded_and_remembered_by_content(self):
        import materials
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            path = self.register(temp, [{'file': 'a.jpg', 'id': 'A', 'usable': None, 'shows': []},
                                        {'file': 'b.mp4', 'id': 'B', 'usable': None, 'shows': [], 'seconds': 12.0},
                                        {'file': 'c.jpg', 'id': 'C', 'usable': None, 'shows': []}])
            materials.apply('1 ok 广州塔，夜景\n2 ok 0-5:泳池; 7-11.8:客房,露台\n3 no 图库水印', path, temp / 'lib.json')
            items = common.read_json(path)['items']
            self.assertEqual(items[0]['shows'], ['广州塔', '夜景'])
            self.assertEqual(items[1]['parts'][1], {'from': 7.0, 'to': 11.8, 'shows': ['客房', '露台']})
            self.assertEqual((items[2]['usable'], items[2]['reason']), (False, '图库水印'))
            self.assertEqual(sorted(common.read_json(temp / 'lib.json')), ['A', 'B', 'C'])

    def test_one_bad_line_writes_nothing(self):
        import materials
        with tempfile.TemporaryDirectory() as temp:
            path = self.register(Path(temp), [{'file': 'b.mp4', 'usable': None, 'shows': [], 'seconds': 12.0}])
            before = path.read_text(encoding='utf-8')
            for line in ('1 ok 泳池', '1 ok 0-20:泳池', '2 ok 大海', '1 no'):
                with self.assertRaises(SystemExit):
                    materials.apply(line, path)
            self.assertEqual(path.read_text(encoding='utf-8'), before)

    def test_versions_never_overwrite_and_paced_audio_is_not_a_take(self):
        import make
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            for name, extra in (('voice_v1', {}), ('voice_v3', {'pace': {}})):
                (temp / name).mkdir()
                (temp / name / 'voice.wav').write_bytes(b'')
                common.write_json(temp / name / 'voice.json', dict(fingerprint='x', **extra))
            self.assertEqual(make.find_take(temp, 'x').name, 'voice_v1')
            self.assertIsNone(make.find_take(temp, 'y'))
            self.assertEqual(make.next_folder(temp, 'voice_v').name, 'voice_v4')
            self.assertEqual(make.next_folder(temp, 'out_v').name, 'out_v1')


    @unittest.skipUnless(shutil.which('ffmpeg') or os.environ.get('FFMPEG_DIR'), 'ffmpeg not available')
    def test_letterboxed_footage_is_pointed_out(self):
        import materials
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            ff = common.FFmpeg()
            ff.run('-f', 'lavfi', '-i', 'color=c=white:s=320x180:d=1', '-vf', 'pad=320:240:0:30', temp / 'boxed.mp4')
            ff.run('-f', 'lavfi', '-i', 'color=c=white:s=320x240:d=1', temp / 'full.mp4')
            data = {'folder': '.', 'items': [{'file': name, 'usable': True, 'seconds': 1.0}
                                             for name in ('boxed.mp4', 'full.mp4')]}
            found = materials.letterboxed(data, temp / 'materials.json', [1, 2])
            self.assertEqual(len(found), 1)
            self.assertIn('1 的 0-1 秒有黑边', found[0])


class SafetyTests(unittest.TestCase):
    def test_output_folder_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'keep.txt').write_text('x')
            with self.assertRaises(SystemExit):
                common.prepare_output(temp)


if __name__ == '__main__':
    unittest.main()
