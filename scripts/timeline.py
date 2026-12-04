"""Turn word timestamps plus a storyboard into caption and shot timelines."""
import difflib
import re

from common import fail, norm, spoken

BREAKS = '，。！？；、,!?;…'


def char_times(words, expected):
    """Give every expected character a (start, end), tolerating small service differences."""
    observed, times = [], []
    for word, start, end in words:
        key = norm(word)
        for i, char in enumerate(key):
            step = (end - start) / len(key)
            observed.append(char)
            times.append((start + i * step, start + (i + 1) * step))
    result = [None] * len(expected)
    matcher = difflib.SequenceMatcher(None, expected, ''.join(observed), autojunk=False)
    matched = 0
    for a, b, size in matcher.get_matching_blocks():
        for k in range(size):
            result[a + k] = times[b + k]
        matched += size
    ratio = matched / max(len(expected), 1)
    if ratio < 0.9:
        fail(f'时间戳与文案只匹配了 {ratio:.0%}，请核对配音是否对应当前文案')
    i = 0
    while i < len(result):
        if result[i] is None:
            j = i
            while j < len(result) and result[j] is None:
                j += 1
            left = result[i - 1][1] if i else 0.0
            right = result[j][0] if j < len(result) else max(left, times[-1][1])
            step = max(right - left, 0.0) / (j - i)
            for k in range(i, j):
                result[k] = (left + (k - i) * step, left + (k - i + 1) * step)
            i = j
        else:
            i += 1
    return result, ratio


