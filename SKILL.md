---
name: travel-voice-video
description: 制作或调整景点图片、同步中文字幕和 GPT-SoVITS 中文配音组成的竖屏旅游短视频；适用于需要本地参考音色合成和多个画幅版本的任务。
---

# 旅游图片配音视频

根据用户提供的文案、景点图片和有权使用的参考音频制作可播放成片。优先复用现有工程；默认使用 **2:3、720×1080**，其他画幅遵循用户要求。画面居中铺满，仅叠加简洁字幕，不新增边框、卡片或装饰。保留文字原意，不捏造价格、行程或地点。

需要学习旅游参考片的开场、镜头节奏、字幕和结尾时，查看[旅游短视频制作 SOP](references/travel-short-video-sop.md)。

## 流程

1. 检查素材、使用权限、依赖与现有工程。参考音频如来自他人且使用或复刻授权不明，先确认；已有授权不重复询问。拼图已有水印、标签、箭头无法被简单裁切保证移除，检查并如实说明。
2. 参考音频选取 3–10 秒连续、清晰、单人语音，精确转写其原文；背景音乐可能降低相似度。使用本地 GPT-SoVITS 实际合成，不把普通 TTS 冒称克隆。推理不等于微调，也不保证音色相似。试听检查、必要时调整参考片段与整句切分；用户需要比较时保留旧版并生成同文案 A/B。
3. 为每句准备一个景点图片，字幕跟随该句 WAV 时长；居中裁切画面并检查主体、字幕和原图文字的碰撞。默认不叠加背景音乐。可调整尺寸制作多个版本。
4. 输出 MP4、完整配音 WAV 和简短报告；以 ffprobe 确认尺寸、时长、编码，以 ffmpeg 全片解码验证，并人工播放或说明未能完成的听辨。核对字幕、景点发音和同步；如条件限制未能验证，明确说明。说明模型、实际外部服务成本和素材限制。

## 可复用脚本

脚本依赖 Python、Pillow、pydub、FFmpeg/ffprobe 及可显示中文的字体。语音推理另外需要可用的 GPT-SoVITS checkout、其 Python 环境、v2Pro 预训练权重与相关依赖；脚本不下载模型、不安装依赖、不上传素材。设备可选 cuda 或 cpu。

准备 UTF-8 scenes.json，是对象数组，每项必须有 image（相对 JSON 路径或绝对路径）和 caption；可选 crop 为源图像素坐标 [left, top, right, bottom]。顺序决定音频和镜头顺序：

    [{"image":"photos/old-town.jpg","caption":"第一天，漫步古城。","crop":[0,0,600,800]}]

先使用对应环境运行（以下为示意；参考文本须与录音实际内容一致）：

    python scripts/synthesize.py --repo GPT_SOVITS_CHECKOUT --scenes scenes.json --reference reference.wav --prompt "参考音频的准确文字" --out voices
    python scripts/render.py --scenes scenes.json --voice-dir voices --font CHINESE_FONT --output video.mp4 --narration narration.wav

render.py 支持 --width 和 --height，默认为 720×1080；音频文件依次命名 voice_00.wav、voice_01.wav。输出会覆盖同名文件；先选定不会覆盖用户数据的路径。切图、转写、听辨和时长调整应根据实际素材完成，不能以脚本通过代替最终验收。
