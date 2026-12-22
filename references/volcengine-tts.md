# 豆包语音合成 3.0（火山引擎）

接口信息按 2026-12-04 的项目记录整理，调用前如有报错以官方文档为准：
[3.0 HTTP 接口](https://docs.volcengine.com/docs/doubao-voice/seed-tts-3-0-http-streaming?lang=zh) ·
[3.0 音色列表](https://docs.volcengine.com/docs/doubao-voice/voice-list-3-0-1?lang=zh) ·
[计费字符规则](https://docs.volcengine.com/docs/doubao-voice/seed-tts-3-0-intro?lang=zh)

验证状态：下列参数在「粤美川岛」项目中用其项目脚本实际合成成功。本仓库的 `speak.py` 按同一协议改写（标准库实现），解析逻辑有单元测试，并于 2026-12-04 用它成功发起过一次真实请求（HTTP 200，含字词时间戳）。2026-12-08 带匀速指令合成两版对比过：解说语气明显比“播客口吻”稳，“新闻播报”式的写法反而起伏更大。听感仍以试听为准。

## 请求

| 项目 | 值 |
|---|---|
| 地址 | `POST https://voice.cn-beijing.volces.com/api/v3/text-to-speech/{voice_id}/streaming` |
| 模型 | `doubao-seed-tts-3.0` |
| 请求头 | `X-Api-Key`、`Content-Type: application/json`、`X-Request-Id`（每次独立 UUID） |
| 语言与音频 | `language_code: "zh"`；`output_format: {"format": "pcm", "sample_rate": 24000}` |
| 语气 | `voice_settings.instructions`，与正文分开；正文保持定稿 |
| 语速 | `voice_settings.speed`，从 1.0 起步；正式样片用过 0.96。同一请求内仍会有快慢起伏，配音后用 `pace.py` 匀速 |
| 读音 | `pronunciation_dictionary.tone`，如 `那琴/(na4)(qin2)`；常用词放 `pronunciations.json`，优先换同音字（不依赖字典是否生效） |
| 时间轴 | `enable_subtitle: true` |
| 句间停顿 | `silence_duration`（毫秒） |

已用过的音色：

| 名称 | voice_id |
|---|---|
| 黑猫侦探社咪仔 3.0 | `multi_female_mizai_v3_uranus_bigtts` |
| 流畅女声 3.0 | `multi_female_liuchangnv_v3_uranus_bigtts` |

试听 A/B 时用同一文案和基础参数，每次只改一项。

## 响应

JSONL 逐行解析：`audio` 事件的 Base64 数据按顺序拼接；`alignment` 事件取字词的 `word`、`startTime`、`endTime`（秒）。**有音频且收到 `final`、`reason` 为 `TTS_STREAM_FINAL_REASON_CLOSED`** 才算成功。

## 排错

| 现象 | 处理 |
|---|---|
| 连接中断、TLS EOF | 可能是环境代理，加 `--direct`；保留证书验证 |
| `403 / 45000030` | 账号没有该资源授权，到控制台核对 |
| 时间戳与文案匹配率低 | 确认配音目录对应当前文案；数字和英文读法可能不同 |
| 句首几个字挤在一起、字幕晚出（实测最多晚 0.55 秒） | 返回的时间戳偏晚，`pace.py` 会按音频自动校正，不用重录 |

`call_*.json` 记录 HTTP 状态、请求 ID、日志 ID 和用量，不含 Key。2.0 使用另一套接口和资源头，本仓库未实现。

## 费用

`speak.py` 按“中日韩字符计 2、其他计 1”估算计费字符。单价和实际金额以账号账单为准。相同参数的配音自动复用，不重复请求。
