---
name: travel-voice-video
description: 为旅行社制作或调整竖屏旅游宣传短视频：按分镜表剪辑视频和照片，用豆包语音合成 3.0、本地 GPT-SoVITS 或真人录音配音，生成同步字幕、顶部资质标注、配乐混音和多种画幅成片。适用于旅游线路推广、景点混剪、图片配音视频。
---

# 旅行社宣传短视频

顺序固定为 **核对素材和行程 → 确定文案 → 合成配音 → 按配音排字幕和镜头 → 混音导出 → 验收**。文案决定讲什么，配音决定每句话从哪里开始和结束，画面随讲述推进。

默认 **9:16、1080×1920、30fps**，其他画幅按用户要求。沿用已确认的稿件；不捏造价格、团期、行程、地点或服务承诺。

按需阅读：

- [素材收集与广告合规](references/intake-and-compliance.md)：开工前。
- [旅游短视频制作 SOP](references/travel-short-video-sop.md)：写稿、分镜、节奏、版式和验收参数。
- [豆包语音合成 3.0](references/volcengine-tts.md)：调用火山引擎配音或排查错误时。

## 流程

1. **核对输入。** 检查行程资料、素材时长与画幅、使用授权、肖像和配乐版权。缺会改变内容的信息时再问。
2. **建项目目录。** 参照 [project.example.json](examples/project.example.json) 写 `project.json`：每段一句旁白，挂一个或多个镜头。素材放项目目录，不放进本仓库。
3. **先看预览。** `--preview` 用估算时间出分镜缩略图，让用户在付费合成前确认画面。
4. **配音。** 三选一，见下。首次把文案发给外部配音服务前，向用户说明服务和费用并确认。配音完成后**一律先做匀速处理**，渲染用匀速后的目录：全片语速保持一致，开头不能慢条斯理、进入介绍后突然变快。
5. **渲染与质检。** 运行 `render.py` 和 `check.py`，再完整看听一遍。
6. **交付。** 成片、SRT、旁白 WAV、分镜缩略图、`qa.json`，说明配音服务、费用依据、素材限制和未验证项。

## 命令

依赖见 `requirements.txt`，另需带 libass 的 FFmpeg/ffprobe（在 PATH，或设 `FFMPEG_DIR` / `--ffmpeg-dir`）。脚本不安装依赖、不下载模型。

    python scripts/render.py --project P/project.json --out P/preview --preview

    # A. 豆包语音合成 3.0：不带 --confirm-send 只显示将发送的内容和计费字符
    python scripts/speak.py --project P/project.json --out P/voice_v1 --env-file P/.env
    python scripts/speak.py --project P/project.json --out P/voice_v1 --env-file P/.env --confirm-send

    # B. 本地 GPT-SoVITS：逐段生成 voice_00.wav…，可用 --only 2 --overwrite 单段重做
    python scripts/synthesize.py --project P/project.json --repo GPT_SOVITS --reference ref.wav --prompt "参考音频逐字文本" --out P/voice_v1

    # C. 真人整段录音：用本地 faster-whisper 取时间戳
    python scripts/transcribe.py --audio narration.wav --model WHISPER_MODEL_DIR --out P/voice_v1

    # 匀速处理（本地、不重新计费、不改原配音）
    python scripts/pace.py --project P/project.json --voice P/voice_v1 --out P/voice_v1_paced

    python scripts/render.py --project P/project.json --voice P/voice_v1_paced --out P/out_v1
    python scripts/check.py --project P/project.json --out P/out_v1 --asr-model WHISPER_MODEL_DIR

输出目录非空时脚本拒绝覆盖。保留旧版时换新目录。改画面、字幕样式或配乐时复用已有配音目录，不重新合成。逐段 WAV（方式 B）没有 `voice.json`，先用 `transcribe.py` 对合成后的整段旁白（某次渲染输出的 `narration.wav`）取时间戳，再做匀速处理。

## project.json

| 位置 | 字段 |
|---|---|
| `video` | `width` `height` `fps` `tail`（末尾留白秒数） |
| `voice` | `voice_id` `speed` `silence_duration` `instructions` `pronunciations` `uniform_pace`（默认开，在语气指令里要求匀速）（仅豆包） |
| `caption` | `font_file`（必填）`size` `center_y` `max_chars`；字号按 1080 宽计 |
| `watermark` | `lines`（旅行社全称、许可证号等，按客户资料原样填写）`size` `center_y` `font_file` |
| `audio` | `music` `music_start` `music_below_voice_db` `duck` `target_lufs` `true_peak` |
| `pace` | `min_shot` `max_shot`（超出只提醒） |
| `segments[]` | `text` 字幕原文；`speak` 仅在需要改读法时填；`captions` 手动断句；`shots[]` |
| `shots[]` | `src`；视频 `in` 入点；`focus` [x,y] 裁切焦点；`at` 讲到该词时切入；`duration` 或 `weight`；照片 `zoom` in/out/none、`crop`；`fit` cover（默认铺满）/blur（清晰主体加模糊衬底，配 `box_ratio` `box_y`）；`note` |

- 没写 `at`/`duration` 的镜头平分该段时间。点名景点时，每个地点一个镜头并写 `at`。
- 地名读音优先用 `voice.pronunciations`。`speak` 尽量与 `text` 等长，否则时间按比例映射。
- 逐段 WAV（方式 B）段内字幕时间按字数估算，需试看同步。

## 旧版用法

仍支持 `scenes.json`（`image`、`caption`、可选 `crop`、`speak`）：

    python scripts/render.py --scenes scenes.json --voice-dir voices --font FONT --output video.mp4 --narration narration.wav

默认画幅现为 1080×1920；需要旧的 2:3 时加 `--width 720 --height 1080`。长句会自动拆成多条字幕。

## 边界

- Key 只从环境变量或本地 `.env` 读取，不写入仓库、日志或回复。
- 参考音频来自他人且复刻授权不明时先确认。普通 TTS 不称为声音克隆。
- 字体、配乐、素材和肖像需有商业使用授权。
- 脚本通过不等于验收完成。无法试听时明确写“听感未验证”。
