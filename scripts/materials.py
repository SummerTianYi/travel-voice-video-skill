"""Material register: what each picture or clip really shows, and whether the script matches it.

    materials.py --dir ASSETS --out materials.json     # list files and make contact sheets

Then look at every file and fill in usable / shows / reason. render.py refuses to build a video
whose narration is not backed by a registered, usable picture.
"""
import argparse
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont, ImageOps

from common import PHOTO_TYPES as PHOTOS
from common import FFmpeg, clause_spans, display_size, fail, is_photo, norm, read_json, write_json

CLIPS = {'.mp4', '.mov', '.m4v', '.mkv', '.webm', '.avi', '.gif'}
SHEET_COLUMNS, SHEET_ROWS, CELL, LABEL = 4, 4, 420, 34
LONG_CLIP = 8.0  # longer clips usually show several things and must be registered part by part


def files_in(folder):
    return sorted(p for p in Path(folder).rglob('*') if p.suffix.lower() in PHOTOS | CLIPS and p.is_file())


def describe(path, ff):
    """Size of one file, plus length for clips, and a thumbnail source."""
    if path.suffix.lower() in PHOTOS:
        if path.suffix.lower() in ('.heic', '.heif'):
            from pillow_heif import register_heif_opener
            register_heif_opener()
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source).convert('RGB')
        return {'width': image.width, 'height': image.height}, [image]
    info = ff().probe(path)
    stream = next((s for s in info['streams'] if s['codec_type'] == 'video'), None)
    if not stream:
        fail(f'没有画面: {path}')
    seconds = float(stream.get('duration') or info['format']['duration'])
    frames = []
    with TemporaryDirectory() as temp:
        for number, share in enumerate((0.15, 0.5, 0.85)):
            frame = Path(temp) / f'{number}.png'
            ff().run('-ss', f'{seconds * share:.2f}', '-i', path, '-frames:v', 1, frame)
            if frame.is_file():
                with Image.open(frame) as source:
                    frames.append(source.convert('RGB'))
    width, height = display_size(stream)
    return {'width': width, 'height': height, 'seconds': round(seconds, 2)}, frames


