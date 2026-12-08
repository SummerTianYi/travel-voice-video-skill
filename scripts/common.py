"""Shared helpers: project config, ffmpeg access, text normalisation."""
import copy
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

DEFAULTS = {
    'video': {'width': 1080, 'height': 1920, 'fps': 30, 'tail': 0.3},
    'voice': {
        'voice_id': 'multi_female_mizai_v3_uranus_bigtts',
        'speed': 1.0, 'volume': 1.0, 'pitch': 0, 'sample_rate': 24000,
        'silence_duration': 150, 'pronunciations': [], 'uniform_pace': True,
        'instructions': ['用平稳清晰的中文旅游解说语气，亲切自然。从第一个字到最后一个字保持同一语速，每个短句节奏一致，不加快、不放慢、不拖长尾音。'],
        'target_cps': 5.4,     # one speed for every video; None keeps each take's own median
    },
    # size / margins are pixels on a 1080-wide canvas and scale with video.width.
    'caption': {'font_file': None, 'size': 68, 'center_y': 0.68, 'max_chars': 13, 'outline': 4, 'shadow': 2},
    # Above the 3:4 picture window, so the notice sits on the backdrop rather than on the picture.
    'watermark': {'lines': [], 'font_file': None, 'size': 32, 'center_y': 0.08},
    'audio': {'music': None, 'music_start': 0.0, 'music_below_voice_db': 18, 'duck': True,
              'target_lufs': -14.0, 'true_peak': -1.5},
    # Clips cut quickly; photos stay longer so their slow movement can be seen.
    'pace': {'min_shot': 1.0, 'max_shot': 2.5, 'min_photo': 2.5, 'max_photo': 3.5,
             'min_total': 26, 'max_total': 40},
    'materials': None,
}

CLAIM_WORDS = ('最好', '最佳', '最低价', '第一', '唯一', '顶级', '国家级', '首选', '绝对', '100%')
PROMISE_WORDS = ('强制购物', '隐形消费', '划算', '保证', '全包', '纯玩', '星级')
UNFILLED = ('待补', '待填', '示例', '以旅行社提供为准', 'XX')
# word -> same-sounding characters to synthesise instead, or "(pin1)(yin1)" for the request dictionary
LEXICON = Path(__file__).resolve().parent.parent / 'references' / 'pronunciations.json'
TRICKY = '姥蚌铅歙黟漯泌莘涡筠枞荥浒圩峒垌埔'   # rare or many-reading characters seen in place names
CLAUSE_BREAKS = r'[，。！？；、,.!?;…：:]'
PHOTO_TYPES = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tif', '.tiff', '.heic', '.heif'}  # gif is a clip
STOPS = '。？！?!.'
PAUSE_COMMA, PAUSE_STOP = 0.15, 0.32    # pause after ， 、 ； / after 。？！
CONFIG = Path.home() / '.travel-voice-video.json'   # this machine's tool paths; never in the repository


def fail(message):
    raise SystemExit(f'错误: {message}')


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def merge(base, extra):
    result = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = value
    return result


def settings():
    """ffmpeg_dir, python, whisper_model, device, font_file, music, env_file, library of this machine."""
    path = Path(os.environ.get('TRAVEL_VIDEO_CONFIG') or CONFIG)
    return read_json(path) if path.is_file() else {}


def load_project(path):
    """Read project.json, apply defaults and resolve relative paths against its folder."""
    path = Path(path).resolve()
    raw = read_json(path)
    project = merge(DEFAULTS, raw)
    root = path.parent
    local = settings()
    for section, key, name in (('caption', 'font_file', 'font_file'), ('audio', 'music', 'music')):
        if key not in raw.get(section, {}) and local.get(name):
            project[section][key] = local[name]
    segments = project.get('segments')
    if not segments:
        fail('project.json 缺少 segments')
    for index, segment in enumerate(segments, 1):
        if not norm(segment.get('text', '')):
            fail(f'第 {index} 段缺少 text')
        for shot in segment.get('shots', []):
            if not shot.get('src'):
                fail(f'第 {index} 段有镜头缺少 src')
            shot['src'] = str(resolve(root, shot['src']))
    for section, key in (('caption', 'font_file'), ('watermark', 'font_file'), ('audio', 'music')):
        if project[section][key]:
            project[section][key] = str(resolve(root, project[section][key]))
    if project['materials']:
        project['materials'] = str(resolve(root, project['materials']))
    video = project['video']
    if any(video[k] <= 0 or video[k] % 2 for k in ('width', 'height')) or video['fps'] <= 0:
        fail('画面宽高必须是正偶数，帧率必须大于 0')
    return project


def resolve(root, value):
    value = Path(value)
    return value if value.is_absolute() else (root / value).resolve()


def norm(text):
    """Comparable characters only: drop punctuation and whitespace."""
    return ''.join(c.lower() for c in text if c.isalnum())


