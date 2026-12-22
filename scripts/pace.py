"""Even out the speaking rate of a finished narration and give every pause the same length.

TTS drifts: a slow opening, rushed lists, gaps of every size. The narration is cut only where the audio
is actually quiet, each stretch of speech is time-stretched (pitch preserved) towards one rate measured
on the audio itself, and pauses are rebuilt from the punctuation. The voice is not changed.
"""
import argparse
import math
import re
import statistics
import wave
from array import array
from bisect import bisect_right
from pathlib import Path
from tempfile import TemporaryDirectory

import timeline as tl
from common import (PAUSE_COMMA, PAUSE_STOP, STOPS, FFmpeg, fail, load_project, norm, read_json, resolve, script_text,
                    write_json)

TOLERANCE = 0.10            # a stretch of speech further than this from the median counts as uneven
MIN_CHARS = 4               # shorter stretches are measured together with a neighbour
LIMITS = (0.8, 1.25)        # beyond this, stretching becomes audible: re-synthesize instead
LEAD, TAIL = 0.05, 0.2      # silence before the first and after the last word
FRAME = 0.01                # analysis step
HIGHPASS = 'highpass=f=90,highpass=f=90'   # TTS rumble below 90 Hz hides the pauses
QUIET_DB, BREATH_DB = -32, -22    # relative to the loud level of the recording
SHORTEST_QUIET, BREATH_SPAN = 4, 25     # frames
MARGIN = 0.04               # quiet audio kept around speech so that soft onsets and tails survive
FADE = 0.008
ONSET_LAG = 0.05            # a first word stamped later than this after the voice starts is moved to it
ONSET_LIMIT = 1.0           # an even larger difference is not a late stamp (noise, a missing word): leave it
PAD = 0.1                   # silence fed to the stretcher so that it does not swallow the tail


def group(phrases, minimum=MIN_CHARS):
    """phrases: [(chars, start, end)]. Returns index lists with at least `minimum` characters each."""
    groups, current, count = [], [], 0
    for index, (chars, _, _) in enumerate(phrases):
        current.append(index)
        count += chars
        if count >= minimum:
            groups.append(current)
            current, count = [], 0
    if current:
        if groups:
            groups[-1] += current
        else:
            groups.append(current)
    return groups


def measure(phrases):
    """Rate of each group in characters per second of speech (pauses between phrases excluded)."""
    result = []
    for members in group(phrases):
        chars = sum(phrases[i][0] for i in members)
        seconds = sum(max(phrases[i][2] - phrases[i][1], 0.05) for i in members)
        result.append({'members': members, 'chars': chars, 'rate': chars / seconds})
    return result


def uneven(units, tolerance=TOLERANCE):
    middle = statistics.median(u['rate'] for u in units)
    return middle, [u for u in units if abs(u['rate'] / middle - 1) > tolerance]


def phrases_of(project, words):
    """Split the script at punctuation and locate every phrase on the word timeline."""
    text = script_text(project)
    times, _ = tl.char_times(words, norm(text))
    found, position = [], 0
    for clause in re.findall(r'[^，。！？；、,!?;]+[，。！？；、,!?;]*', text):
        size = len(norm(clause))
        if not size:
            continue
        found.append({'text': clause, 'chars': size, 'start': times[position][0],
                      'end': times[position + size - 1][1],
                      'pause': PAUSE_STOP if any(c in STOPS for c in clause) else PAUSE_COMMA})
        position += size
    return found


def read_pcm(path):
    with wave.open(str(path), 'rb') as source:
        return source.readframes(source.getnframes()), source.getframerate()


def write_pcm(path, pcm, rate):
    with wave.open(str(path), 'wb') as target:
        target.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        target.writeframes(pcm)


def loudness(pcm, rate):
    """RMS of each analysis frame of 16-bit mono PCM."""
    samples = array('h', pcm)
    size = round(rate * FRAME)
    return [(sum(x * x for x in samples[i:i + size]) / len(samples[i:i + size])) ** 0.5
            for i in range(0, len(samples), size)]


def thresholds(frames):
    loud = sorted(frames)[int(0.99 * (len(frames) - 1))]
    return loud * 10 ** (QUIET_DB / 20), loud * 10 ** (BREATH_DB / 20)


def silences(frames):
    """Quiet frame ranges; two ranges separated only by a breath count as one."""
    quiet, breath = thresholds(frames)
    runs, start = [], None
    for index, value in enumerate(frames + [math.inf]):
        if value < quiet:
            start = index if start is None else start
        elif start is not None:
            runs.append([start, index])
            start = None
    joined = []
    for first, last in runs:
        if joined and first - joined[-1][1] <= BREATH_SPAN and max(frames[joined[-1][1]:first]) < breath:
            joined[-1][1] = last
        else:
            joined.append([first, last])
    return [(a, b) for a, b in joined if b - a >= SHORTEST_QUIET]


