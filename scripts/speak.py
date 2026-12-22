"""Synthesize the project script with Volcengine Doubao TTS 3.0 and keep its word timestamps.

Without --confirm-send nothing leaves the machine: the request is only summarised.
The key is read from VOLCENGINE_API_KEY or --env-file and is never written to disk or printed.
VOLCENGINE_API_KEY=proxy-injected means a network proxy outside this machine adds the real key.
"""
import argparse
import base64
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path

from common import claim_warnings, fail, lexicon, load_project, norm, read_json, script_text, write_json

MODEL = 'doubao-seed-tts-3.0'
URL = 'https://voice.cn-beijing.volces.com/api/v3/text-to-speech/{voice}/streaming'
CLOSED = 'TTS_STREAM_FINAL_REASON_CLOSED'
INJECTED = 'proxy-injected'    # not a key: the cloud environment's network secret supplies it
PACE = '全程保持同一语速和节奏：开头直接用正常语速，不拖腔、不放慢；地名和菜名连读时不加快。'


def build_request(project):
    voice = project['voice']
    body = {'text': script_text(project), 'model_id': MODEL, 'language_code': 'zh',
            'output_format': {'format': 'pcm', 'sample_rate': voice['sample_rate']},
            'voice_settings': {'speed': voice['speed'], 'volume': voice['volume'], 'pitch': voice['pitch']},
            'enable_subtitle': True, 'silence_duration': voice['silence_duration']}
    instructions = list(voice['instructions'])
    if voice['uniform_pace']:
        instructions = [instructions[0] + PACE, *instructions[1:]] if instructions else [PACE]
    if instructions:
        body['voice_settings']['instructions'] = instructions
    tones = list(voice['pronunciations'])
    listed = {t.split('/')[0] for t in tones}
    tones += [f'{word}/{reading}' for word, reading in lexicon().items()
              if reading.startswith('(') and word in body['text'] and word not in listed]
    if tones:
        body['pronunciation_dictionary'] = {'tone': tones}
    return URL.format(voice=voice['voice_id']), body


def billable_characters(text):
    return sum(2 if '㐀' <= c <= '鿿' else 1 for c in text)


