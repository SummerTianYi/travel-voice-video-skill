---
name: travel-voice-video
description: 为旅行社制作或调整竖屏旅游宣传短视频：按分镜表剪辑视频和照片，用豆包语音合成 3.0、本地 GPT-SoVITS 或真人录音配音，生成同步字幕、顶部资质标注、配乐混音和多种画幅成片。适用于旅游线路推广、景点混剪、图片配音视频。
---

# 旅行社宣传短视频

顺序固定为 **取素材 → 认素材 → 按能用的画面写文案和分镜 → 预览 → 出片 → 验收**。有什么画面讲什么内容，配音决定每句话从哪里开始和结束。

默认 **9:16、1080×1920、30fps、30–40 秒**，其他按用户要求。目标是一次出成品，客户不用再改：

- **视频为主，图片补缺。** 视频画面占比越高越好；只有这句话没有可用视频时才用图片。
- **句句有图。** 没有合格画面的地点、美食、卖点不写进文案；不出“待补”占位图，不用无关或别处画面顶替。
- **图片只平移，不缩放。** 横图左右移、竖图上下移，方向逐张随机，匀速、慢速。
- **全程匀速。** 开头不能慢条斯理、进入介绍后突然变快（脚本处理，试听确认）。
- **不捏造**价格、团期、行程、地点或服务承诺。沿用用户已确认的稿件；稿件里有内容缺画面时先说明。

## 少花用量

- 一条视频开一个新会话。
- 先读本机配置 `~/.travel-voice-video.json`，用里面的 `python` 运行脚本；工具、模型、字体、配乐、Key 文件的位置脚本会自己从里面取，不用到处找。没有这个文件时按“本机配置”建一次。
- 正常制作不读 `scripts/` 源码，命令输出就是结果；报错信息已说明怎么改。不手写取景起点、权重、渲染或检查脚本。
- 多张图要看时，在同一条消息里一起打开。
- 按需阅读：[素材收集与广告合规](references/intake-and-compliance.md)（新客户开工前）、[制作 SOP](references/travel-short-video-sop.md)（调版式、声音、节奏参数时）、[豆包语音合成](references/volcengine-tts.md)（合成报错时）。

## 流程

1. **取素材和行程。** 客户给的是海报或二维码时，打开二维码指向的页面，下载页面里的**全部视频和动图**以及图片原文件，并读完整行程页。价格、另付费用、包含项目有出入时以完整行程页为准并告诉用户。素材放项目目录 `P/media`，不放进本仓库。
2. **认素材。**
   `python scripts/materials.py --dir P/media --out P/materials.json`
   打开它列出的**每一张**总览图和视频时间轴（认过的素材不再列出）。总览图下方四格是放大的左下、右下、右上和中央，专门看水印。把结论一次写进 `P/notes.txt`，再
   `python scripts/materials.py --apply P/notes.txt --out P/materials.json`

       3 ok 广州塔,夜景               可用，写画面里实际看得到的东西
       4 no 图库水印                  不可用，写原因
       11 ok 0-5:泳池; 7-11.8:客房    视频按内容分段，只写好看的秒数

   带图库、媒体、点评或个人水印的、带大字的海报、截图、拼图、糊到看不清的一律 `no`，裁掉水印也不能用。认不出地点就只写看得到的内容（“古城楼”），不猜。超过 8 秒的视频必须分段；开门、晃动、对焦、黑边、转场的秒数不写进去（时间轴上红色时间标是画面切换处）。
3. **写文案和分镜** `P/project.json`，参照 [project.example.json](examples/project.example.json)，只写与默认不同的项。
   - 全文约 120–170 字：开场一句点出目的地和看点；主体一个短句讲一样看得到的东西；结尾讲必须另付的费用和咨询。开场和结尾可标 `general`，里面不点具体地名和项目。
   - 每个短句约 10–13 字：放两个视频镜头（`says` 相同），或一张图片（11 字以上）。不要把四五样东西用顿号连着报。
   - 先安排有视频的内容。每个镜头写 `src` 和 `says`（对应的几个字，要包含素材标签里的词）。取景起点和时长由脚本排。
   - 默认不报价格；有必须另付的费用时写明“另付”。
4. **预览。** `python scripts/make.py --project P/project.json`
   不发送、不计费。按提示把问题一次改完，看一遍分镜图确认画面就是字幕说的东西。
5. **出片。** 首次把文案发给外部配音服务前，向用户说明服务和费用并确认。
   `python scripts/make.py --project P/project.json --send`
   依次合成（同样的文案复用已有配音，不重复计费）、匀速、渲染、质检、回听，结果在 `P/out_vN`。只改画面时直接再运行一次；提示快慢偏差过大时加 `--retake`。看一遍成片分镜图。
6. **交付。** 成片、SRT、旁白、分镜图、`qa.json`；说明视频画面占比、哪些内容因为没有视频用了图片、质检提醒、素材限制和未验证项。无法试听时写明“听感未验证”。

## 本机配置

`~/.travel-voice-video.json`（不进仓库）：

    {"python": "…/python.exe", "ffmpeg_dir": "…/bin", "whisper_model": "…/whisper-large-v3", "device": "cuda",
     "font_file": "…中文粗黑体.ttc", "music": "…配乐.wav", "env_file": "…/.env", "library": "…/material_library.json"}

