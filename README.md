# travel-voice-video

为旅行社制作竖屏旅游宣传短视频的 skill：按分镜表剪辑视频和照片，配音，生成同步字幕、顶部资质标注和配乐混音，默认输出 30–40 秒的 1080×1920、30fps 成片。

## 能做什么

- 配音：豆包语音合成 3.0、本地 GPT-SoVITS 或真人录音
- 全程匀速：按音频里的实际停顿分段调整语速，停顿按标点统一长度，质检时提醒仍偏快或偏慢的段落
- 视频为主：同一内容有可用视频时不允许用图片，质检报告给出视频画面占比
- 句句有图：先登记每个素材拍了什么，文案对不上画面或用了不能用的素材时拒绝出片
- 画面：视频快切，图片匀速慢移（横图左右、竖图上下，方向随机，不缩放），横屏素材保留中间清晰窗口
- 质检：全片和镜头时长、响度、黑场、字幕长度、语速，可选本地转写回听

## 流程

需要 Python（依赖见 `requirements.txt`）和带 libass 的 FFmpeg。以豆包配音为例，`P` 是项目目录：

```sh
python scripts/materials.py --dir P/media --out P/materials.json       # 打开列出的总览图
python scripts/materials.py --apply P/notes.txt --out P/materials.json # 一行一个素材记下结论
python scripts/make.py --project P/project.json                        # 预览，不计费
python scripts/make.py --project P/project.json --send                 # 配音、匀速、渲染、质检
```

工具、模型和字体的位置写在本机的 `~/.travel-voice-video.json`，见 SKILL.md。不带 `--send` 时不会发送文案，也不产生费用。

## 云端运行

也可以在 Claude Code 云端会话里制作，配音 Key 保存在会话之外。环境用 [cloud/setup.sh](cloud/setup.sh) 安装依赖，设置方法见 SKILL.md 的“云端运行”。

## 文档

- [SKILL.md](SKILL.md)：完整流程、命令和 `project.json` 字段
- [制作 SOP](references/travel-short-video-sop.md)
- [素材收集与广告合规](references/intake-and-compliance.md)
- [豆包语音合成配置](references/volcengine-tts.md)
- [项目文件示例](examples/project.example.json)、[素材登记示例](examples/materials.example.json)

素材、成片和 API Key 放在项目目录，不提交到本仓库。