def contact_sheets(cells, out, font_path=None):
    """Whole pictures (never cropped) with their numbers, so the agent can look through them."""
    font = ImageFont.truetype(str(font_path), 22) if font_path else ImageFont.load_default(22)
    per_sheet, made = SHEET_COLUMNS * SHEET_ROWS, []
    for start in range(0, len(cells), per_sheet):
        page = cells[start:start + per_sheet]
        rows = math.ceil(len(page) / SHEET_COLUMNS)
        sheet = Image.new('RGB', (SHEET_COLUMNS * CELL, rows * (CELL + LABEL)), (24, 24, 24))
        draw = ImageDraw.Draw(sheet)
        for index, (label, images) in enumerate(page):
            x, y = index % SHEET_COLUMNS * CELL, index // SHEET_COLUMNS * (CELL + LABEL)
            for number, image in enumerate(images):
                thumb = ImageOps.contain(image, (CELL, CELL // len(images)), Image.Resampling.LANCZOS)
                sheet.paste(thumb, (x + (CELL - thumb.width) // 2, y + number * (CELL // len(images))))
            draw.text((x + 6, y + CELL + 5), label, font=font, fill=(255, 220, 90))
        target = out.with_name(f'{out.stem}_{start // per_sheet + 1}.jpg')
        sheet.save(target, quality=90)
        made.append(target)
    return made


def timeline_sheet(path, seconds, target, ff, font_path=None):
    """Frames of one clip with their times, to decide which stretch shows what."""
    font = ImageFont.truetype(str(font_path), 20) if font_path else ImageFont.load_default(20)
    step = max(1.0, seconds / 40)
    with TemporaryDirectory() as temp:
        ff.run('-i', path, '-vf', f'fps=1/{step},scale=320:320:force_original_aspect_ratio=decrease',
               Path(temp) / '%03d.png')
        frames = [Image.open(p).convert('RGB') for p in sorted(Path(temp).glob('*.png'))]
        if not frames:
            return None
        width, height = frames[0].size
        sheet = Image.new('RGB', (5 * width, math.ceil(len(frames) / 5) * height), (24, 24, 24))
        draw = ImageDraw.Draw(sheet)
        for number, frame in enumerate(frames):
            x, y = number % 5 * width, number // 5 * height
            sheet.paste(frame, (x, y))
            draw.rectangle((x, y, x + 70, y + 26), fill=(0, 0, 0))
            draw.text((x + 4, y + 2), f'{number * step:.1f}s', font=font, fill=(255, 220, 90))
        sheet.save(target, quality=90)
    return target


def scan(folder, out, ffmpeg_dir=None, font_path=None):
    """Write or refresh the register; earlier judgements are kept."""
    folder, out = Path(folder).resolve(), Path(out).resolve()
    if not folder.is_dir():
        fail(f'素材目录不存在: {folder}')
    known = {}
    if out.is_file():
        old = read_json(out)
        known = {str((out.parent / old['folder'] / item['file']).resolve()): item for item in old['items']}
    tool = []

    def ff():
        if not tool:
            tool.append(FFmpeg(ffmpeg_dir))
        return tool[0]

    items, cells, timelines = [], [], []
    out.parent.mkdir(parents=True, exist_ok=True)
    for path in files_in(folder):
        if path.parent == out.parent and path.name.startswith(out.stem + '_'):
            continue  # our own contact sheets
        facts, images = describe(path, ff)
        previous = known.get(str(path.resolve()), {})
        item = {'file': path.relative_to(folder).as_posix(), **facts,
                'usable': previous.get('usable'), 'shows': previous.get('shows', []),
                'reason': previous.get('reason', '')}
        if previous.get('parts'):
            item['parts'] = previous['parts']
        items.append(item)
        cells.append((f"{len(items)}  {facts['width']}x{facts['height']}  {path.name}"[:34], images))
        if 'seconds' in facts:
            target = out.with_name(f'{out.stem}_clip{len(items)}.jpg')
            if timeline_sheet(path, facts['seconds'], target, ff(), font_path):
                timelines.append(target)
    if not items:
        fail(f'目录里没有图片或视频: {folder}')
    try:
        relative = Path(folder).relative_to(out.parent).as_posix()
    except ValueError:
        relative = folder.as_posix()
    write_json(out, {'folder': relative or '.', 'items': items})
    return items, contact_sheets(cells, out, font_path) + timelines


def load(path):
    """{resolved source path: register entry}"""
    path = Path(path).resolve()
    if not path.is_file():
        fail(f'素材登记不存在: {path}（先运行 materials.py --dir 素材目录 --out materials.json）')
    data = read_json(path)
    root = path.parent / data.get('folder', '.')
    return {(root / item['file']).resolve(): item for item in data['items']}


def shown_in(entry, shot):
    """Tags visible during this shot; clips may be registered part by part."""
    parts = entry.get('parts')
    if not parts:
        if entry.get('seconds', 0) > LONG_CLIP:
            return [], f'超过 {LONG_CLIP:.0f} 秒，要看时间轴总览后用 parts 分段登记'
        return entry.get('shows', []), None
    begin = shot.get('in', 0.0)
    end = begin + shot['frames'] / shot['fps'] if 'frames' in shot else begin
    for part in parts:
        if part['from'] - 0.05 <= begin and end <= part['to'] + 0.05:
            return part.get('shows', []), None
    return [], f'取用的 {begin:.1f}–{end:.1f} 秒不在任何一个已登记的片段内'


def spare_footage(register, shots):
    """Registered stretches of usable clips that no shot has taken: (path, entry, begin, end, tags)."""
    spare = []
    for path, entry in register.items():
        if entry.get('usable') is not True or is_photo(path):
            continue
        parts = entry.get('parts')
        if not parts:
            if not 0 < entry.get('seconds', 0) <= LONG_CLIP:
                continue
            parts = [{'from': 0, 'to': entry['seconds'], 'shows': entry.get('shows', [])}]
        taken = sorted((s.get('in', 0.0), s.get('in', 0.0) + s['frames'] / s['fps'])
                       for s in shots if Path(s['src']).resolve() == path)
        for part in parts:
            clock = part['from']
            for begin, end in taken + [(part['to'], part['to'])]:
                gap = min(begin, part['to']) - clock
                if gap > 0:
                    spare.append((path, entry, clock, clock + gap, part.get('shows', [])))
                clock = max(clock, end)
    return spare


def verify(project, shots, register):
    """Every shot uses usable material and every clause has a picture that shows what it says."""
    errors = []
    segments = project['segments']
    for index, segment in enumerate(segments):
        label = f'第 {index + 1} 段'
        general = bool(segment.get('general'))
        if general and index not in (0, len(segments) - 1):
            errors.append(f'{label}：只有开场和结尾可以标 general，中间每句都要有对应画面')
            general = False
        text = norm(segment['text'])
        covered = []
        for shot in (s for s in shots if s['segment'] == index):
            name = Path(shot['src']).name
            entry = register.get(Path(shot['src']).resolve())
            if entry is None:
                errors.append(f'{label}：{name} 没有登记')
                continue
            if entry.get('usable') is not True:
                why = entry.get('reason') or ('还没有查看' if entry.get('usable') is None else '已标记不可用')
                errors.append(f'{label}：{name} 不能用（{why}）')
                continue
            tags, problem = shown_in(entry, shot)
            if problem:
                errors.append(f'{label}：{name} {problem}')
                continue
            if not tags:
                errors.append(f'{label}：{name} 没有填写画面内容 shows')
                continue
            says = norm(shot.get('says', ''))
            if not says:
                if not general:
                    errors.append(f'{label}：{name} 缺少 says（这个画面对应哪几个字）')
                continue
            if says not in text:
                errors.append(f'{label}：says “{shot["says"]}”不在本段文案里')
                continue
            if not any(norm(tag) and norm(tag) in says for tag in tags):
                errors.append(f'{label}：“{shot["says"]}”与 {name} 的画面（{"、".join(tags)}）对不上')
                continue
            start = text.find(says)
            while start >= 0:
                covered.append((start, start + len(says)))
                start = text.find(says, start + 1)
        if not general:
            for begin, end, clause in clause_spans(segment['text']):
                if not any(a < end and b > begin for a, b in covered):
                    errors.append(f'{label}：“{clause}”没有对应画面，补素材或删掉这句')
    return errors


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--dir', type=Path, required=True, help='素材目录')
    p.add_argument('--out', type=Path, required=True, help='materials.json')
    p.add_argument('--font', type=Path, help='缩略图标注用的中文字体')
    p.add_argument('--ffmpeg-dir')
    args = p.parse_args(argv)
    items, sheets = scan(args.dir, args.out, args.ffmpeg_dir, args.font)
    unseen = sum(1 for item in items if item['usable'] is None)
    print(json.dumps({'files': len(items), 'to_review': unseen, 'register': str(args.out.resolve()),
                      'sheets': [str(s) for s in sheets]}, ensure_ascii=False))


if __name__ == '__main__':
    main()
