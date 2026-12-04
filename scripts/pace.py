"""Even out the speaking rate of a finished narration, phrase by phrase, keeping word timestamps in step.

TTS often reads the opening slowly and lists quickly. This measures characters per second for each phrase,
time-stretches (pitch preserved) towards one target and caps long pauses. The source voice is not changed.
"""
import argparse
import re
import statistics
import wave
from array import array
from pathlib import Path
from tempfile import TemporaryDirectory

import timeline as tl
from common import FFmpeg, fail, load_project, norm, read_json, resolve, script_text, write_json

TOLERANCE = 0.15            # a phrase further than this from the median counts as uneven
MIN_CHARS = 4               # shorter phrases are measured together with a neighbour
LIMITS = (0.75, 1.35)       # beyond this, stretching becomes audible: re-synthesize instead
PAUSE_LIST, PAUSE_COMMA, PAUSE_STOP = 0.3, 0.22, 0.35   # longest pause kept after 、 / ， / 。
FRAME = 0.01                # analysis step for finding silence
QUIET = 0.01                # a frame below this share of the loudest frame is silence (-40 dB)
MARGIN = 0.03               # quiet audio kept around speech so that soft onsets and tails survive
PAD = 0.1                   # silence fed to the stretcher so that it does not swallow the tail
STOPS = '。？！?!.'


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
                      'pause': PAUSE_STOP if any(c in STOPS for c in clause) else PAUSE_LIST if '、' in clause else PAUSE_COMMA})
        position += size
    return found


def read_pcm(path):
    with wave.open(str(path), 'rb') as source:
        return source.readframes(source.getnframes()), source.getframerate()


def loudness(pcm, rate):
    """RMS of each analysis frame of 16-bit mono PCM."""
    samples = array('h', pcm)
    size = round(rate * FRAME)
    return [(sum(x * x for x in samples[i:i + size]) / len(samples[i:i + size])) ** 0.5
            for i in range(0, len(samples), size)]


