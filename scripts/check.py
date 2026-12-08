"""Technical QA of a rendered video. Listening and watching it through is still required."""
import argparse
import difflib
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from common import FFmpeg, is_photo, load_project, norm, read_json, shot_limits, spoken, write_json


def measure(ff, video):
    log = ff.run('-i', video, '-map', '0:a:0', '-af', 'ebur128=peak=true', '-f', 'null', '-', level='info')
    summary = log[log.rfind('Summary:'):]
    loud = re.search(r'I:\s+(-?[\d.]+) LUFS', summary)
    peak = re.search(r'Peak:\s+(-?[\d.]+|-inf) dBFS', summary)
    return (float(loud.group(1)) if loud else None), (float(peak.group(1)) if peak else None)


def black_spans(ff, video):
    log = ff.run('-i', video, '-an', '-vf', 'blackdetect=d=0.1:pix_th=0.05', '-f', 'null', '-', level='info')
    return re.findall(r'black_start:([\d.]+) black_end:([\d.]+)', log)


def pace_errors(pace, plan, duration):
    """A finished video must be about the target length with shots long enough to see."""
    errors = []
    if not pace['min_total'] <= duration <= pace['max_total']:
        errors.append(f"全片 {duration:.1f} 秒，应在 {pace['min_total']}–{pace['max_total']} 秒")
    short = []
    for number, shot in enumerate(plan['shots'], 1):
        source = shot.get('src', '')
        shortest = shot_limits(pace, source)[0]
        if shot['end'] - shot['start'] < shortest - (0.4 if is_photo(source) else 0.2):
            short.append(f"#{number} {shot['end'] - shot['start']:.2f}s（至少 {shortest}）")
    if short:
        errors.append(f"镜头太短看不清: {'、'.join(short)}")
    return errors


def inspect(project, out, ff, asr_model=None, device='cuda'):
    """Check the rendered video in `out`, write qa.json and return the report."""
    out = Path(out)
    plan = read_json(out / 'timeline.json')
    video = out / 'video.mp4'
    errors, warnings = [], list(plan.get('warnings', []))

    info = ff.probe(video)
    picture = next((s for s in info['streams'] if s['codec_type'] == 'video'), None)
    sound = next((s for s in info['streams'] if s['codec_type'] == 'audio'), None)
    if not picture or not sound:
        errors.append('缺少画面或声音流')
    else:
        want = project['video']
        if (picture['width'], picture['height']) != (want['width'], want['height']):
            errors.append(f"画幅 {picture['width']}x{picture['height']} 与配置不符")
        if picture['r_frame_rate'] != f"{want['fps']}/1":
            errors.append(f"帧率 {picture['r_frame_rate']} 与配置不符")
    duration = float(info['format']['duration'])
    if abs(duration - plan['duration']) > 0.15:
        errors.append(f"时长 {duration:.2f} 秒与时间轴 {plan['duration']:.2f} 秒不符")
    errors += pace_errors(project['pace'], plan, duration)
    ff.run('-xerror', '-i', video, '-f', 'null', '-')  # raises if the file cannot be fully decoded

    integrated, peak = measure(ff, video)
    audio = project['audio']
    if integrated is None or abs(integrated - audio['target_lufs']) > 1.5:
        warnings.append(f"响度 {integrated} LUFS，目标 {audio['target_lufs']}")
    if peak is None or peak > -0.5:
        errors.append(f'峰值 {peak} dBFS，有过载风险')
    blacks = black_spans(ff, video)
    if blacks:
        warnings.append(f'检测到黑场: {blacks}')
    limit = project['caption']['max_chars']
    long = [c['text'] for c in plan['captions'] if len(norm(c['text'])) > limit]
    if long:
        errors.append(f'字幕超长: {long}')

    # Measured by pace.py on the narration's own audio; the mixed film has music in its pauses.
    paced = plan.get('voice_pace') or {}
    if not paced:
        warnings.append('配音没有经过 pace.py 匀速处理')
    elif paced['still_uneven']:
        warnings.append(f"语速仍不匀: {'、'.join(paced['still_uneven'])}；试听，必要时重新合成")

    similarity = None
    if asr_model:
        from transcribe import words_of
        with TemporaryDirectory() as temp:
            wav = Path(temp) / 'narration.wav'
            ff.run('-i', out / 'narration.wav', '-ar', 16000, '-ac', 1, wav)
            words, _ = words_of(wav, asr_model, device, '以下是简体中文的旅游宣传旁白。')
        heard = norm(''.join(w for w, _, _ in words))
        expected = norm(''.join(map(spoken, project['segments'])))
        similarity = round(difflib.SequenceMatcher(None, expected, heard, autojunk=False).ratio(), 3)
        if similarity < 0.9:
            warnings.append(f'回听转写与文案相似度 {similarity}，请试听确认是否漏读、错读')

    report = {'passed': not errors, 'errors': errors, 'warnings': warnings, 'seconds': duration,
              'integrated_lufs': integrated, 'peak_dbfs': peak, 'asr_similarity': similarity,
              'shots': len(plan['shots']), 'captions': len(plan['captions']),
              'video_share': plan.get('video_share'),
              'chars_per_second_range': paced.get('range_after'), 'uneven_phrases': len(paced.get('still_uneven', [])),
              'manual_review': ['全程语速是否一致', '配音语气和地名读音', '配乐与人声平衡', '字幕是否遮挡主体', '素材与口播是否相符']}
    write_json(out / 'qa.json', report)
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--project', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True, help='render.py 的输出目录')
    p.add_argument('--asr-model', type=Path, help='可选：本地 faster-whisper 模型，回听检查漏读')
    p.add_argument('--device', default='cuda')
    p.add_argument('--ffmpeg-dir')
    args = p.parse_args(argv)
    report = inspect(load_project(args.project), args.out, FFmpeg(args.ffmpeg_dir), args.asr_model, args.device)
    for key in ('errors', 'warnings'):
        for item in report[key]:
            print(f'{key[:-1]}: {item}', file=sys.stderr)
    print('通过' if report['passed'] else '未通过',
          f"{report['seconds']:.2f}s {report['integrated_lufs']} LUFS {report['peak_dbfs']} dBFS")
    if report['errors']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
