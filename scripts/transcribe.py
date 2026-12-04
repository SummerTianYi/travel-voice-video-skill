"""Get word timestamps for a recorded narration with a local faster-whisper model.

Writes OUT/voice.wav and OUT/voice.json for render.py --voice. Nothing is uploaded or downloaded.
"""
import argparse
import shutil
from pathlib import Path

from common import fail, write_json


def words_of(audio, model_path, device='cuda', prompt=None):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        fail('需要 faster-whisper（只在转写和回听检查时使用）')
    compute = 'int8_float16' if device == 'cuda' else 'int8'
    model = WhisperModel(str(model_path), device=device, compute_type=compute, local_files_only=True)
    segments, info = model.transcribe(str(audio), language='zh', word_timestamps=True, initial_prompt=prompt)
    words = [(w.word.strip(), round(w.start, 3), round(w.end, 3)) for s in segments for w in s.words]
    return words, info.duration


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--audio', type=Path, required=True, help='WAV 录音')
    p.add_argument('--model', type=Path, required=True, help='本地 faster-whisper 模型目录')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--device', default='cuda')
    args = p.parse_args(argv)
    if args.audio.suffix.lower() != '.wav':
        fail('请先用 ffmpeg 转成 WAV')
    if (args.out / 'voice.json').exists():
        fail(f'{args.out} 已有 voice.json，请换一个目录')
    words, duration = words_of(args.audio, args.model, args.device, '以下是简体中文的旅游宣传旁白。')
    args.out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(args.audio, args.out / 'voice.wav')
    write_json(args.out / 'voice.json', {'audio': 'voice.wav', 'duration': duration, 'words': words,
                                         'source': 'faster-whisper'})
    print(''.join(w for w, _, _ in words))


if __name__ == '__main__':
    main()