def cut_points(frames, phrases):
    """Cut between neighbouring phrases at the quietest frame near their timestamps; nothing is dropped."""
    cuts = [0]
    for left, right in zip(phrases, phrases[1:]):
        low = max(cuts[-1] + 1, int((left['end'] - 0.08) / FRAME))
        high = min(len(frames) - 1, max(low, int((max(right['start'], left['end']) + 0.08) / FRAME)))
        quietest = min(frames[low:high + 1])
        calm = [i for i in range(low, high + 1) if frames[i] <= quietest * 1.5 + 1]
        cuts.append(calm[len(calm) // 2])
    return cuts + [len(frames)]


def voiced(frames, first, last, threshold):
    """Frame range holding speech between two cuts."""
    loud = [i for i in range(first, last) if frames[i] > threshold]
    if not loud:
        return first, last
    margin = round(MARGIN / FRAME)
    return max(first, loud[0] - margin), min(last, loud[-1] + 1 + margin)


def stretch(ff, work, pcm, rate, factor, threshold):
    with wave.open(str(work / 'piece.wav'), 'wb') as piece:
        piece.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        piece.writeframes(pcm + b'\0\0' * round(PAD * rate))
    ff.run('-i', work / 'piece.wav', '-af', f'atempo={factor:.4f}', '-c:a', 'pcm_s16le', work / 'out.wav')
    out, _ = read_pcm(work / 'out.wav')
    frames = loudness(out, rate)
    loud = [i for i, value in enumerate(frames) if value > threshold]
    needed = (loud[-1] + 1) * round(rate * FRAME) * 2 if loud else 0
    return out[:max(needed, round(len(pcm) / 2 / factor) * 2)]


def level(ff, audio, words, phrases, target=None):
    """Return (pcm, rate, new_words, report)."""
    with TemporaryDirectory(prefix='pace_') as temp:
        work = Path(temp)
        ff.run('-i', audio, '-ac', 1, '-c:a', 'pcm_s16le', work / 'source.wav')
        pcm, rate = read_pcm(work / 'source.wav')
        total = len(pcm) / 2 / rate
        units = measure([(p['chars'], p['start'], p['end']) for p in phrases])
        target = target or statistics.median(u['rate'] for u in units)
        factor, limited = {}, []
        for unit in units:
            wanted = target / unit['rate']
            used = min(max(wanted, LIMITS[0]), LIMITS[1])
            if abs(used - wanted) > 1e-6:
                limited.append(''.join(phrases[i]['text'] for i in unit['members']))
            for i in unit['members']:
                factor[i] = used

        frames = loudness(pcm, rate)
        threshold = max(frames) * QUIET
        cuts = cut_points(frames, phrases)
        cores = [voiced(frames, a, b, threshold) for a, b in zip(cuts, cuts[1:])]
        output, pieces, clock = bytearray(), [], 0.0
        for i, phrase in enumerate(phrases):
            begin, finish = cores[i][0] * FRAME, min(cores[i][1] * FRAME, total)
            part = pcm[round(begin * rate) * 2:round(finish * rate) * 2]
            stretched = stretch(ff, work, part, rate, factor[i], threshold)
            length = len(stretched) / 2 / rate
            pieces.append((begin, finish, clock, length))
            output += stretched
            clock += length
            if i + 1 < len(phrases):
                # Silence is only ever shortened; the margins already kept count towards the pause.
                gap = cores[i + 1][0] * FRAME - finish
                silence = round(max(min(gap, phrase['pause'] - 2 * MARGIN), 0) * rate)
                output += b'\0\0' * silence
                clock += silence / rate

        def moved(moment, index):
            begin, finish, start, length = pieces[index]
            return start + min(max(moment - begin, 0), finish - begin) * length / max(finish - begin, 1e-6)

        def holder(moment):
            return next((k for k, cut in enumerate(cuts[1:]) if moment <= cut * FRAME), len(pieces) - 1)

        new_words = []
        for word, start, end in words:
            index = holder((start + end) / 2)   # both ends stay in the phrase holding the middle of the word
            a, b = moved(start, index), moved(end, index)
            new_words.append((word, round(a, 3), round(max(b, a + 0.01), 3)))
    after = [(p['chars'], moved(p['start'], i), moved(p['end'], i)) for i, p in enumerate(phrases)]
    _, remaining = uneven(measure(after))
    before_rates = [u['rate'] for u in units]
    after_rates = [u['rate'] for u in measure(after)]
    report = {'target_cps': round(target, 2), 'seconds_before': round(total, 3), 'seconds_after': round(clock, 3),
              'range_before': [round(min(before_rates), 2), round(max(before_rates), 2)],
              'range_after': [round(min(after_rates), 2), round(max(after_rates), 2)],
              'still_uneven': [''.join(phrases[i]['text'] for i in u['members']) for u in remaining],
              'hit_stretch_limit': limited}
    return bytes(output), rate, new_words, report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--project', type=Path, required=True)
    p.add_argument('--voice', type=Path, required=True, help='含 voice.json 的配音目录')
    p.add_argument('--out', type=Path, required=True, help='匀速后的新配音目录')
    p.add_argument('--target', type=float, help='目标语速（字/秒），默认取各短句中位数')
    p.add_argument('--ffmpeg-dir')
    args = p.parse_args(argv)
    if (args.out / 'voice.json').exists():
        fail(f'{args.out} 已有配音，请换一个目录')
    if not (args.voice / 'voice.json').is_file():
        fail('需要 voice.json（由 speak.py 或 transcribe.py 生成）')
    project = load_project(args.project)
    info = read_json(args.voice / 'voice.json')
    words = [(w, float(a), float(b)) for w, a, b in info['words']]
    pcm, rate, new_words, report = level(FFmpeg(args.ffmpeg_dir), resolve(args.voice.resolve(), info['audio']),
                                         words, phrases_of(project, words), args.target)
    args.out.mkdir(parents=True, exist_ok=True)
    with wave.open(str(args.out / 'voice.wav'), 'wb') as target:
        target.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        target.writeframes(pcm)
    info.update(audio='voice.wav', duration=len(pcm) / 2 / rate, words=new_words, pace=report)
    write_json(args.out / 'voice.json', info)
    print(f"语速范围 {report['range_before']} → {report['range_after']} 字/秒，目标 {report['target_cps']}；"
          f"时长 {report['seconds_before']} → {report['seconds_after']} 秒")
    if report['still_uneven']:
        print('仍偏离超过 15%，请试听，必要时改稿或重新合成:', ' / '.join(report['still_uneven']))


if __name__ == '__main__':
    main()
