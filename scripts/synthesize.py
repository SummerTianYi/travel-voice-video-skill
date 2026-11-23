"""Run a local GPT-SoVITS v2Pro checkout against a JSON scene list."""
import argparse, json, os, sys
from pathlib import Path
p = argparse.ArgumentParser()
p.add_argument('--repo', type=Path, required=True)
p.add_argument('--scenes', type=Path, required=True)
p.add_argument('--reference', type=Path, required=True)
p.add_argument('--prompt', required=True)
p.add_argument('--out', type=Path, required=True)
p.add_argument('--device', default='cuda')
a = p.parse_args()
repo, reference, out = a.repo.resolve(), a.reference.resolve(), a.out.resolve()
scenes = json.loads(a.scenes.read_text(encoding='utf-8'))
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
for i, scene in enumerate(scenes):
    req = {'text':scene['caption'], 'text_lang':'zh', 'ref_audio_path':str(reference),
           'prompt_text':a.prompt, 'prompt_lang':'zh', 'text_split_method':'cut0',
           'batch_size':1, 'speed_factor':1.0, 'fragment_interval':0.15, 'seed':42}
    sr, samples = next(model.run(req))
    if len(samples) < sr * 0.3: raise ValueError(f'Segment {i} is too short')
    sf.write(str(out/f'voice_{i:02}.wav'), samples, sr)
    print(f'{i}: {len(samples)/sr:.2f}s', flush=True)