def spans(frames, phrases):
    """Stretches of speech bounded by real pauses.

    Word timestamps only say where to look: TTS often ends a phrase too early. Where the voice runs
    straight on over a punctuation mark, the two phrases stay in one stretch and are never cut apart.
    """
    quiet, _ = thresholds(frames)
    loud = [i for i, value in enumerate(frames) if value >= quiet]
    if not loud:
        fail('配音里没有可识别的人声')
    gaps, finish = silences(frames), loud[-1] + 1
    found, members, first = [], [], loud[0]
    for index, phrase in enumerate(phrases):
        members.append(index)
        if index + 1 == len(phrases):
            pause = (finish, finish)
        else:
            low, high = (phrase['end'] - 0.15) / FRAME, (phrases[index + 1]['start'] + 0.1) / FRAME
            near = [g for g in gaps if low <= g[0] <= high and g[0] > first and g[1] < finish]
            if not near:
                continue
            pause = max(near, key=lambda g: g[1] - g[0])
        found.append({'phrases': members, 'chars': sum(phrases[k]['chars'] for k in members),
                      'text': ''.join(phrases[k]['text'] for k in members), 'first': first, 'last': pause[0]})
        members, first = [], pause[1]
    return found


def rates(found):
    return measure([(s['chars'], s['first'] * FRAME, s['last'] * FRAME) for s in found])


def owners(words, found):
    """Index of the stretch holding the middle of each word."""
    edges = [(a['last'] + b['first']) / 2 * FRAME for a, b in zip(found, found[1:])]
    return [bisect_right(edges, (start + end) / 2) for _, start, end in words]


def fix_onsets(words, found, phrases):
    """Move late first words of a stretch back to where the voice really starts.

    TTS sometimes stamps the opening of a sentence late and squeezes its characters together, which
    delays the caption and the cut. The first characters are spread evenly from the real onset: only
    as many as it takes to reach a usual length, so that normally timed ones after them stay put.
    Returns (words, [[phrase, seconds]]).
    """
    words, owner, moved = list(words), owners(words, found), []
    lengths = [(end - start) / max(len(norm(word)), 1) for word, start, end in words]
    usual = statistics.median(lengths)
    for index, span in enumerate(found):
        members = [i for i, o in enumerate(owner) if o == index]
        onset = span['first'] * FRAME
        if not members or not ONSET_LAG < words[members[0]][1] - onset <= ONSET_LIMIT:
            continue
        lag, phrase = words[members[0]][1] - onset, phrases[span['phrases'][0]]
        count, best = 0, None
        for position, i in enumerate(members):
            count += len(norm(words[i][0]))
            if best and count > phrase['chars']:
                break
            each = (words[i][2] - onset) / max(count, 1)
            if best is None or each < best[0]:
                best = (each, position + 1)
            following = members[position + 1] if position + 1 < len(members) else None
            if each <= 1.25 * usual and (following is None or lengths[following] >= 0.6 * usual):
                best = (each, position + 1)
                break
        clock = onset
        for i in members[:best[1]]:
            end = clock + best[0] * len(norm(words[i][0]))
            words[i] = (words[i][0], clock, end)
            clock = end
        moved.append([phrase['text'], round(lag, 2)])
    return words, moved


