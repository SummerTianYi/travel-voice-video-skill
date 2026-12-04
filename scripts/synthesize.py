"""Run a local GPT-SoVITS v2Pro checkout against a project.json or a legacy scene list.

Writes voice_00.wav, voice_01.wav … (one per segment); render.py --voice accepts that folder.
"""
import argparse, os, sys
from pathlib import Path
from common import fail, read_json

def segments_of(args):
    data = read_json(args.project or args.scenes)
    items = data['segments'] if args.project else data
    # 'speak' overrides the on-screen text, e.g. to respell a place name for pronunciation.
    return [item.get('speak') or item.get('text') or item['caption'] for item in items]

def main():
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument('--project', type=Path)
    source.add_argument('--scenes', type=Path)
    p.add_argument('--repo', type=Path, required=True)
    p.add_argument('--reference', type=Path, required=True)
    p.add_argument('--prompt', required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--device', default='cuda')
    p.add_argument('--speed', type=float, default=1.0)
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--only', type=int, nargs='+', help='只重做这些段（从 0 开始）')
    p.add_argument('--overwrite', action='store_true')
    a = p.parse_args()
    repo, reference, out = a.repo.resolve(), a.reference.resolve(), a.out.resolve()
    texts = segments_of(a)
    wanted = a.only if a.only is not None else range(len(texts))
    if any(not 0 <= i < len(texts) for i in wanted): fail('--only 超出段落范围')
    if not a.overwrite:
        wanted = [i for i in wanted if not (out/f'voice_{i:02}.wav').exists()]
    if not wanted:
        print('没有需要合成的段落（已存在的保留；重做请加 --overwrite）'); return
    os.chdir(repo)
    sys.path[:0] = [str(repo), str(repo/'GPT_SoVITS')]
    import soundfile as sf
    import torch, torchaudio
    def load_wav(path, *args, **kwargs):
        data, sr = sf.read(path, dtype='float32', always_2d=True)
        return torch.from_numpy(data.T.copy()), sr
    torchaudio.load = load_wav
    from GPT_SoVITS.TTS_infer_pack.TTS import TTS, TTS_Config
    base = 'GPT_SoVITS/pretrained_models/'
    config = {'custom': {'device': a.device, 'is_half': a.device.startswith('cuda'), 'version':'v2Pro',
        't2s_weights_path':base+'s1v3.ckpt', 'vits_weights_path':base+'v2Pro/s2Gv2Pro.pth',
        'bert_base_path':base+'chinese-roberta-wwm-ext-large', 'cnhuhbert_base_path':base+'chinese-hubert-base'}}
    for key in ('t2s_weights_path','vits_weights_path','bert_base_path','cnhuhbert_base_path'):
        if not Path(config['custom'][key]).exists(): raise FileNotFoundError(config['custom'][key])
    model = TTS(TTS_Config(config))
    out.mkdir(parents=True, exist_ok=True)
    for i in wanted:
        req = {'text':texts[i], 'text_lang':'zh', 'ref_audio_path':str(reference),
               'prompt_text':a.prompt, 'prompt_lang':'zh', 'text_split_method':'cut0',
               'batch_size':1, 'speed_factor':a.speed, 'fragment_interval':0.15, 'seed':a.seed}
        sr, samples = next(model.run(req))
        if len(samples) < sr * 0.3: raise ValueError(f'Segment {i} is too short')
        sf.write(str(out/f'voice_{i:02}.wav'), samples, sr)
        print(f'{i}: {len(samples)/sr:.2f}s', flush=True)

if __name__ == '__main__':
    main()
