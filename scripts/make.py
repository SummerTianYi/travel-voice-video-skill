"""One command from storyboard to checked video.

    make.py --project P/project.json          check pictures, draw the storyboard, show the voice cost
    make.py --project P/project.json --send   synthesize (or reuse), level, render, check

Output is deliberately short: read qa.json or timeline.json only when something needs explaining.
Every run keeps earlier versions (voice_vN, out_vN). The same script and voice reuse the take.
"""
import argparse
import re
from pathlib import Path

import check
import pace
import render
import speak
from common import FFmpeg, fail, load_project, read_json, settings


def next_folder(root, prefix):
    """One past the highest version already there, whatever suffix it carries."""
    found = [re.match(rf'{prefix}(\d+)', p.name) for p in root.glob(f'{prefix}*')]
    return root / f'{prefix}{max((int(m[1]) for m in found if m), default=0) + 1}'


def find_take(root, mark):
    """A take already paid for with exactly this request."""
    for record in sorted(root.glob('voice_v*/voice.json'), reverse=True):
        info = read_json(record)
        if info.get('fingerprint') == mark and 'pace' not in info and (record.parent / 'voice.wav').is_file():
            return record.parent
    return None


def show(title, items):
    if items:
        print(f'{title}:\n' + '\n'.join(f'  - {item}' for item in dict.fromkeys(items)))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--project', type=Path, required=True)
    p.add_argument('--send', action='store_true', help='出成片；需要新配音时把文案发给火山引擎并计费')
    p.add_argument('--retake', action='store_true', help='不复用已有配音，重新合成一版')
    p.add_argument('--voice', type=Path, help='直接用这个目录里的配音（真人录音等）')
    p.add_argument('--env-file', type=Path)
    p.add_argument('--direct', action='store_true', help='合成时不走环境代理')
    p.add_argument('--target', type=float, help='语速（字/秒）')
    p.add_argument('--no-listen', action='store_true', help='跳过本地转写回听')
    args = p.parse_args(argv)

    local, ff = settings(), FFmpeg()
    project, root = load_project(args.project), args.project.resolve().parent
    url, body = speak.build_request(project)
    take = args.voice or (None if args.retake else find_take(root, speak.fingerprint(url, body)))

    if not args.send:
        preview = root / 'preview'
        preview.mkdir(parents=True, exist_ok=True)
        plan = render.render(project, None, preview, ff, preview=True)
        print(f"分镜图: {preview / 'storyboard.jpg'}\n约 {plan['duration']:.0f} 秒，{len(plan['shots'])} 个镜头，"
              f"视频画面 {plan['video_share']:.0%}")
        print('配音: 复用已有，不产生费用' if take else
              f"配音: 计费约 {speak.billable_characters(body['text'])} 字符，尚未发送")
        show('提醒', [w for w in plan['warnings'] if not w.startswith('预览使用')])
        show('自动调整', plan['adjustments'])
        return

    if not take:
        take = next_folder(root, 'voice_v')
        log = speak.synthesize(project, take, args.env_file or local.get('env_file'), args.direct)
        if not log['ok']:
            fail(f"合成失败: HTTP {log.get('http_status')} {log.get('error', '')}")
    out = next_folder(root, 'out_v')
    out.mkdir(parents=True)
    paced = pace.run(project, take, out / 'voice', ff, args.target)
    plan = render.render(project, out / 'voice', out, ff)
    model = None if args.no_listen else local.get('whisper_model')
    report = check.inspect(project, out, ff, model, local.get('device', 'cuda'))

    print(f"成片: {out / 'video.mp4'}\n{report['seconds']:.1f} 秒，{report['shots']} 个镜头，视频画面 "
          f"{report['video_share']:.0%}，语速 {paced['range_after'][0]}–{paced['range_after'][1]} 字/秒")
    heard = f"，回听相似度 {report['asr_similarity']}" if report['asr_similarity'] is not None else '，未做回听'
    print(f"质检{'通过' if report['passed'] else '未通过'}{heard}\n分镜图: {out / 'storyboard.jpg'}")
    show('错误', report['errors'])
    show('提醒', report['warnings'])
    show('自动调整', plan['adjustments'])
    if paced['still_uneven'] or paced['hit_stretch_limit']:
        print('这版配音有段落快慢偏差过大，试听后可加 --retake 重新合成')
    if report['errors']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