def faded(pcm, rate):
    samples = array('h', pcm)
    ramp = min(round(FADE * rate), len(samples) // 2)
    for i in range(ramp):
        samples[i] = int(samples[i] * i / ramp)
        samples[-1 - i] = int(samples[-1 - i] * i / ramp)
    return samples.tobytes()


def stretch(ff, work, pcm, rate, factor, threshold):
    write_pcm(work / 'piece.wav', pcm + b'\0\0' * round(PAD * rate), rate)
    ff.run('-i', work / 'piece.wav', '-af', f'atempo={factor:.4f}', '-c:a', 'pcm_s16le', work / 'out.wav')
    out, _ = read_pcm(work / 'out.wav')
    loud = [i for i, value in enumerate(loudness(out, rate)) if value > threshold]
    needed = (loud[-1] + 1) * round(rate * FRAME) * 2 if loud else 0
    return out[:max(needed, round(len(pcm) / 2 / factor) * 2)]


def level(ff, audio, words, phrases, target=None):
    """Return (pcm, rate, new_words, report)."""
    with TemporaryDirectory(prefix='pace_') as temp:
        work = Path(temp)
        ff.run('-i', audio, '-ac', 1, '-af', HIGHPASS, '-c:a', 'pcm_s16le', work / 'source.wav')
        pcm, rate = read_pcm(work / 'source.wav')
        total = len(pcm) / 2 / rate
        frames = loudness(pcm, rate)
        quiet, _ = thresholds(frames)
        found = spans(frames, phrases)
        words, late = fix_onsets(words, found, phrases)
        units = rates(found)
        target = target or statistics.median(u['rate'] for u in units)
        factor, limited = {}, []
        for unit in units:
            wanted = target / unit['rate']
            used = min(max(wanted, LIMITS[0]), LIMITS[1])
            if abs(used - wanted) > 1e-6:
                limited.append(''.join(found[i]['text'] for i in unit['members']))
            for i in unit['members']:
                factor[i] = used

        output, pieces, tail = bytearray(b'\0\0' * round(LEAD * rate)), [], 0.0
        for i, span in enumerate(found):
            first, last = span['first'] * FRAME, span['last'] * FRAME
            # The margins stay inside the pause around the speech, never inside the neighbouring speech.
            before = min(MARGIN, first if i == 0 else (first - found[i - 1]['last'] * FRAME) / 2)
            after = min(MARGIN, total - last if i + 1 == len(found) else (found[i + 1]['first'] * FRAME - last) / 2)
            begin, finish = first - before, min(last + after, total)
            if i:
                silence = round(max(phrases[found[i - 1]['phrases'][-1]]['pause'] - tail - before, 0) * rate)
                output += b'\0\0' * silence
            stretched = stretch(ff, work, faded(pcm[round(begin * rate) * 2:round(finish * rate) * 2], rate),
                                rate, factor[i], quiet)
            pieces.append((begin, finish, len(output) / 2 / rate, len(stretched) / 2 / rate))
            output += stretched
            tail = after
        output += b'\0\0' * round(max(TAIL - tail, 0) * rate)

    def moved(moment, index):
        begin, finish, start, length = pieces[index]
        return start + min(max(moment - begin, 0), finish - begin) * length / max(finish - begin, 1e-6)

    owner = owners(words, found)
    new_words = []
    for position, (word, start, end) in enumerate(words):
        index = owner[position]   # both ends stay in the stretch holding the middle of the word
        a, b = moved(start, index), moved(end, index)
        if position + 1 == len(words) or owner[position + 1] != index:
            b = max(b, moved(found[index]['last'] * FRAME, index))   # captions must outlast the voice
        new_words.append((word, round(a, 3), round(max(b, a + 0.01), 3)))

    # Measure the result again from its own audio rather than trusting the arithmetic above.
    index_of = {k: i for i, span in enumerate(found) for k in span['phrases']}
    shifted = [dict(p, start=moved(p['start'], index_of[k]), end=moved(p['end'], index_of[k]))
               for k, p in enumerate(phrases)]
    result = spans(loudness(bytes(output), rate), shifted)
    after_units = rates(result)
    middle, remaining = uneven(after_units)
    report = {'target_cps': round(target, 2), 'median_cps': round(middle, 2),
              'seconds_before': round(total, 3), 'seconds_after': round(len(output) / 2 / rate, 3),
              'range_before': [round(f(u['rate'] for u in units), 2) for f in (min, max)],
              'range_after': [round(f(u['rate'] for u in after_units), 2) for f in (min, max)],
              'stretches': [[''.join(result[i]['text'] for i in u['members']), round(u['rate'], 2)]
                            for u in after_units],
              'still_uneven': [''.join(result[i]['text'] for i in u['members']) for u in remaining],
              'hit_stretch_limit': limited,
              'late_onsets_fixed': late,
              'run_on': [s['text'] for s in found if len(s['phrases']) > 1]}
    return bytes(output), rate, new_words, report


def run(project, voice, out, ff, target=None):
    """Level the take in `voice` into the new folder `out` and return the report."""
    voice, out = Path(voice).resolve(), Path(out)
    if (out / 'voice.json').exists():
        fail(f'{out} 已有配音，请换一个目录')
    if not (voice / 'voice.json').is_file():
        fail('需要 voice.json（由 speak.py 或 transcribe.py 生成）')
    info = read_json(voice / 'voice.json')
    words = [(w, float(a), float(b)) for w, a, b in info['words']]
    # The configured speed is for synthesized speech; a real recording keeps its own.
    if not target and str(info.get('source', '')).startswith('doubao'):
        target = project['voice']['target_cps']
    pcm, rate, new_words, report = level(ff, resolve(voice, info['audio']), words, phrases_of(project, words), target)
    out.mkdir(parents=True, exist_ok=True)
    write_pcm(out / 'voice.wav', pcm, rate)
    info.update(audio='voice.wav', duration=len(pcm) / 2 / rate, words=new_words, pace=report)
    write_json(out / 'voice.json', info)
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--project', type=Path, required=True)
    p.add_argument('--voice', type=Path, required=True, help='含 voice.json 的配音目录')
    p.add_argument('--out', type=Path, required=True, help='匀速后的新配音目录')
    p.add_argument('--target', type=float, help='目标语速（字/秒），默认用 voice.target_cps')
    p.add_argument('--ffmpeg-dir')
    args = p.parse_args(argv)
    report = run(load_project(args.project), args.voice, args.out, FFmpeg(args.ffmpeg_dir), args.target)
    print(f"语速范围 {report['range_before']} → {report['range_after']} 字/秒，目标 {report['target_cps']}；"
          f"时长 {report['seconds_before']} → {report['seconds_after']} 秒")
    if report['still_uneven']:
        print(f'仍偏离超过 {TOLERANCE:.0%}，请试听，必要时改稿或重新合成:', ' / '.join(report['still_uneven']))
    if report['late_onsets_fixed']:
        print('句首时间戳偏晚，字幕和切镜已按实际起音校正:',
              ' / '.join(f'{text}（{lag} 秒）' for text, lag in report['late_onsets_fixed']))
    if report['run_on']:
        print('以下标点处原配音没有停顿，保持连读:', ' / '.join(report['run_on']))


if __name__ == '__main__':
    main()