def fingerprint(url, body):
    return hashlib.sha256(json.dumps([url, body], ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def read_key(env_file=None):
    key = os.environ.get('VOLCENGINE_API_KEY', '').strip()
    if not key and env_file:
        for line in Path(env_file).read_text(encoding='utf-8-sig').splitlines():
            name, _, value = line.partition('=')
            if name.strip().removeprefix('export ').strip() == 'VOLCENGINE_API_KEY':
                key = value.strip().strip('"\'')
    if not key:
        fail('没有找到 VOLCENGINE_API_KEY（设置环境变量或传 --env-file）')
    return key


def parse_stream(lines):
    """Collect PCM and word timestamps; success needs audio AND the closing final event."""
    pcm, words, seen, usage, closed = bytearray(), [], set(), None, False
    for line in lines:
        if not line.strip():
            continue
        event = json.loads(line)
        usage = event.get('usage') or usage
        kind = event.get('event')
        if kind == 'audio':
            pcm.extend(base64.b64decode(event['audio'], validate=True))
        elif kind == 'alignment':
            for word in event.get('words') or (event.get('alignment') or {}).get('words', []):
                item = (word['word'], float(word['startTime']), float(word['endTime']))
                if norm(item[0]) and item not in seen:
                    seen.add(item)
                    words.append(item)
        elif kind == 'final':
            closed = event.get('reason') == CLOSED
            break
        elif kind == 'error':
            raise ValueError(f'接口返回错误: {event.get("error")}')
    if not closed or not pcm or len(pcm) % 2:
        raise ValueError('流未正常结束或没有有效音频')
    if not words:
        raise ValueError('响应没有字词时间戳，请检查 enable_subtitle 和返回内容')
    words.sort(key=lambda w: (w[1], w[2]))
    return bytes(pcm), words, usage


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never forward the API key to another address."""

    def redirect_request(self, *args, **kwargs):
        return None


def call(url, body, key, direct):
    handlers = [NoRedirect()]
    if direct:
        handlers.append(urllib.request.ProxyHandler({}))
    request_id = str(uuid.uuid4())
    headers = {'X-Request-Id': request_id, 'Content-Type': 'application/json'}
    if key != INJECTED:
        headers['X-Api-Key'] = key
    request = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode(), method='POST',
                                     headers=headers)
    log = {'request_id': request_id}
    try:
        with urllib.request.build_opener(*handlers).open(request, timeout=90) as response:
            log.update(http_status=response.status, log_id=response.headers.get('X-Tt-Logid'))
            result = parse_stream(raw.decode('utf-8') for raw in response)
    except urllib.error.HTTPError as error:
        log.update(http_status=error.code, log_id=error.headers.get('X-Tt-Logid'),
                   error=error.read().decode('utf-8', 'replace')[:500])
        return None, log
    except (OSError, ValueError) as error:
        log['error'] = str(error)[:500]
        return None, log
    return result, log


def save(out, body, pcm, words, mark):
    rate = body['output_format']['sample_rate']
    with wave.open(str(out / 'voice.wav'), 'wb') as target:
        target.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        target.writeframes(pcm)
    write_json(out / 'voice.json', {'audio': 'voice.wav', 'duration': len(pcm) / (2 * rate), 'words': words,
                                    'source': MODEL, 'fingerprint': mark, 'request': body})


def synthesize(project, out, env_file=None, direct=False):
    """Send the script, save voice.wav / voice.json into `out` and return the call log."""
    url, body = build_request(project)
    key = read_key(env_file)
    if key == INJECTED and direct:
        fail('Key 由云端代理附加，不能用 --direct')
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    result, log = call(url, body, key, direct)
    log = json.loads(json.dumps(log, ensure_ascii=False).replace(key, '[REDACTED]'))
    log.update(voice=project['voice']['voice_id'], speed=project['voice']['speed'], characters=len(body['text']),
               billable_characters=billable_characters(body['text']), elapsed_seconds=round(time.time() - started, 2))
    if result:
        pcm, words, usage = result
        save(out, body, pcm, words, fingerprint(url, body))
        log.update(usage=usage, audio_seconds=round(len(pcm) / (2 * body['output_format']['sample_rate']), 3))
    write_json(out / f'call_{time.time_ns()}.json', log)
    return dict(log, ok=bool(result))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--project', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--env-file', type=Path)
    p.add_argument('--direct', action='store_true', help='不走环境代理（代理导致 TLS 中断时使用）')
    p.add_argument('--confirm-send', action='store_true', help='确认把文案发送给火山引擎并承担费用')
    p.add_argument('--force', action='store_true', help='相同参数也重新合成')
    args = p.parse_args(argv)
    project = load_project(args.project)
    url, body = build_request(project)
    mark = fingerprint(url, body)
    summary = {'voice': project['voice']['voice_id'], 'speed': project['voice']['speed'],
               'characters': len(body['text']), 'billable_characters': billable_characters(body['text'])}
    for warning in claim_warnings(project):
        print(f'提醒: {warning}')
    existing = args.out / 'voice.json'
    if existing.is_file() and (args.out / 'voice.wav').is_file() and not args.force:
        if read_json(existing).get('fingerprint') == mark:
            print(json.dumps(dict(summary, status='reused'), ensure_ascii=False))
            return
        fail(f'{args.out} 里是另一版配音。换一个目录以保留旧版，或加 --force 覆盖')
    if not args.confirm_send:
        print(json.dumps(dict(summary, status='dry-run', text=body['text']), ensure_ascii=False))
        print('未发送。确认文案和费用后加 --confirm-send。')
        return
    log = synthesize(project, args.out, args.env_file, args.direct)
    ok = log.pop('ok')
    print(json.dumps(log, ensure_ascii=False))
    if not ok:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
