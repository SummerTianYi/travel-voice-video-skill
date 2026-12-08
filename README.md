# travel-voice-video

为旅行社制作竖屏旅游宣传短视频的 skill：按分镜表剪辑视频和照片，配音，生成同步字幕、顶部资质标注和配乐混音，默认输出 1080×1920、30fps。

## 能做什么

- 配音：豆包语音合成 3.0、本地 GPT-SoVITS 或真人录音
- 全程匀速：配音后逐短句调整语速，质检时提醒仍偏快或偏慢的句子
- 画面：按讲述内容切镜头，横版素材可用模糊衬底适配竖屏
- 质检：时长、响度、黑场、字幕长度、语速，可选本地转写回听

## 流程

需要 Python（依赖见 `requirements.txt`）和带 libass 的 FFmpeg。以豆包配音为例，`P` 是项目目录：

```sh
python scripts/render.py --project P/project.json --out P/preview --preview
python scripts/speak.py  --project P/project.json --out P/voice_v1 --env-file P/.env --confirm-send
python scripts/pace.py   --project P/project.json --voice P/voice_v1 --out P/voice_v1_paced
python scripts/render.py --project P/project.json --voice P/voice_v1_paced --out P/out_v1
python scripts/check.py  --project P/project.json --out P/out_v1
```

`speak.py` 不带 `--confirm-send` 时只显示将发送的内容和计费字符，不产生费用。

## 文档

- [SKILL.md](SKILL.md)：完整流程、命令和 `project.json` 字段
- [制作 SOP](references/travel-short-video-sop.md)
- [素材收集与广告合规](references/intake-and-compliance.md)
- [豆包语音合成配置](references/volcengine-tts.md)
- [项目文件示例](examples/project.example.json)

素材、成片和 API Key 放在项目目录，不提交到本仓库。
