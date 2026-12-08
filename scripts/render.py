"""Render a storyboard (video clips + photos) with timed captions, notice layer and audio mix.

Project mode:  render.py --project project.json --voice VOICE_DIR --out OUT_DIR
Preview only:  render.py --project project.json --out OUT_DIR --preview
Legacy mode:   render.py --scenes scenes.json --voice-dir DIR --font FONT --output a.mp4 --narration a.wav
"""
import argparse
import hashlib
import json
import math
import re
import shutil
import sys
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

import fit
import materials
import timeline as tl
from common import (DEFAULTS, FFmpeg, claim_warnings, display_size, fail, is_photo as is_image, load_project, merge,
                    norm, prepare_output, read_json, resolve, spoken, write_json)

RATE = 48000
HDR_TRANSFERS = {'smpte2084', 'arib-std-b67'}
PORTRAIT_BELOW = 0.9   # width / height under this pans downwards, otherwise sideways
PAN_SPEED = 0.1        # most of a window the picture may travel per second
MIN_TRAVEL = 0.08      # least room to move, as a share of the window
SOFT_ENLARGE, MAX_ENLARGE = 2.5, 4.0


def open_photo(shot):
    if Path(shot['src']).suffix.lower() in ('.heic', '.heif'):
        try:
            from pillow_heif import register_heif_opener
        except ImportError:
            fail(f'{shot["src"]} 是 HEIC 图片，请安装 pillow-heif 或先导出为 JPG')
        register_heif_opener()
    with Image.open(shot['src']) as source:
        image = ImageOps.exif_transpose(source).convert('RGB')
    if 'crop' in shot:
        image = image.crop(tuple(shot['crop']))
    return image


def focus_of(shot):
    x, y = shot.get('focus', (0.5, 0.5))
    if not (0 <= x <= 1 and 0 <= y <= 1):
        fail('focus 必须是 0–1 之间的 [x, y]')
    return x, y


def check_sources(ff, shots):
    """Fail before any encoding if material is missing or too short."""
    cache = {}
    for shot in shots:
        path = Path(shot['src'])
        if not path.is_file():
            fail(f'素材不存在: {path}')
        if is_image(path):
            continue
        if path not in cache:
            info = ff.probe(path)
            streams = [s for s in info['streams'] if s['codec_type'] == 'video']
            if not streams:
                fail(f'素材没有画面: {path}')
            length = float(streams[0].get('duration') or info['format']['duration'])
            cache[path] = (length, streams[0])
        length, stream = cache[path]
        start, need = shot.get('in', 0.0), shot['frames'] / shot['fps']
        if start < 0 or start + need > length + 0.05:
            fail(f'{path.name} 长 {length:.2f} 秒，无法从 {start} 秒取 {need:.2f} 秒')
        shot['hdr'] = stream.get('color_transfer') in HDR_TRANSFERS
        shot['size'] = display_size(stream)


def enlargement(shot, entry, video):
    """How many times the source pixels get stretched in the sharp part of the frame."""
    size = (entry['width'], entry['height'])
    width, height = video['width'], video['height']
    if 'crop' in shot:
        left, top, right, bottom = shot['crop']
        size = (right - left, bottom - top)
    if fit_mode(shot) == 'blur':
        height = frame_box(shot, width, height, size if is_image(shot['src']) else None)[0]
    return max(width / size[0], height / size[1])


def footage_instead(project, shots, register):
    """Photos used where unused footage shows the same thing. Returns (errors, warnings)."""
    errors, warnings = [], []
    pace, video = project['pace'], project['video']
    spare = []
    for path, entry, begin, end, tags in materials.spare_footage(register, shots):
        clip = {'src': str(path), 'size': (entry['width'], entry['height'])}
        if enlargement(clip, entry, video) <= MAX_ENLARGE:
            spare.append((path, begin, end, tags))
    for number, shot in enumerate(shots, 1):
        entry = register.get(Path(shot['src']).resolve())
        if not entry or not is_image(shot['src']):
            continue
        need = min(shot['frames'] / shot['fps'], pace['max_shot'])
        says = norm(shot.get('says', ''))
        # The clip must show everything the photo was chosen for, not merely something related.
        wanted = {tag for tag in entry.get('shows', []) if says and norm(tag) in says}
        for path, begin, end, tags in spare:
            if end - begin + 0.05 < need:
                continue
            if wanted and wanted <= set(tags):
                errors.append(f"镜头 {number}“{shot['says']}”有视频可用（{path.name} {begin:.1f}–{end:.1f} 秒），不要用图片")
                break
            if not says:
                warnings.append(f"镜头 {number} 用了图片，还有没用上的视频（{path.name} {begin:.1f}–{end:.1f} 秒）")
                break
    return errors, warnings


