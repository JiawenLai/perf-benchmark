"""Direct real-service readiness and protocol smoke, separate from formal results."""

import argparse
import asyncio
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp


async def main(args):
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=False)
    report = {'url': args.url, 'model': args.model, 'started_utc': datetime.now(timezone.utc).isoformat(), 'readiness': [], 'requests': [], 'status': 'running'}
    def save():
        (out / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    save()
    timeout = aiohttp.ClientTimeout(total=120, connect=5)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as client:
        deadline = time.monotonic() + args.wait
        while True:
            try:
                async with client.get(args.url + '/v1/models', timeout=aiohttp.ClientTimeout(total=6)) as r:
                    data = await r.read()
                    report['readiness'].append({'at': datetime.now(timezone.utc).isoformat(), 'status': r.status})
                    if r.status == 200:
                        models = json.loads(data)
                        (out / 'models.json').write_bytes(data)
                        if args.model not in [m['id'] for m in models['data']]:
                            raise ValueError('served model ID differs from requested model')
                        break
            except (aiohttp.ClientError, TimeoutError) as exc:
                report['readiness'].append({'at': datetime.now(timezone.utc).isoformat(), 'error': str(exc)})
            save()
            if time.monotonic() >= deadline:
                report['status'] = 'readiness_failed'
                save()
                print(json.dumps({'status': report['status'], 'output': str(out)}), flush=True)
                return 1
            await asyncio.sleep(5)
        for route in ('health', 'metrics'):
            async with client.get(args.url + '/' + route) as r:
                data = await r.read()
                (out / (route + '.txt')).write_bytes(data)
                report[route] = {'status': r.status, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        for streaming in (False, True):
            payload = {'model': args.model, 'messages': [{'role': 'user', 'content': 'Reply with exactly two words: service ready'}], 'max_tokens': 32, 'temperature': 0, 'stream': streaming, 'chat_template_kwargs': {'enable_thinking': False}}
            if streaming:
                payload['stream_options'] = {'include_usage': True}
            started = time.perf_counter()
            async with client.post(args.url + '/v1/chat/completions', json=payload) as r:
                data = await r.read()
                name = 'stream' if streaming else 'nonstream'
                (out / (name + '-request.json')).write_text(json.dumps(payload, indent=2), encoding='utf-8')
                (out / (name + '-response.txt')).write_bytes(data)
                bodies = [json.loads(line[6:]) for line in data.decode().splitlines() if line.startswith('data: ') and line[6:] != '[DONE]'] if streaming else [json.loads(data)]
                content = ''.join(str(c.get('delta' if streaming else 'message', {}).get('content') or '') for b in bodies for c in b.get('choices', []))
                usage = [b['usage'] for b in bodies if b.get('usage')]
                errors = [b['error'] for b in bodies if b.get('error')]
                finish = [c.get('finish_reason') for b in bodies for c in b.get('choices', []) if c.get('finish_reason') is not None]
                usage_valid = len(usage) == 1 and all(type(usage[0].get(k)) is int and usage[0][k] >= 0 for k in ('prompt_tokens', 'completion_tokens', 'total_tokens'))
                usage_valid = usage_valid and usage[0]['total_tokens'] == usage[0]['prompt_tokens'] + usage[0]['completion_tokens']
                terminated = not streaming or any(line.strip() == 'data: [DONE]' for line in data.decode().splitlines())
                item = {'stream': streaming, 'http_status': r.status, 'elapsed_seconds_diagnostic': time.perf_counter()-started, 'response_bytes': len(data), 'content': content, 'usage': usage, 'finish_reasons': finish, 'errors': errors, 'usage_valid': usage_valid, 'stream_terminated': terminated, 'passed': r.status == 200 and bool(content) and usage_valid and bool(finish) and not errors and terminated}
                report['requests'].append(item)
                save()
        report['status'] = 'passed' if len(report['requests']) == 2 and all(x['passed'] for x in report['requests']) and report['health']['status'] == 200 and report['metrics']['status'] == 200 else 'failed'
        save()
        print(json.dumps({'status': report['status'], 'requests': report['requests'], 'output': str(out)}), flush=True)
        return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://100.113.93.11:30000')
    parser.add_argument('--model', default='Qwen3.5-4B')
    parser.add_argument('--wait', type=int, default=360)
    parser.add_argument('--output', required=True)
    raise SystemExit(asyncio.run(main(parser.parse_args())))
