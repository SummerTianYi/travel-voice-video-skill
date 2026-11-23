"""Render scene photos, captions and matching WAVs as a vertical MP4."""
import argparse, json, math, subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from PIL import Image, ImageDraw, ImageFont
from pydub import AudioSegment
p = argparse.ArgumentParser()
p.add_argument('--scenes', type=Path, required=True)
p.add_argument('--voice-dir', type=Path, required=True)
p.add_argument('--output', type=Path, required=True)
p.add_argument('--narration', type=Path, required=True)
p.add_argument('--font', type=Path, required=True)
p.add_argument('--width', type=int, default=720)
p.add_argument('--height', type=int, default=1080)
a = p.parse_args()
if a.width <= 0 or a.height <= 0 or a.width % 2 or a.height % 2: p.error('Dimensions must be positive even integers')
scenes = json.loads(a.scenes.read_text(encoding='utf-8'))
if not scenes: p.error('scene list is empty')
for dest in (a.output, a.narration): dest.resolve().parent.mkdir(parents=True, exist_ok=True)
font = ImageFont.truetype(str(a.font), max(24, round(a.width * 39 / 720)))
with TemporaryDirectory(prefix='travel_video_') as temp:
    folder = Path(temp)
    voices, durations = [], []
    for i, scene in enumerate(scenes):
        image = Image.open(a.scenes.parent/scene['image']).convert('RGB')
        if 'crop' in scene: image = image.crop(tuple(scene['crop']))
        scale = max(a.width/image.width, a.height/image.height)
        image = image.resize((math.ceil(image.width*scale), math.ceil(image.height*scale)), Image.Resampling.LANCZOS)
        x, y = (image.width-a.width)//2, (image.height-a.height)//2
        image = image.crop((x,y,x+a.width,y+a.height)).convert('RGBA')
        fog = Image.new('RGBA', image.size, (0,0,0,0)); draw = ImageDraw.Draw(fog)
        for yy in range(int(a.height*.76),a.height):
            draw.line((0,yy,a.width,yy), fill=(0,0,0,int(100*max(0,(yy-a.height*.76)/(a.height*.24))**1.8)))
        image = Image.alpha_composite(image,fog); draw = ImageDraw.Draw(image)
        text = scene['caption'].rstrip('。'); lines=[]; line=''
        for char in text:
            if line and draw.textlength(line+char,font=font)>a.width-62:
                lines.append(line); line=''
            line += char
        if line: lines.append(line)
        step = round(font.size*1.55); first = a.height-round(a.height*100/1080)-(len(lines)-1)*step
        for j, line in enumerate(lines):
            draw.text(((a.width-draw.textlength(line,font=font))/2,first+j*step),line,font=font,fill='white',stroke_width=3,stroke_fill=(7,18,27))
        image.convert('RGB').save(folder/f'frame_{i:02}.jpg',quality=91)
        voice = AudioSegment.from_wav(a.voice_dir/f'voice_{i:02}.wav').set_channels(1).set_frame_rate(22050)
        voice = AudioSegment.silent(duration=100,frame_rate=22050)+voice+AudioSegment.silent(duration=260,frame_rate=22050)
        voices.append(voice); durations.append(len(voice)/1000)
    sum(voices,AudioSegment.silent(duration=0,frame_rate=22050)).export(a.narration,format='wav')
    lines=['ffconcat version 1.0']
    for i,duration in enumerate(durations): lines += [f"file 'frame_{i:02}.jpg'",f'duration {duration:.4f}']
    lines += [f"file 'frame_{len(scenes)-1:02}.jpg'"]
    (folder/'frames.ffconcat').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    cmd=['ffmpeg','-y','-hide_banner','-loglevel','error','-safe','0','-f','concat','-i',str(folder/'frames.ffconcat'),
         '-i',str(a.narration),'-map','0:v:0','-map','1:a:0','-r','24','-c:v','libx264','-preset','ultrafast',
         '-crf','23','-pix_fmt','yuv420p','-c:a','aac','-b:a','128k','-ar','44100','-shortest','-movflags','+faststart',str(a.output)]
    subprocess.run(cmd,check=True)
    print(json.dumps({'video':str(a.output),'seconds_expected':sum(durations),'scenes':len(scenes)},ensure_ascii=False))
