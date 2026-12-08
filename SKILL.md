---
name: travel-voice-video
description: 为旅行社制作或调整竖屏旅游宣传短视频：按分镜表剪辑视频和照片，用豆包语音合成 3.0、本地 GPT-SoVITS 或真人录音配音，生成同步字幕、顶部资质标注、配乐混音和多种画幅成片。适用于旅游线路推广、景点混剪、图片配音视频。
---

# 旅行社宣传短视频

顺序固定为 **逐个看素材 → 先排视频 → 按能用的画面写文案 → 合成配音 → 按配音排字幕和镜头 → 混音导出 → 验收**。有什么画面讲什么内容，配音决定每句话从哪里开始和结束。

默认 **9:16、1080×1920、30fps、30–40 秒**，其他按用户要求。目标是一次出成品，客户不用再改：

- **视频为主，图片补缺。** 视频画面占比越高越好，理想的成片整条都是视频接起来的；只有这句话没有可用视频时才用图片。
- **句句有图。** 没有合格画面的地点、美食、卖点不写进文案；不出“待补”占位图，不用无关或别处画面顶替。
- **图片只平移，不缩放。** 横图从左往右，竖图从上往下，匀速、慢速。
- **不捏造**价格、团期、行程、地点或服务承诺。沿用用户已确认的稿件；稿件里有内容缺画面时先说明，不自行留空。

按需阅读：

- [素材收集与广告合规](references/intake-and-compliance.md)：开工前。
- [旅游短视频制作 SOP](references/travel-short-video-sop.md)：写稿、分镜、节奏、版式和验收参数。
- [豆包语音合成 3.0](references/volcengine-tts.md)：调用火山引擎配音或排查错误时。

## 流程

1. **取素材和行程。** 客户给的是海报或二维码时，打开二维码指向的页面，下载页面里的**全部视频和动图**以及图片原文件，并读完整行程页。海报和行程页的价格、必须另付的费用、包含项目有出入时，以完整的行程页为准并告诉用户。素材放项目目录，不放进本仓库。
2. **逐个看素材并登记。** 运行 `materials.py` 生成 `materials.json`、缩略图总览和每段视频的时间轴总览（`materials_clipN.jpg`），然后**打开每一张图、每一份时间轴看**（文件名和页面小标题经常对不上，缩略图看不清水印），填写：
   - `usable`：带图库、媒体、点评或个人水印的、带大字的海报、截图、拼图、糊到看不清的填 `false`，写明 `reason`。裁掉水印也不能用。
   - `shows`：画面里**实际看得到**的东西，如 `["广州塔", "夜景"]`。认不出是哪里就只写看得到的内容（“古城楼”），不猜地名。
   - 视频按内容分段登记：`parts: [{"from": 0, "to": 5, "shows": ["泳池"]}]`。超过 8 秒的视频必须分段；开门、晃动、对焦、转场这些不好看的秒数不要登记进去。
3. **先排视频，再写文案。** 先看手上有哪些可用视频片段，文案优先讲这些内容；一句话下面可以放两个视频镜头（`says` 相同），节奏更快。这句话没有可用视频时才用图片，脚本发现“有视频却用了图”会拒绝。参照 [project.example.json](examples/project.example.json)。每个镜头用 `says` 写明它配的是哪几个字，`says` 里要包含该素材 `shows` 中的词。开场和结尾两段可标 `general`（概括、咨询、费用提示），里面不点具体地名和项目。
4. **先看预览。** `--preview` 会拦下对不上的句子和不能用的素材，并出分镜缩略图。逐格看缩略图确认画面就是字幕说的东西，改到没有节奏提醒再付费合成。
5. **配音。** 三选一，见下。首次把文案发给外部配音服务前，向用户说明服务和费用并确认。配音完成后**一律先做匀速处理**，渲染用匀速后的目录：全片语速保持一致，开头不能慢条斯理、进入介绍后突然变快。
6. **渲染与质检。** 运行 `render.py` 和 `check.py`，质检未通过就改文案或镜头后重做，再完整看听一遍。
7. **交付。** 成片、SRT、旁白 WAV、分镜缩略图、`qa.json`，说明视频画面占比（`qa.json` 的 `video_share`）、哪些内容因为没有视频用了图片，以及配音服务、费用依据、素材限制和未验证项。

## 命令

依赖见 `requirements.txt`，另需带 libass 的 FFmpeg/ffprobe（在 PATH，或设 `FFMPEG_DIR` / `--ffmpeg-dir`）。脚本不安装依赖、不下载模型。

    python scripts/materials.py --dir P/media --out P/materials.json --font FONT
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
| `materials` | `materials.json` 的路径（必填） |
| `video` | `width` `height` `fps` `tail`（末尾留白秒数） |
| `voice` | `voice_id` `speed` `silence_duration` `instructions` `pronunciations` `uniform_pace`（默认开，在语气指令里要求匀速）（仅豆包） |
| `caption` | `font_file`（必填）`size` `center_y` `max_chars`；字号按 1080 宽计 |
| `watermark` | `lines`（旅行社全称、许可证号等，按客户资料原样填写）`size` `center_y` `font_file` |
| `audio` | `music` `music_start` `music_below_voice_db` `duck` `target_lufs` `true_peak` |
| `pace` | 视频镜头 `min_shot` `max_shot`（1–2.5 秒），图片镜头 `min_photo` `max_photo`（2.5–3.5 秒），全片 `min_total` `max_total`；全片超出范围或镜头明显过短，质检不通过 |
| `segments[]` | `text` 字幕原文；`general` 仅限开场和结尾；`speak` 仅在需要改读法时填；`captions` 手动断句；`shots[]` |
| `shots[]` | `src`；`says` 对应的文字；视频 `in` 入点；`focus` [x,y] 裁切或平移的中心；`at` `duration` `weight` 手动调时间；照片 `motion` pan（默认）/still、`crop`；`fit` blur（清晰窗口加模糊衬底，配 `box_ratio` `box_y`）/cover（铺满）：照片和横屏视频默认 blur，竖屏视频默认 cover；`note` |

- 镜头从点到它的那个短句开头切入，顺序要和文案一致；`says` 相同的镜头平分时间。
- 窗口比例：横图和横屏视频 3:4，竖图 1:1。横屏视频主体被两侧裁掉时设 `box_ratio: 1.0`。放大超过 2.5 倍提醒，超过 4 倍拒绝。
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