def clause_spans(text):
    """(start, end, clause) of each punctuation-separated clause within the normalised text."""
    spans, offset = [], 0
    for clause in re.split(CLAUSE_BREAKS, text):
        size = len(norm(clause))
        if size:
            spans.append((offset, offset + size, clause.strip()))
            offset += size
    return spans


def is_photo(path):
    return Path(path).suffix.lower() in PHOTO_TYPES


def shot_limits(pace, source):
    """(shortest, longest) seconds for a shot of this kind."""
    return (pace['min_photo'], pace['max_photo']) if is_photo(source) else (pace['min_shot'], pace['max_shot'])


def display_size(stream):
    """(width, height) as shown: phone clips are often stored sideways with a rotation flag."""
    turned = next((d['rotation'] for d in stream.get('side_data_list', []) if 'rotation' in d),
                  stream.get('tags', {}).get('rotate', 0))
    width, height = stream['width'], stream['height']
    return (height, width) if int(float(turned)) % 180 else (width, height)


def lexicon():
    words = read_json(LEXICON)
    for word, reading in words.items():
        if not reading.startswith('(') and len(reading) != len(word):
            fail(f'读音表“{word}”的替换字数必须相同，否则字幕时间会错位')
    return words


def spoken(segment):
    """Text sent to the voice; captions keep segment['text']."""
    text = segment.get('speak') or segment['text']
    for word, reading in lexicon().items():
        if not reading.startswith('('):
            text = text.replace(word, reading)
    return text


def script_text(project):
    parts = []
    for segment in project['segments']:
        text = spoken(segment).strip()
        parts.append(text if text[-1] in '，。！？；、,.!?;' else text + '。')
    return ''.join(parts)


def claim_warnings(project):
    text = ''.join(s['text'] for s in project['segments'])
    warnings = [f'文案含绝对化用语“{w}”，广告发布前需改写或核实' for w in CLAIM_WORDS if w in text]
    found = [w for w in PROMISE_WORDS if w in text]
    if found:
        warnings.append(f'文案含服务承诺（{"、".join(found)}），需有旅行社可兑现的依据')
    if not project['watermark']['lines']:
        warnings.append('未配置顶部资质标注（watermark.lines）')
    elif any(w in line for line in project['watermark']['lines'] for w in UNFILLED):
        warnings.append('顶部资质标注还是占位文字，换成旅行社全称和许可证号')
    if 'placeholder' in Path(project['audio']['music'] or '').name:
        warnings.append('配乐是占位音乐，发布前换成可商用的曲子')
    unread = script_text(project)
    for word in lexicon():
        unread = unread.replace(word, '')
    tricky = sorted({c for c in unread if c in TRICKY})
    if tricky:
        warnings.append(f'“{"、".join(tricky)}”容易读错：配音前查准读法，记进 references/pronunciations.json')
    return warnings


def tool(name, ffmpeg_dir=None):
    ffmpeg_dir = ffmpeg_dir or os.environ.get('FFMPEG_DIR') or settings().get('ffmpeg_dir')
    if ffmpeg_dir:
        for candidate in (Path(ffmpeg_dir) / name, Path(ffmpeg_dir) / f'{name}.exe'):
            if candidate.is_file():
                return str(candidate.resolve())
        fail(f'{ffmpeg_dir} 中没有 {name}')
    found = shutil.which(name)
    if not found:
        fail(f'找不到 {name}，请安装 FFmpeg、设置 FFMPEG_DIR 或传 --ffmpeg-dir')
    return found


class FFmpeg:
    def __init__(self, directory=None):
        self.ffmpeg = tool('ffmpeg', directory)
        self.ffprobe = tool('ffprobe', directory)

    def run(self, *args, cwd=None, level='error'):
        command = [self.ffmpeg, '-hide_banner', '-nostdin', '-loglevel', level, '-y', *map(str, args)]
        done = subprocess.run(command, cwd=cwd, capture_output=True)
        log = done.stderr.decode('utf-8', 'replace')
        if done.returncode:
            fail(f'FFmpeg 执行失败:\n{log[-2000:]}')
        return log

    def probe(self, path):
        command = [self.ffprobe, '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)]
        done = subprocess.run(command, capture_output=True)
        if done.returncode:
            fail(f'无法读取媒体文件 {path}: {done.stderr.decode("utf-8", "replace")[-500:]}')
        return json.loads(done.stdout.decode('utf-8', 'replace'))

    def duration(self, path):
        return float(self.probe(path)['format']['duration'])


def prepare_output(folder, overwrite=False):
    folder = Path(folder).resolve()
    if folder.exists() and any(folder.iterdir()) and not overwrite:
        fail(f'输出目录非空: {folder}（换一个目录，或确认后加 --overwrite）')
    folder.mkdir(parents=True, exist_ok=True)
    return folder