def balanced_split(clause, limit):
    """Split an over-long clause on word boundaries (needs jieba)."""
    try:
        import jieba
    except ImportError:
        fail(f'“{clause}”超过 {limit} 字。请安装 jieba，或在该段用 captions 手动断句')
    words = list(jieba.cut(clause))
    parts_needed = -(-len(norm(clause)) // limit)
    target = len(norm(clause)) / parts_needed
    sticky = ('的', '了', '吗', '呢', '啊', '吧', '着', '过', '们')
    lines, line = [], ''
    for word in words:
        size = len(norm(line + word))
        if line and word not in sticky and (size > limit or (len(norm(line)) >= target - 1 and len(lines) < parts_needed - 1)):
            lines.append(line)
            line = ''
        line += word
    lines.append(line)
    if any(len(norm(x)) > limit for x in lines):
        fail(f'“{clause}”无法在不拆词的情况下控制在 {limit} 字内，请用 captions 手动断句')
    return lines


def split_captions(segment, limit):
    """Return caption strings; manual captions win. Words are never cut in the middle."""
    manual = segment.get('captions')
    if manual:
        if norm(''.join(manual)) != norm(segment['text']):
            fail(f'captions 拼起来与 text 不一致: {segment["text"]}')
        pieces = manual
    else:
        pieces = []
        for clause in re.split(f'(?<=[{re.escape(BREAKS)}])', segment['text']):
            if not norm(clause):
                continue
            clause = clause.strip().rstrip(BREAKS)
            pieces += [clause] if len(norm(clause)) <= limit else balanced_split(clause, limit)
    cleaned = [p.strip().strip('，。；、,;') for p in pieces if norm(p)]
    for piece in cleaned:
        if len(norm(piece)) > limit:
            fail(f'字幕“{piece}”超过 {limit} 字')
    return cleaned


def estimate_words(project, cps=5.5, gap=0.15):
    """Rough timing used only to preview a storyboard before any voice exists."""
    words, clock = [], 0.0
    for segment in project['segments']:
        for char in norm(spoken(segment)):
            words.append((char, clock, clock + 1 / cps))
            clock += 1 / cps
        clock += gap
    return words, clock


def build(project, words, duration):
    """Return {'duration', 'frames', 'captions', 'shots', 'warnings'}."""
    video, limit, pace = project['video'], project['caption']['max_chars'], project['pace']
    fps = video['fps']
    expected = ''.join(norm(spoken(s)) for s in project['segments'])
    times, ratio = char_times(words, expected)
    warnings = [] if ratio == 1 else [f'时间戳匹配率 {ratio:.1%}，差异处按相邻时间插值']
    frames = round((duration + video['tail']) * fps)
    total = frames / fps

    spans, offset = [], 0
    for segment in project['segments']:
        size = len(norm(spoken(segment)))
        spans.append((offset, size))
        offset += size
    starts = [0.0] + [times[o][0] for o, _ in spans[1:]]

    captions, shots = [], []
    for index, segment in enumerate(project['segments']):
        offset, size = spans[index]
        window = (starts[index], starts[index + 1] if index + 1 < len(starts) else total)
        shown = norm(segment['text'])

        def at_char(position):
            """Map a position in the displayed text onto the spoken characters."""
            mapped = position if len(shown) == size else round(position * size / len(shown))
            return offset + min(mapped, size)

        local, cursor = [], 0
        for piece in split_captions(segment, limit):
            length = len(norm(piece))
            first, last = at_char(cursor), max(at_char(cursor + length) - 1, at_char(cursor))
            first = min(first, offset + size - 1)
            last = min(last, offset + size - 1)
            local.append({'text': piece, 'start': times[first][0], 'speech_end': times[last][1], 'segment': index})
            cursor += length
        captions += local

        listed = segment.get('shots') or []
        if not listed:
            fail(f'第 {index + 1} 段没有分配镜头')
        anchors = {0: window[0]}
        search_from = 0
        for number, shot in enumerate(listed):
            if 'at' in shot and number:
                position = shown.find(norm(shot['at']), search_from)
                if position < 0:
                    fail(f'第 {index + 1} 段找不到镜头锚点“{shot["at"]}”')
                search_from = position + 1
                anchors[number] = times[min(at_char(position), offset + size - 1)][0]
        keys = sorted(anchors) + [len(listed)]
        edges = [window[0]]
        for first, stop in zip(keys, keys[1:]):
            begin = anchors[first]
            end = anchors[stop] if stop < len(listed) else window[1]
            group = listed[first:stop]
            fixed = sum(s.get('duration', 0) for s in group)
            weights = sum(s.get('weight', 1) for s in group if 'duration' not in s)
            free = end - begin - fixed
            if free < -1e-6 or (weights and free <= 0):
                fail(f'第 {index + 1} 段固定镜头时长超过可用的 {end - begin:.2f} 秒')
            clock = begin
            for position, shot in enumerate(group):
                if position == len(group) - 1:
                    clock = end  # the last shot absorbs any remainder
                elif 'duration' in shot:
                    clock += shot['duration']
                else:
                    clock += free * shot.get('weight', 1) / weights
                edges.append(clock)
        for number, shot in enumerate(listed):
            first, stop = round(edges[number] * fps), round(edges[number + 1] * fps)
            if stop <= first:
                fail(f'第 {index + 1} 段第 {number + 1} 个镜头时长为 0，请减少镜头')
            length = (stop - first) / fps
            if length < pace['min_shot'] or length > pace['max_shot']:
                warnings.append(f'第 {index + 1} 段第 {number + 1} 个镜头 {length:.2f} 秒，超出节奏范围 '
                                f'{pace["min_shot"]}–{pace["max_shot"]} 秒')
            shots.append(dict(shot, segment=index, start=first / fps, end=stop / fps, frames=stop - first))

    if captions and captions[0]['start'] < 0.25:
        captions[0]['start'] = 0.0
    for i, cue in enumerate(captions):
        following = captions[i + 1]['start'] if i + 1 < len(captions) else total
        end = following if following - cue['speech_end'] < 0.35 else cue['speech_end'] + 0.15
        cue['end'] = min(end, following)
        if cue['end'] <= cue['start']:
            fail(f'字幕“{cue["text"]}”没有独立的时间区间')
    return {'duration': total, 'frames': frames, 'fps': fps, 'captions': captions, 'shots': shots,
            'warnings': warnings}


def stamp(seconds, ass=False):
    precision = 100 if ass else 1000
    value = round(seconds * precision)
    hours, value = divmod(value, 3600 * precision)
    minutes, value = divmod(value, 60 * precision)
    secs, value = divmod(value, precision)
    return f'{hours}:{minutes:02}:{secs:02}.{value:02}' if ass else f'{hours:02}:{minutes:02}:{secs:02},{value:03}'


def srt(captions):
    return '\n\n'.join(f"{i}\n{stamp(c['start'])} --> {stamp(c['end'])}\n{c['text']}"
                       for i, c in enumerate(captions, 1)) + '\n'