def video_share(shots):
    total = sum(s['frames'] for s in shots)
    return round(sum(s['frames'] for s in shots if not is_image(s['src'])) / total, 2) if total else 0.0


def check_materials(project, shots):
    """Stop before rendering if the narration and pictures do not match. Returns warnings."""
    if not project['materials']:
        fail('project.json 缺少 materials（先用 materials.py 登记素材）')
    register = materials.load(project['materials'])
    errors = materials.verify(project, shots, register)
    warnings, used = [], {}
    for number, shot in enumerate(shots, 1):
        entry = register.get(Path(shot['src']).resolve())
        if not entry:
            continue
        times = enlargement(shot, entry, project['video'])
        if times > MAX_ENLARGE:
            errors.append(f"{Path(shot['src']).name} 要放大 {times:.1f} 倍才能铺满，太模糊，换一个")
        elif times > SOFT_ENLARGE:
            warnings.append(f"镜头 {number} 放大 {times:.1f} 倍，画面偏软")
        begin = shot.get('in', 0.0)
        end = begin + shot['frames'] / shot['fps']
        earlier = used.setdefault(shot['src'], [])
        if earlier and (is_image(shot['src']) or any(min(end, b) - max(begin, a) > 0.3 for a, b in earlier)):
            warnings.append(f"镜头 {number} 重复使用了 {Path(shot['src']).name} 的画面")
        earlier.append((begin, end))
    if not errors:
        replace, remind = footage_instead(project, shots, register)
        errors, warnings = replace, warnings + remind
    if errors:
        fail('画面需要调整：\n  ' + '\n  '.join(dict.fromkeys(errors)))
    return warnings


def fit_mode(shot):
    # Photos need a window to travel in. A sideways clip filling a tall screen would lose most of its
    # width and turn soft, so it gets the window too; upright clips fill the screen.
    width, height = shot.get('size', (0, 1))
    windowed = is_image(shot.get('src', '')) or width / height >= PORTRAIT_BELOW
    mode = shot.get('fit', 'blur' if windowed else 'cover')
    if mode not in ('cover', 'blur'):
        fail(f'fit 只能是 cover/blur: {mode}')
    return mode


def frame_box(shot, width, height, size=None):
    """Size and top offset of the sharp foreground used by fit=blur.

    size is the photo's (width, height): landscape gets a 3:4 window to travel sideways in,
    portrait a square one to travel down in.
    """
    portrait = size is not None and size[0] / size[1] < PORTRAIT_BELOW
    ratio = shot.get('box_ratio', 1.0 if portrait else 0.75)  # foreground width / height
    box_height = min(height, round(width / ratio / 2) * 2)
    return box_height, round((height - box_height) * shot.get('box_y', 0.45))


