"""Functional SSE/OTLP fixture. Its fabricated usage is not performance evidence."""
import argparse
import asyncio

from aiohttp import web


def application(fail_every=0):
    app = web.Application(client_max_size=32 * 1024 * 1024)
    requests = 0

    async def health(request):
        return web.json_response({'service': 'scenario-mock'})

    async def traces(request):
        await request.read()
        return web.Response(body=b'', content_type='application/x-protobuf')

    async def complete(request):
        nonlocal requests
        body = await request.json()
        if body.get('model') != 'mock-model' or not body.get('messages'):
            return web.json_response({'error': 'expected mock-model and messages'}, status=400)
        requests += 1
        if fail_every and requests % fail_every == 0:
            return web.json_response({'error': 'mock retryable failure'}, status=503)
        response = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
        await response.prepare(request)
        try:
            for _ in range(12):
                await asyncio.sleep(0.02)
                await response.write(b'data: {"choices":[{"delta":{"content":" example"}}]}\n\n')
            await response.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":32,"completion_tokens":12,"total_tokens":44}}\n\n')
            await response.write(b'data: [DONE]\n\n')
            await response.write_eof()
        except (ConnectionError, asyncio.CancelledError):
            pass  # A configured client cancellation closes the stream.
        return response

    app.router.add_get('/health', health)
    app.router.add_post('/v1/chat/completions', complete)
    app.router.add_post('/v1/traces', traces)
    return app


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=18080)
    parser.add_argument('--fail-every', type=int, default=0)
    args = parser.parse_args()
    web.run_app(application(args.fail_every), host='127.0.0.1', port=args.port, access_log=None)
