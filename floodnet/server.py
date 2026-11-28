"""
Web UI server (aiohttp, shipped with SPADE) running in the same event loop as
the agents. The browser sets parameters and starts runs; the lab streams one
snapshot per tick back over Server-Sent Events.
"""
import asyncio
import json
import os

from aiohttp import web

UI = os.path.join(os.path.dirname(__file__), "ui", "index.html")
VIVA = os.path.join(os.path.dirname(__file__), "ui", "viva.html")


async def serve(lab, port=8770, open_browser=True):
    remember = {"meta": None, "tick": None}
    orig = lab.broadcast

    def broadcast(msg):
        if msg.get("type") == "meta":
            remember["meta"], remember["tick"] = msg, None
        elif msg.get("type") == "tick":
            remember["tick"] = msg
        orig(msg)
    lab.broadcast = broadcast

    async def index(_):
        return web.FileResponse(VIVA)

    async def lab_page(_):
        return web.FileResponse(UI)

    async def pause(_):
        lab.pause()
        return web.json_response({"ok": True})

    async def resume(_):
        lab.resume()
        return web.json_response({"ok": True})

    async def stream(request):
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"})
        await resp.prepare(request)
        q = asyncio.Queue()
        lab.listeners.add(q)
        try:
            await resp.write(f"data: {json.dumps({'type': 'status', 'state': lab.state})}\n\n".encode())
            for m in (remember["meta"], remember["tick"]):
                if m and lab.state in ("running", "finished"):
                    await resp.write(f"data: {json.dumps(m)}\n\n".encode())
            while True:
                data = await q.get()
                await resp.write(f"data: {data}\n\n".encode())
        except (ConnectionResetError, asyncio.CancelledError, RuntimeError):
            pass
        finally:
            lab.listeners.discard(q)
        return resp

    async def start(request):
        body = await request.json()
        asyncio.create_task(lab.start(body))
        return web.json_response({"ok": True})

    async def stop(_):
        await lab.stop()
        return web.json_response({"ok": True})

    async def control(request):
        body = await request.json()
        try:
            msg = await lab.control(body.get("action"), body)
            return web.json_response({"ok": True, "msg": msg})
        except Exception as e:
            return web.json_response({"ok": False, "msg": str(e)})

    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/lab", lab_page)
    app.router.add_post("/api/pause", pause)
    app.router.add_post("/api/resume", resume)
    app.router.add_get("/api/stream", stream)
    app.router.add_post("/api/start", start)
    app.router.add_post("/api/stop", stop)
    app.router.add_post("/api/control", control)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    url = f"http://127.0.0.1:{port}"
    print(f"FloodNet UI: {url}   (Ctrl+C to quit)", flush=True)
    if open_browser:
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass
    while True:
        await asyncio.sleep(3600)