def backdrop(image, width, height):
    small = ImageOps.fit(image, (width // 8, height // 8), Image.Resampling.BILINEAR)
    canvas = small.filter(ImageFilter.GaussianBlur(5)).resize((width, height), Image.Resampling.BICUBIC)
    return ImageEnhance.Brightness(canvas).enhance(0.55)


def compose(image, shot, width, height, size=None):
    """Fit one picture onto the canvas: full bleed, or a larger crop over a blurred copy of itself."""
    if fit_mode(shot) == 'cover':
        return ImageOps.fit(image, (width, height), Image.Resampling.LANCZOS, centering=focus_of(shot))
    canvas = backdrop(image, width, height)
    box_height, top = frame_box(shot, width, height, size)
    canvas.paste(ImageOps.fit(image, (width, box_height), Image.Resampling.LANCZOS, centering=focus_of(shot)), (0, top))
    return canvas


def motion_mode(shot):
    # zoom: "none" is how older storyboards asked for a still picture.
    mode = shot.get('motion', 'still' if shot.get('zoom') == 'none' else 'pan')
    if mode not in ('pan', 'still'):
        fail(f'motion 只能是 pan/still: {mode}')
    return mode


def choose_directions(shots):
    """Vary which way photos move: looks random, stays the same on re-render, never three alike in a row."""
    recent = []
    for number, shot in enumerate(shots):
        if not is_image(shot['src']) or motion_mode(shot) == 'still':
            continue
        way = shot.get('direction')
        if way not in (None, 'forward', 'reverse'):
            fail(f'direction 只能是 forward/reverse: {way}')
        if way is None:
            seed = hashlib.sha1(f"{Path(shot['src']).name}:{number}".encode('utf-8')).digest()[0]
            way = 'reverse' if seed & 1 else 'forward'
            if recent[-2:] == [way, way]:
                way = 'forward' if way == 'reverse' else 'reverse'
            shot['direction'] = way
        recent.append(way)


def pan_plan(shot, size, box, seconds):
    """Scale a photo over its window and choose a constant-speed path across it.

    Returns the scaled size, the start and end corner of the window, and whether it moves.
    Landscape photos move sideways, portrait ones up or down; direction "reverse" flips the way.
    """
    (width, height), (box_width, box_height) = size, box
    axis = 1 if width / height < PORTRAIT_BELOW else 0
    scale = max(box_width / width, box_height / height)
    scaled = [max(box_width, round(width * scale)), max(box_height, round(height * scale))]
    spare = [scaled[0] - box_width, scaled[1] - box_height]
    if spare[axis] < box[axis] * MIN_TRAVEL:  # too close to the window's shape: enlarge to make room
        scale *= (box[axis] * (1 + MIN_TRAVEL)) / scaled[axis]
        scaled = [max(box_width, round(width * scale)), max(box_height, round(height * scale))]
        spare = [scaled[0] - box_width, scaled[1] - box_height]
    focus = focus_of(shot)
    start = [round(spare[0] * focus[0]), round(spare[1] * focus[1])]
    end = list(start)
    if motion_mode(shot) == 'still':
        return tuple(scaled), tuple(start), tuple(end), False
    span = min(spare[axis], round(box[axis] * PAN_SPEED * seconds))
    first = min(max(round(spare[axis] * focus[axis] - span / 2), 0), spare[axis] - span)
    start[axis], end[axis] = first, first + span
    if shot.get('direction') == 'reverse':
        start, end = end, start
    return tuple(scaled), tuple(start), tuple(end), span > 0


def render_photo(ff, shot, video, target, work, encode):
    """Move a window over the photo at constant speed; no zooming."""
    width, height, fps, frames = video['width'], video['height'], video['fps'], shot['frames']
    image = open_photo(shot)
    blurred = fit_mode(shot) == 'blur'
    box_height, top = frame_box(shot, width, height, image.size) if blurred else (height, 0)
    # Work at twice the output size so the motion steps are half a pixel.
    box = (width * 2, box_height * 2)
    scaled, start, end, _ = pan_plan(shot, image.size, box, frames / fps)
    source = work / f'{target.stem}.png'
    image.resize(scaled, Image.Resampling.LANCZOS).save(source, compress_level=1)
    steps = max(frames - 1, 1)
    x, y = (f'{a}+{b - a}*min(n/{steps},1)' for a, b in zip(start, end))
    window = f"crop={box[0]}:{box[1]}:x='{x}':y='{y}':exact=1,scale={width}:{box_height}:flags=lanczos"
    finish = 'scale=out_color_matrix=bt709:out_range=tv,setsar=1,format=yuv420p'
    inputs = ['-loop', 1, '-framerate', fps, '-i', source]
    if blurred:
        behind = work / f'{target.stem}_bg.png'
        backdrop(image, width, height).save(behind)
        inputs += ['-loop', 1, '-framerate', fps, '-i', behind]
        graph = f'[0:v]format=rgb24,{window}[fg];[1:v]format=rgb24[bg];[bg][fg]overlay=0:{top}:format=rgb,{finish}'
    else:
        graph = f'[0:v]format=rgb24,{window},{finish}'
    ff.run(*inputs, '-filter_complex', graph, *encode)


def render_shot(ff, shot, video, target, work):
    width, height, fps, frames = video['width'], video['height'], video['fps'], shot['frames']
    fx, fy = focus_of(shot)
    encode = ['-frames:v', frames, '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', 16,
              '-pix_fmt', 'yuv420p', '-video_track_timescale', 90000, target]
    if is_image(shot['src']):
        render_photo(ff, shot, video, target, work, encode)
        return
    steps = [f'fps={fps}']
    if shot.get('hdr'):
        steps.append('zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,'
                     'zscale=t=bt709:m=bt709:r=tv,format=yuv420p')
    def cover(w, h):
        return (f'scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,'
                f'crop={w}:{h}:(iw-ow)*{fx}:(ih-oh)*{fy}')

    # Hold the last frame if a source is a few frames short of the requested length.
    tail = 'setsar=1,tpad=stop_mode=clone:stop_duration=0.2'
    if fit_mode(shot) == 'blur':
        box_height, top = frame_box(shot, width, height)
        graph = (f"{','.join(steps)},split[a][b];"
                 f'[a]{cover(width // 8, height // 8)},gblur=sigma=5,scale={width}:{height}:flags=bicubic,'
                 f'eq=brightness=-0.18:saturation=0.9[bg];[b]{cover(width, box_height)}[fg];'
                 f'[bg][fg]overlay=0:{top},format=yuv420p,{tail}')
    else:
        graph = ','.join(steps + [cover(width, height), tail])
    ff.run('-ss', shot.get('in', 0.0), '-i', shot['src'], '-vf', graph, *encode)


def font_info(path, label):
    if not path:
        fail(f'请在 {label}.font_file 指定可显示中文且有使用授权的字体文件')
    if not Path(path).is_file():
        fail(f'字体不存在: {path}')
    font = ImageFont.truetype(path, 1000)
    family, style = font.getname()
    ascent, descent = font.getmetrics()
    # ASS font size covers ascender+descender; config size means glyph width.
    return {'path': Path(path), 'family': family, 'bold': 'Bold' in style or 'Heavy' in style,
            'factor': (ascent + descent) / 1000}


def ass_text(text):
    return text.replace('\\', '＼').replace('{', '｛').replace('}', '｝').replace('\n', ' ')


def write_ass(project, plan, work):
    video, caption, notice = project['video'], project['caption'], project['watermark']
    width, height = video['width'], video['height']
    scale = width / 1080
    fonts = work / 'fonts'
    fonts.mkdir(exist_ok=True)
    main = font_info(caption['font_file'], 'caption')
    small = font_info(notice['font_file'] or caption['font_file'], 'watermark')
    for info in (main, small):
        shutil.copyfile(info['path'], fonts / info['path'].name)

    def check_width(text, size, font_path):
        font = ImageFont.truetype(str(font_path), max(1, round(size * scale)))
        if font.getlength(text) > width * 0.94:
            fail(f'文字超出画面宽度，请缩短或调小字号: {text}')

    styles = []
    for name, info, size, outline, shadow in (
            ('Caption', main, caption['size'], caption['outline'], caption['shadow']),
            ('Notice', small, notice['size'], 2, 1)):
        styles.append(f"Style: {name},{info['family']},{round(size * scale * info['factor'])},&H00FFFFFF,&H00FFFFFF,"
                      f"&H00101010,&H80000000,{-1 if info['bold'] else 0},0,0,0,100,100,0,0,1,"
                      f"{outline * scale:.1f},{shadow * scale:.1f},5,0,0,0,1")
    events = []
    if notice['lines']:
        for line in notice['lines']:
            check_width(line, notice['size'], small['path'])
        body = r'\N'.join(ass_text(x) for x in notice['lines'])
        events.append(f"Dialogue: 1,{tl.stamp(0, True)},{tl.stamp(plan['duration'] + 1, True)},Notice,,0,0,0,,"
                      f"{{\\pos({width // 2},{round(height * notice['center_y'])})}}{body}")
    for cue in plan['captions']:
        check_width(cue['text'], caption['size'], main['path'])
        events.append(f"Dialogue: 0,{tl.stamp(cue['start'], True)},{tl.stamp(cue['end'], True)},Caption,,0,0,0,,"
                      f"{{\\pos({width // 2},{round(height * caption['center_y'])})}}{ass_text(cue['text'])}")
    header = ['[Script Info]', 'ScriptType: v4.00+', f'PlayResX: {width}', f'PlayResY: {height}', 'WrapStyle: 2',
              'ScaledBorderAndShadow: yes', '', '[V4+ Styles]',
              'Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,'
              'Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,'
              'MarginV,Encoding', *styles, '', '[Events]',
              'Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text']
    (work / 'captions.ass').write_text('\n'.join(header + events) + '\n', encoding='utf-8')


def loudness(log):
    blocks = re.findall(r'\{[^{}]*"input_i"[^{}]*\}', log)
    if not blocks:
        fail('无法读取响度测量结果')
    return json.loads(blocks[-1])


def mix_audio(ff, project, voice, duration, work):
    audio = project['audio']
    target, peak = audio['target_lufs'], audio['true_peak']
    fit = f'aresample={RATE},aformat=channel_layouts=stereo'
    speech = f'[0:a]{fit},loudnorm=I=-16:TP=-2:LRA=7,aresample={RATE},apad,atrim=0:{duration:.6f}'
    inputs = ['-i', voice]
    if audio['music']:
        if not Path(audio['music']).is_file():
            fail(f'配乐不存在: {audio["music"]}')
        inputs += ['-stream_loop', -1, '-ss', audio['music_start'], '-i', audio['music']]
        level = -16 - audio['music_below_voice_db']
        bed = (f'[1:a]{fit},atrim=0:{duration:.6f},asetpts=PTS-STARTPTS,loudnorm=I={level}:TP=-2:LRA=7,aresample={RATE},'
               f'afade=t=in:d=0.5,afade=t=out:st={max(duration - 1.0, 0):.3f}:d=1.0')
        if audio['duck']:
            graph = (f'{speech},asplit[v][key];{bed}[m];'
                     '[m][key]sidechaincompress=threshold=0.05:ratio=2.5:attack=20:release=350[d];'
                     '[v][d]amix=inputs=2:duration=first:normalize=0[a]')
        else:
            graph = f'{speech}[v];{bed}[m];[v][m]amix=inputs=2:duration=first:normalize=0[a]'
    else:
        graph = f'{speech}[a]'
    ff.run(*inputs, '-filter_complex', graph, '-map', '[a]', '-t', f'{duration:.6f}', '-c:a', 'pcm_f32le',
           work / 'premix.wav')
    base = f'loudnorm=I={target}:TP={peak}:LRA=11'
    measured = loudness(ff.run('-i', work / 'premix.wav', '-af', base + ':print_format=json', '-f', 'null', '-',
                               level='info'))
    second = (f"{base}:measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
              f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
              f"offset={measured['target_offset']}:linear=true")
    ff.run('-i', work / 'premix.wav', '-af', f'{second},aresample={RATE},apad,atrim=0:{duration:.6f}',
           '-c:a', 'pcm_s16le', work / 'mix.wav')
    return work / 'mix.wav'


def wav_seconds(path):
    with wave.open(str(path), 'rb') as source:
        return source.getnframes() / source.getframerate()


def assemble_voice(ff, project, folder, work, gap, trim=True):
    """Join per-segment voice_00.wav files; timing inside a segment is estimated by character count."""
    pieces, words, clock = [], [], 0.0
    silence = 'silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.03'
    for index, segment in enumerate(project['segments']):
        source = Path(folder) / f'voice_{index:02}.wav'
        if not source.is_file():
            fail(f'缺少配音文件: {source}')
        target = work / f'voice_{index:02}.wav'
        chain = f'{silence},areverse,{silence},areverse,' if trim else ''
        ff.run('-i', source, '-af', f'{chain}aresample={RATE}', '-ac', 1, '-c:a', 'pcm_s16le', target)
        length = wav_seconds(target)
        if length < 0.15:
            fail(f'配音过短或为静音: {source}')
        chars = norm(spoken(segment))
        step = length / len(chars)
        words += [(c, clock + i * step, clock + (i + 1) * step) for i, c in enumerate(chars)]
        pieces.append(target)
        clock += length + (gap if index + 1 < len(project['segments']) else 0)
    joined = work / 'voice.wav'
    pause = b'\0\0' * round(RATE * gap)
    with wave.open(str(joined), 'wb') as output:
        output.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        for index, piece in enumerate(pieces):
            with wave.open(str(piece), 'rb') as source:
                output.writeframes(source.readframes(source.getnframes()))
            if index + 1 < len(pieces):
                output.writeframes(pause)
    return joined, words, wav_seconds(joined)


def load_voice(ff, project, folder, work, gap):
    folder = Path(folder).resolve()
    if (folder / 'voice.json').is_file():
        info = read_json(folder / 'voice.json')
        audio = resolve(folder, info['audio'])
        if not audio.is_file():
            fail(f'配音文件不存在: {audio}')
        words = [(w, float(a), float(b)) for w, a, b in info['words']]
        if not words:
            fail('voice.json 没有字词时间戳')
        return audio, words, ff.duration(audio)
    return assemble_voice(ff, project, folder, work, gap)


def storyboard(ff, project, plan, work, target, source=None):
    """Contact sheet: one frame per shot, taken from the final video when available."""
    video, thumb_w = project['video'], 270
    thumb_h = round(thumb_w * video['height'] / video['width'])
    columns = 6
    rows = math.ceil(len(plan['shots']) / columns)
    sheet = Image.new('RGB', (columns * thumb_w, rows * (thumb_h + 62)), (24, 24, 24))
    draw = ImageDraw.Draw(sheet)
    font_path = project['caption']['font_file']
    font = ImageFont.truetype(font_path, 17) if font_path else ImageFont.load_default()
    for index, shot in enumerate(plan['shots']):
        frame = work / f'board_{index:03}.png'
        middle = (shot['start'] + shot['end']) / 2
        if source:
            ff.run('-ss', f'{middle:.3f}', '-i', source, '-frames:v', 1, frame)
            image = Image.open(frame).convert('RGB')
        elif is_image(shot['src']):
            image = open_photo(shot)
        else:
            ff.run('-ss', shot.get('in', 0.0) + (shot['end'] - shot['start']) / 2, '-i', shot['src'], '-frames:v', 1, frame)
            image = Image.open(frame).convert('RGB')
        if source:
            image = ImageOps.fit(image, (thumb_w, thumb_h), Image.Resampling.LANCZOS)
        else:
            image = compose(image, shot, thumb_w, thumb_h, image.size if is_image(shot['src']) else None)
        x, y = index % columns * thumb_w, index // columns * (thumb_h + 62)
        sheet.paste(image, (x, y))
        spoken_now = next((c['text'] for c in plan['captions'] if c['start'] <= middle < c['end']), '')
        draw.text((x + 5, y + thumb_h + 4), f"#{index + 1}  {shot['start']:.2f}-{shot['end']:.2f}s", font=font, fill=(255, 220, 90))
        draw.text((x + 5, y + thumb_h + 30), spoken_now[:15], font=font, fill='white')
    sheet.save(target, quality=90)


def render(project, voice_dir, out, ff, preview=False, gap=0.15, video_path=None, narration_path=None,
           matched=True):
    with TemporaryDirectory(prefix='travel_video_') as temp:
        work = Path(temp)
        warnings = claim_warnings(project)
        if voice_dir:
            audio, words, length = load_voice(ff, project, voice_dir, work, gap)
        elif preview:
            audio = None
            words, length = tl.estimate_words(project)
            warnings.append('预览使用按字数估算的时间，实际切点以配音为准')
        else:
            fail('请用 --voice 指定配音目录')
        footage = None
        if matched and project['materials'] and Path(project['materials']).is_file():
            footage = fit.Footage(materials.load(project['materials']))
        plan = tl.build(project, words, length, footage)
        record = Path(voice_dir) / 'voice.json' if voice_dir else None
        plan['voice_pace'] = read_json(record).get('pace') if record and record.is_file() else None
        plan['warnings'] = warnings + plan['warnings']
        for shot in plan['shots']:
            shot['fps'] = plan['fps']
        check_sources(ff, plan['shots'])
        choose_directions(plan['shots'])
        if matched:
            plan['warnings'] += check_materials(project, plan['shots'])
        plan['video_share'] = video_share(plan['shots'])
        write_json(out / 'timeline.json', plan)
        (out / 'captions.srt').write_text(tl.srt(plan['captions']), encoding='utf-8')
        if preview:
            storyboard(ff, project, plan, work, out / 'storyboard.jpg')
            return plan
        write_ass(project, plan, work)
        names = []
        for index, shot in enumerate(plan['shots']):
            target = work / f'shot_{index:03}.mp4'
            render_shot(ff, shot, project['video'], target, work)
            names.append(target.name)
            if sys.stderr.isatty():   # progress for people; an agent would pay to read it
                print(f"镜头 {index + 1}/{len(plan['shots'])}", file=sys.stderr, flush=True)
        (work / 'shots.ffconcat').write_text('ffconcat version 1.0\n' + ''.join(f"file '{n}'\n" for n in names),
                                             encoding='utf-8')
        mixed = mix_audio(ff, project, audio, plan['duration'], work)
        video_path = video_path or out / 'video.mp4'
        # Relative names keep Windows drive letters out of the filter graph.
        ff.run('-f', 'concat', '-safe', 0, '-i', 'shots.ffconcat', '-i', mixed.name, '-map', '0:v:0', '-map', '1:a:0',
               '-vf', 'ass=captions.ass:fontsdir=fonts', '-r', plan['fps'], '-frames:v', plan['frames'],
               '-c:v', 'libx264', '-preset', 'medium', '-crf', 18, '-pix_fmt', 'yuv420p',
               '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709',
               '-c:a', 'aac', '-b:a', '192k', '-ar', RATE, '-t', f"{plan['duration']:.6f}",
               '-movflags', '+faststart', Path(video_path).resolve(), cwd=work)
        shutil.copyfile(audio, narration_path or out / 'narration.wav')
        storyboard(ff, project, plan, work, out / 'storyboard.jpg', source=Path(video_path).resolve())
    return plan


def legacy_project(args):
    """One photo or clip per scene, as in the original scenes.json format."""
    scenes = read_json(args.scenes)
    if not scenes:
        fail('scene list is empty')
    root = args.scenes.resolve().parent
    segments = []
    for scene in scenes:
        shot = {'src': str(resolve(root, scene['image'])), 'motion': 'still', 'fit': 'cover'}
        if 'crop' in scene:
            shot['crop'] = scene['crop']
        segment = {'text': scene['caption'], 'shots': [shot]}
        if scene.get('speak'):
            segment['speak'] = scene['speak']
        segments.append(segment)
    # Old captions may be whole sentences, so split them like project mode does.
    return merge(DEFAULTS, {'video': {'width': args.width, 'height': args.height},
                            'caption': {'font_file': str(args.font.resolve())},
                            'pace': {'min_shot': 0.3, 'max_shot': 60, 'min_photo': 0.3, 'max_photo': 60,
                                     'min_total': 0, 'max_total': 3600},
                            'segments': segments})


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--project', type=Path)
    p.add_argument('--voice', type=Path, help='包含 voice.json 或 voice_00.wav… 的目录')
    p.add_argument('--out', type=Path)
    p.add_argument('--preview', action='store_true', help='只出时间轴、字幕和分镜缩略图')
    p.add_argument('--overwrite', action='store_true')
    p.add_argument('--gap', type=float, default=0.15, help='逐句 WAV 之间的停顿秒数')
    p.add_argument('--ffmpeg-dir')
    p.add_argument('--scenes', type=Path)
    p.add_argument('--voice-dir', type=Path)
    p.add_argument('--font', type=Path)
    p.add_argument('--output', type=Path)
    p.add_argument('--narration', type=Path)
    p.add_argument('--width', type=int, default=1080)
    p.add_argument('--height', type=int, default=1920)
    args = p.parse_args(argv)
    ff = FFmpeg(args.ffmpeg_dir)
    if args.scenes:
        if not all((args.voice_dir, args.font, args.output, args.narration)):
            p.error('旧模式需要 --voice-dir --font --output --narration')
        if args.width <= 0 or args.height <= 0 or args.width % 2 or args.height % 2:
            p.error('Dimensions must be positive even integers')
        for destination in (args.output, args.narration):
            if destination.exists() and not args.overwrite:
                fail(f'目标已存在: {destination}（确认后加 --overwrite）')
            destination.resolve().parent.mkdir(parents=True, exist_ok=True)
        project = legacy_project(args)
        with TemporaryDirectory(prefix='travel_legacy_') as temp:
            plan = render(project, args.voice_dir, Path(temp), ff, gap=args.gap, video_path=args.output,
                          narration_path=args.narration, matched=False)
            shutil.copyfile(Path(temp) / 'captions.srt', args.output.with_suffix('.srt'))
        video = args.output
    else:
        if not args.project or not args.out:
            p.error('需要 --project 和 --out')
        out = prepare_output(args.out, args.overwrite)
        plan = render(load_project(args.project), args.voice, out, ff, preview=args.preview, gap=args.gap)
        video = out / ('storyboard.jpg' if args.preview else 'video.mp4')
    for warning in plan['warnings']:
        print(f'提醒: {warning}', file=sys.stderr)
    print(json.dumps({'output': str(video), 'seconds': round(plan['duration'], 3), 'shots': len(plan['shots']),
                      'video_share': plan['video_share'],
                      'captions': len(plan['captions']), 'warnings': len(plan['warnings'])}, ensure_ascii=False))


if __name__ == '__main__':
    main()
