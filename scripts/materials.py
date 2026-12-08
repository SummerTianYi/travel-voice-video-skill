"""Material register: what each picture or clip really shows, and whether the script matches it.

    materials.py --dir ASSETS --out materials.json      # list files, make review sheets
    materials.py --apply notes.txt --out materials.json # record what was seen

notes.txt has one line per file, using the numbers on the sheets:
    3 ok 广州塔,夜景            usable, and what is visible
    4 no 图库水印               unusable, and why
    11 ok 0-5:泳池; 7-11.8:客房  clips: only the good stretches, each with what it shows
Judgements are remembered by file content, so the same picture is never reviewed twice.
render.py refuses to build a video whose narration is not backed by a registered, usable picture.
"""
import argparse
import hashlib
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont, ImageOps

from common import PHOTO_TYPES as PHOTOS
from common import FFmpeg, clause_spans, display_size, fail, is_photo, norm, read_json, settings, write_json

CLIPS = {'.mp4', '.mov', '.m4v', '.mkv', '.webm', '.avi', '.gif'}
SHEET_COLUMNS, SHEET_ROWS, CELL, PICTURE, CROP, LABEL = 3, 3, 520, 360, 90, 30
# Where watermarks usually hide: bottom corners, top right, centre.
CROPS = ((0, 0.82, 0.4, 1), (0.6, 0.82, 1, 1), (0.6, 0, 1, 0.18), (0.3, 0.41, 0.7, 0.59))
JUDGED = ('usable', 'shows', 'reason', 'parts')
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
    """Whole pictures (never cropped) plus enlarged, contrast-boosted spots where watermarks hide."""
    font = ImageFont.truetype(str(font_path), 20) if font_path else ImageFont.load_default(20)
    per_sheet, made = SHEET_COLUMNS * SHEET_ROWS, []
    tall = PICTURE + 2 * CROP + LABEL
    for start in range(0, len(cells), per_sheet):
        page = cells[start:start + per_sheet]
        rows = math.ceil(len(page) / SHEET_COLUMNS)
        sheet = Image.new('RGB', (SHEET_COLUMNS * CELL, rows * tall), (24, 24, 24))
        draw = ImageDraw.Draw(sheet)
        for index, (label, images) in enumerate(page):
            x, y = index % SHEET_COLUMNS * CELL, index // SHEET_COLUMNS * tall
            for number, image in enumerate(images):
                width = CELL // len(images)
                thumb = ImageOps.contain(image, (width, PICTURE), Image.Resampling.LANCZOS)
                sheet.paste(thumb, (x + number * width + (width - thumb.width) // 2, y + (PICTURE - thumb.height) // 2))
            middle = images[len(images) // 2]
            for number, (a, b, c, d) in enumerate(CROPS):
                box = (round(a * middle.width), round(b * middle.height),
                       round(c * middle.width), round(d * middle.height))
                spot = ImageOps.contain(ImageOps.autocontrast(middle.crop(box), cutoff=1), (CELL // 2 - 4, CROP - 4),
                                        Image.Resampling.LANCZOS)
                sheet.paste(spot, (x + number % 2 * CELL // 2 + 2, y + PICTURE + number // 2 * CROP + 2))
            draw.text((x + 6, y + tall - LABEL + 3), label, font=font, fill=(255, 220, 90))
            draw.rectangle((x, y, x + CELL - 1, y + tall - 1), outline=(120, 120, 120))
        target = out.with_name(f'{out.stem}_{start // per_sheet + 1}.jpg')
        sheet.save(target, quality=90)
        made.append(target)
    return made


def scene_cuts(path, seconds, ff):
    """Times where the picture jumps: parts should not straddle them."""
    log = ff.run('-i', path, '-an', '-vf', "select='gt(scene,0.3)',showinfo", '-f', 'null', '-', level='info')
    times = [float(t) for t in re.findall(r'pts_time:\s*([\d.]+)', log)]
    return [round(t, 2) for t in times if 0.3 < t < seconds - 0.3]


def timeline_sheet(path, seconds, target, ff, font_path=None, cuts=()):
    """Frames of one clip with their times; the first frame after a cut is marked red."""
    font = ImageFont.truetype(str(font_path), 18) if font_path else ImageFont.load_default(18)
    step, columns = max(0.5, seconds / 36), 6
    with TemporaryDirectory() as temp:
        ff.run('-i', path, '-vf', f'fps=1/{step},scale=260:260:force_original_aspect_ratio=decrease',
               Path(temp) / '%03d.png')
        frames = [Image.open(p).convert('RGB') for p in sorted(Path(temp).glob('*.png'))]
        if not frames:
            return None
        width, height = frames[0].size
        sheet = Image.new('RGB', (columns * width, math.ceil(len(frames) / columns) * height), (24, 24, 24))
        draw = ImageDraw.Draw(sheet)
        for number, frame in enumerate(frames):
            x, y = number % columns * width, number // columns * height
            sheet.paste(frame, (x, y))
            jumped = any((number - 1) * step < cut <= number * step for cut in cuts)
            draw.rectangle((x, y, x + 62, y + 22), fill=(190, 30, 30) if jumped else (0, 0, 0))
            draw.text((x + 4, y + 1), f'{number * step:.1f}s', font=font, fill=(255, 220, 90))
        sheet.save(target, quality=90)
    return target


def digest(path):
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


def remember(items, library):
    """Keep every judgement under the file's content hash."""
    if not library:
        return
    library = Path(library)
    known = read_json(library) if library.is_file() else {}
    for item in items:
        if item.get('id') and item.get('usable') is not None:
            known[item['id']] = {'file': item['file'], **{k: item[k] for k in JUDGED if k in item}}
    library.parent.mkdir(parents=True, exist_ok=True)
    write_json(library, known)


def scan(folder, out, ffmpeg_dir=None, font_path=None, library=None):
    """Write or refresh the register; earlier judgements are kept. Only unjudged files get sheets."""
    folder, out = Path(folder).resolve(), Path(out).resolve()
    if not folder.is_dir():
        fail(f'素材目录不存在: {folder}')
    known = {}
    if out.is_file():
        old = read_json(out)
        known = {str((out.parent / old['folder'] / item['file']).resolve()): item for item in old['items']}
    shared = read_json(library) if library and Path(library).is_file() else {}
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
        mark = digest(path)
        previous = known.get(str(path.resolve()), {})
        if previous.get('usable') is None:
            previous = shared.get(mark, previous)
        item = {'file': path.relative_to(folder).as_posix(), **facts, 'id': mark,
                'usable': previous.get('usable'), 'shows': previous.get('shows', []),
                'reason': previous.get('reason', '')}
        if previous.get('parts'):
            item['parts'] = previous['parts']
        items.append(item)
        if item['usable'] is not None:
            continue
        cells.append((f"{len(items)}  {facts['width']}x{facts['height']}  {path.name}"[:44], images))
        if 'seconds' in facts:
            item['cuts'] = scene_cuts(path, facts['seconds'], ff())
            target = out.with_name(f'{out.stem}_clip{len(items)}.jpg')
            if timeline_sheet(path, facts['seconds'], target, ff(), font_path, item['cuts']):
                timelines.append(target)
    if not items:
        fail(f'目录里没有图片或视频: {folder}')
    try:
        relative = Path(folder).relative_to(out.parent).as_posix()
    except ValueError:
        relative = folder.as_posix()
    write_json(out, {'folder': relative or '.', 'items': items})
    remember(items, library)
    return items, contact_sheets(cells, out, font_path) + timelines


def black_borders(path, begin, end, ff):
    """True when the stretch is letterboxed: the same black bars on two opposite sides."""
    log = ff.run('-ss', begin, '-t', end - begin, '-i', path, '-an', '-vf', 'cropdetect=24:2:0', '-f', 'null', '-',
                 level='info')
    found = re.findall(r'crop=(\d+):(\d+):(\d+):(\d+)', log)
    size = re.search(r'Video:.*?, (\d+)x(\d+)', log)
    if not found or not size:
        return False
    width, height, x, y = map(int, found[-1])
    full_width, full_height = int(size[1]), int(size[2])
    return any(full - kept > full * 0.03 and abs(full - kept - 2 * edge) <= 4
               for full, kept, edge in ((full_width, width, x), (full_height, height, y)))


def letterboxed(data, out, numbers, ffmpeg_dir=None):
    """Warnings for recorded stretches with black bars, which look broken in the finished video."""
    warnings, ff = [], None
    for number in numbers:
        item = data['items'][number - 1]
        if not item.get('usable') or 'seconds' not in item:
            continue
        ff = ff or FFmpeg(ffmpeg_dir)
        path = Path(out).parent / data['folder'] / item['file']
        for part in item.get('parts') or [{'from': 0, 'to': item['seconds']}]:
            if path.is_file() and black_borders(path, part['from'], part['to'], ff):
                warnings.append(f"{number} 的 {part['from']:g}-{part['to']:g} 秒有黑边，确认后从记录里去掉")
    return warnings


def apply(notes, out, library=None):
    """Record one line per file (see the module help). Nothing is written if any line is wrong."""
    data = read_json(out)
    items, errors = data['items'], []

    def tags(text):
        return [t for t in re.split(r'[,，、/\s]+', text) if t]

    for line in filter(None, (raw.strip() for raw in notes.splitlines())):
        if line.startswith('#'):
            continue
        match = re.match(r'(\d+)\s+(ok|no)\b\s*(.*)', line)
        if not match or not 1 <= int(match[1]) <= len(items):
            errors.append(f'看不懂或编号不存在: {line}')
            continue
        item, rest = items[int(match[1]) - 1], match[3].strip()
        pieces = [p for p in re.split(r'[;；]', rest) if p.strip()]
        ranged = [re.match(r'\s*([\d.]+)\s*[-–~]\s*([\d.]+)\s*[:：]\s*(.+)', p) for p in pieces]
        item.pop('parts', None)
        if match[2] == 'no':
            if not rest:
                errors.append(f'不可用要写原因: {line}')
            item.update(usable=False, shows=[], reason=rest)
        elif pieces and all(ranged):
            parts = [{'from': float(m[1]), 'to': float(m[2]), 'shows': tags(m[3])} for m in ranged]
            if any(not 0 <= p['from'] < p['to'] <= item.get('seconds', 0) + 0.05 for p in parts):
                errors.append(f"时间段超出视频长度 {item.get('seconds', 0)} 秒: {line}")
            item.update(usable=True, shows=[], reason='', parts=parts)
        elif rest and ':' not in rest and '：' not in rest:
            if item.get('seconds', 0) > LONG_CLIP:
                errors.append(f'超过 {LONG_CLIP:.0f} 秒的视频要按 起-止:内容 分段: {line}')
            item.update(usable=True, shows=tags(rest), reason='')
        else:
            errors.append(f'缺少画面内容或时间段写法不对: {line}')
    if errors:
        fail('素材记录有误，什么都没写入：\n  ' + '\n  '.join(errors))
    write_json(out, data)
    remember(items, library)
    return items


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
    p.add_argument('--dir', type=Path, help='素材目录')
    p.add_argument('--out', type=Path, required=True, help='materials.json')
    p.add_argument('--apply', type=Path, help='看完素材后的记录文件')
    p.add_argument('--font', type=Path, help='缩略图标注用的中文字体')
    p.add_argument('--library', type=Path, help='跨项目记住看过的素材，默认用本机配置里的 library')
    p.add_argument('--ffmpeg-dir')
    args = p.parse_args(argv)
    local = settings()
    library = args.library or local.get('library')
    if args.apply:
        notes = args.apply.read_text(encoding='utf-8-sig')
        items = apply(notes, args.out, library)
        for warning in letterboxed(read_json(args.out), args.out.resolve(),
                                   [int(n) for n in re.findall(r'^\s*(\d+)\s+ok\b', notes, re.M)], args.ffmpeg_dir):
            print(f'注意: {warning}')
        unseen = [str(n) for n, item in enumerate(items, 1) if item['usable'] is None]
        print(f"已记录。可用 {sum(i['usable'] is True for i in items)} 个，不可用 "
              f"{sum(i['usable'] is False for i in items)} 个" + (f"，还没看: {' '.join(unseen)}" if unseen else ''))
        return
    if not args.dir:
        p.error('需要 --dir，或用 --apply 写入记录')
    items, sheets = scan(args.dir, args.out, args.ffmpeg_dir, args.font or local.get('font_file'), library)
    unseen = [(n, item) for n, item in enumerate(items, 1) if item['usable'] is None]
    print(f'共 {len(items)} 个文件，认过 {len(items) - len(unseen)} 个，待看 {len(unseen)} 个')
    if unseen:
        print('逐张打开:\n' + '\n'.join(f'  {s}' for s in sheets))
        cuts = [f"{n}（{item['seconds']}s）切换点 {' '.join(map(str, item['cuts']))}"
                for n, item in unseen if item.get('cuts')]
        if cuts:
            print('视频画面切换处: ' + '；'.join(cuts))
        print(f'看完写 notes.txt 后运行 --apply notes.txt --out {args.out.resolve()}')
    ready = [(n, item) for n, item in enumerate(items, 1) if item['usable']]
    if ready:
        print('认过且可用:')
        for n, item in ready:
            shown = '; '.join(f"{p['from']:g}-{p['to']:g}:{','.join(p['shows'])}" for p in item.get('parts', []))
            print(f"  {n} {item['file']} {shown or ','.join(item['shows'])}")


if __name__ == '__main__':
    main()