依赖见 `requirements.txt`，FFmpeg 需带 libass。脚本不安装依赖、不下载模型。`library` 记住认过的素材。配乐文件名带 `placeholder` 时会提醒换成可商用曲子。

## 云端运行

在 Claude Code 云端会话里运行（自己开，或由 Claude Duet 启动）时，Key 存成环境的“网络密钥”，由会话外的代理附加到请求上，会话里读不到。环境设置一次：

| 设置项 | 内容 |
|---|---|
| Setup script | [cloud/setup.sh](cloud/setup.sh) 全文 |
| Environment variables | `TRAVEL_VIDEO_CONFIG=/opt/travel-video/config.json` 和 `VOLCENGINE_API_KEY=proxy-injected`（固定写法，不是 Key） |
| Network secrets | 网站 `voice.cn-beijing.volces.com`，请求头 `X-Api-Key`，前缀清空，值由用户自己粘贴 |
| Network access | Full，或 Limited 加上海报页面和图片所在的域名 |

- 不向用户索要 Key，不让用户把 Key 发到对话里；合成返回 401/403 时请用户检查网络密钥。不加 `--direct`。
- 项目目录 `P` 放在仓库外，素材和成片不提交。成片作为文件发给用户。
- 没有配乐和回听模型时照常出片，交付时写明“无配乐、未做回听”。

## 其他配音方式

`make.py --voice 目录` 使用已有配音（目录里要有 `voice.json`）：

    # 真人整段录音：本地 faster-whisper 取时间戳
    python scripts/transcribe.py --audio narration.wav --model WHISPER_MODEL_DIR --out P/voice_rec
    # 本地 GPT-SoVITS：逐段生成 voice_00.wav…，再对整段旁白用 transcribe.py 取时间戳
    python scripts/synthesize.py --project P/project.json --repo GPT_SOVITS --reference ref.wav --prompt "参考音频逐字文本" --out P/voice_sovits

各步骤也可单独运行：`speak.py`、`pace.py`、`render.py`、`check.py`（`--help` 查看）。

## project.json

| 位置 | 字段 |
|---|---|
| `materials` | `materials.json` 的路径（必填） |
| `video` | `width` `height` `fps` `tail`（末尾留白秒数） |
| `voice` | `voice_id` `speed` `silence_duration` `instructions`（默认稳定的解说语气，一般不改）`pronunciations` `target_cps`（默认 5.4 字/秒）`uniform_pace`（仅豆包） |
| `caption` | `font_file`（默认取本机配置）`size` `center_y` `max_chars`；字号按 1080 宽计 |
| `watermark` | `lines`（旅行社全称、许可证号等，按客户资料原样填写）`size` `center_y` `font_file` |
| `audio` | `music` `music_start` `music_below_voice_db` `duck` `target_lufs` `true_peak` |
| `pace` | 视频镜头 `min_shot` `max_shot`（1–2.5 秒），图片镜头 `min_photo` `max_photo`（2.5–3.5 秒），全片 `min_total` `max_total`；全片超出范围或镜头明显过短，质检不通过 |
| `segments[]` | `text` 字幕原文；`general` 仅限开场和结尾；`speak` 仅在需要改读法时填；`captions` 手动断句；`shots[]` |
| `shots[]` | `src`；`says` 对应的文字；视频 `in` 入点（可不写，脚本在登记片段里自动选）；`focus` [x,y] 裁切或平移的中心；`at` `duration` `weight` 手动调时间；照片 `motion` pan（默认）/still、`direction` forward/reverse（默认随机）、`crop`；`fit` blur（清晰窗口加模糊衬底，配 `box_ratio` `box_y`）/cover（铺满）：照片和横屏视频默认 blur，竖屏视频默认 cover；`note` |

- 镜头从点到它的那个短句开头切入，顺序要和文案一致；`says` 相同的镜头平分时间。
- 窗口比例：横图和横屏视频 3:4，竖图 1:1。横屏视频主体被两侧裁掉时设 `box_ratio: 1.0`。放大超过 2.5 倍提醒，超过 4 倍拒绝。
- 多音字和生僻地名记进 `references/pronunciations.json`（长期生效）：值是同音字（只换进配音，字幕不变，字数相同），没有可靠同音字时写 `(pin1)(yin1)`。预览里提示“容易读错”的字，以及你拿不准的地名，配音前查准再记；用户纠正过的读音一律记入。`speak` 只改单个项目，尽量与 `text` 等长。
- GPT-SoVITS 逐段 WAV 直接交给 render.py 时，段内字幕时间按字数估算，需试看同步。

## 旧版用法

仍支持 `scenes.json`（`image`、`caption`、可选 `crop`、`speak`）：

    python scripts/render.py --scenes scenes.json --voice-dir voices --font FONT --output video.mp4 --narration narration.wav

默认画幅现为 1080×1920；需要旧的 2:3 时加 `--width 720 --height 1080`。长句会自动拆成多条字幕。

## 边界

- Key 只从环境变量、本地 `.env` 或云端环境的网络密钥取得，不写入仓库、日志或回复。
- 参考音频来自他人且复刻授权不明时先确认。普通 TTS 不称为声音克隆。
- 字体、配乐、素材和肖像需有商业使用授权。
- 脚本通过不等于验收完成。
