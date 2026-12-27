"""Streaming server: captures the PC screen (+ sound) and sends it to the TV browser.

Video: ffmpeg ddagrab (Desktop Duplication) -> NVENC H.264 -> fragmented MP4 over WebSocket /ws,
       played with Media Source Extensions.
Audio: audiocap.exe (WASAPI loopback) -> 16-bit PCM over WebSocket /audio, played with Web Audio.
       (Muxing audio into the MSE stream made the TV's player stall, so the two are separate.)

Run: python server.py --host <PC LAN address> [--port 8765] [--output 0] [--fps 60] [--bitrate 8M]
Writes JSON status lines to stdout (read by the GUI). POST /quit stops it.
"""
import argparse, asyncio, json, os, subprocess, time
from pathlib import Path
from aiohttp import web, WSMsgType

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FFMPEG = ROOT / "bin" / "ffmpeg.exe"
AUDIOCAP = ROOT / "bin" / "audiocap.exe"
NO_WINDOW = 0x08000000
AUDIO_CHUNK = 48000 * 2 * 2 // 50          # 20 ms of 16-bit stereo


def emit(**kw):
    kw["ts"] = round(time.time(), 3)
    print(json.dumps(kw), flush=True)


def ffmpeg_cmd(a):
    # scale_d3d11 -> nv12 fails on this driver, so scale on the CPU (cheap at 720p).
    scaler = "bicubic" if a.fps == 30 else "bilinear"
    preset = "p3" if a.fps == 30 else "p1"
    # Leave bandwidth for sound and Wi-Fi jitter. Static desktops need very few bits.
    rate = (["-rc", "vbr", "-cq", "19", "-b:v", "8M", "-maxrate", a.bitrate, "-bufsize", "2M"]
            if a.height == 1080 and a.fps == 30 and a.bitrate == "12M" else
            ["-rc", "cbr", "-b:v", a.bitrate, "-maxrate", a.bitrate, "-bufsize", a.bitrate])
    vf = f"hwdownload,format=bgra,scale={a.width}:{a.height}:flags={scaler},format=nv12"
    native60 = (a.width, a.height, a.fps) == (1920, 1080, 60)
    if native60:
        # Assumes a native Full HD monitor (no scaling). Keep the desktop texture on the GPU.
        rate = ["-rc", "vbr", "-b:v", "8M", "-maxrate", a.bitrate,
                "-bufsize", "1M", "-zerolatency", "1"]
    if a.cfr:   # perfectly even timestamps, so the TV can show one frame per refresh without judder
        vf += f",setpts=N/({a.fps}*TB)"
    return [str(FFMPEG), "-hide_banner", "-loglevel", "error", "-nostdin", "-fflags", "nobuffer",
            "-f", "lavfi", "-i", f"ddagrab=output_idx={a.output}:framerate={a.fps}:draw_mouse=1",
            *([] if native60 else ["-vf", vf]),
            *(["-r", str(a.fps), "-fps_mode", "cfr"] if a.height == 1080 else []),
            "-c:v", "h264_nvenc", "-preset", preset, "-tune", "ull", "-profile:v", "high",
            *rate,
            "-g", str(a.fps), "-bf", "0", "-forced-idr", "1",
            "-f", "mp4", "-movflags", "empty_moov+default_base_moof+frag_every_frame",
            "-flush_packets", "1", "pipe:1"]


def codec_string(init: bytes) -> str:
    i = init.find(b"avcC")
    p, c, l = init[i + 5], init[i + 6], init[i + 7]
    return f'video/mp4; codecs="avc1.{p:02x}{c:02x}{l:02x}"'


def kill_all(procs):
    for p in procs:
        try:
            if p.stdin:
                p.stdin.close()
        except Exception:
            pass
        try:
            p.kill()
        except Exception:
            pass


class Channel:
    """Keeps at most one live viewer per channel; a new connection replaces the old one."""

    def __init__(self):
        self.ws = None
        self.procs = []

    async def take_over(self, ws):
        old = self.ws
        kill_all(self.procs)
        self.procs = []
        self.ws = ws
        if old is not None and not old.closed:
            await old.close()


async def pump_video(args, ws, chan: Channel):
    loop = asyncio.get_running_loop()
    ff = subprocess.Popen(ffmpeg_cmd(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, creationflags=NO_WINDOW, bufsize=0)
    chan.procs.append(ff)

    async def log_stderr():
        while True:
            line = await loop.run_in_executor(None, ff.stderr.readline)
            if not line:
                return
            emit(event="ffmpeg", line=line.decode(errors="replace").strip()[:300])
    asyncio.ensure_future(log_stderr())

    buf, init, moof, frags, t0 = bytearray(), b"", None, 0, time.time()
    try:
        while not ws.closed:
            chunk = await loop.run_in_executor(None, ff.stdout.read, 65536)
            if not chunk:
                emit(event="pipeline_ended", code=ff.poll())
                break
            buf += chunk
            while len(buf) >= 8:
                size = int.from_bytes(buf[0:4], "big")
                if size < 8 or len(buf) < size:
                    break
                kind = bytes(buf[4:8]); box = bytes(buf[:size]); del buf[:size]
                if kind == b"ftyp":
                    init = box
                elif kind == b"moov":
                    init += box
                    mime = codec_string(init)
                    await ws.send_str(json.dumps({"t": "init", "mime": mime, "fps": args.fps, "height": args.height}))
                    await ws.send_bytes(init)
                    emit(event="streaming", mime=mime)
                elif kind == b"moof":
                    moof = box
                elif kind == b"mdat" and moof is not None:
                    stamp = time.time() if frags % args.fps == 0 else None
                    await ws.send_bytes(moof + box)
                    if stamp is not None:
                        await ws.send_str(json.dumps({"t": "sent", "ms": round(stamp * 1000)}))
                    moof = None
                    frags += 1
                    if frags % 1800 == 0:
                        emit(event="progress", frames=frags, fps=round(frags / (time.time() - t0), 1))
    except (ConnectionResetError, RuntimeError):
        pass
    finally:
        kill_all([ff])
        if ff in chan.procs:
            chan.procs.remove(ff)


async def pump_audio(ws, chan: Channel):
    loop = asyncio.get_running_loop()
    ac = subprocess.Popen([str(AUDIOCAP)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, creationflags=NO_WINDOW, bufsize=0)
    chan.procs.append(ac)
    pending = bytearray()
    try:
        while not ws.closed:
            chunk = await loop.run_in_executor(None, ac.stdout.read, AUDIO_CHUNK)
            if not chunk:
                emit(event="audio_ended", err=ac.stderr.read().decode(errors="replace")[:300])
                break
            pending += chunk
            if len(pending) < AUDIO_CHUNK:
                continue
            n = len(pending) // 4 * 4
            await ws.send_bytes(bytes(pending[:n]))
            del pending[:n]
    except (ConnectionResetError, RuntimeError):
        pass
    finally:
        kill_all([ac])


def make_app(args):
    @web.middleware
    async def restrict_viewer(request, handler):
        if request.path == "/quit":
            if request.remote != args.host or request.headers.get("Origin"):
                raise web.HTTPForbidden()
        elif args.viewer and request.remote != args.viewer:
            raise web.HTTPForbidden()
        return await handler(request)

    app = web.Application(middlewares=[restrict_viewer])
    video, audio = Channel(), Channel()

    async def index(_):
        return web.FileResponse(HERE / "player.html", headers={"Cache-Control": "no-store"})

    async def ws_video(request):
        ws = web.WebSocketResponse(heartbeat=10, max_msg_size=1 << 20, compress=False)
        await ws.prepare(request)
        await video.take_over(ws)
        emit(event="viewer", peer=request.remote, ua=request.headers.get("User-Agent", "")[:200])
        task = asyncio.ensure_future(pump_video(args, ws, video))
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                m = json.loads(msg.data)
                t = m.pop("t", None)
                if t == "ping":
                    await ws.send_str(json.dumps({"t": "pong", "c": m["c"], "s": time.time() * 1000}))
                elif t == "stat":
                    emit(event="stat", **m)
                elif t == "log":
                    emit(event="tvlog", msg=str(m.get("msg"))[:500])
                elif t == "restart" and video.ws is ws:
                    # The TV's player got stuck: start a fresh encoder (new init + keyframe) on this socket.
                    emit(event="restart", reason=str(m.get("reason"))[:50])
                    task.cancel()
                    kill_all(video.procs); video.procs = []
                    await asyncio.wait([task], timeout=2)
                    task =asyncio.ensure_future(pump_video(args, ws, video))
        finally:
            task.cancel()
            if video.ws is ws:
                kill_all(video.procs); video.procs = []
                emit(event="viewer_gone")
        return ws

    async def ws_audio(request):
        ws = web.WebSocketResponse(heartbeat=10)
        await ws.prepare(request)
        if args.no_audio:
            await ws.close()
            return ws
        await audio.take_over(ws)
        task = asyncio.ensure_future(pump_audio(ws, audio))
        try:
            async for _ in ws:
                pass
        finally:
            task.cancel()
            if audio.ws is ws:
                kill_all(audio.procs); audio.procs = []
        return ws

    async def quit_handler(_):
        kill_all(video.procs + audio.procs)
        asyncio.get_running_loop().call_later(0.2, lambda: os._exit(0))
        return web.Response(text="bye")

    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_video)
    app.router.add_get("/audio", ws_audio)
    app.router.add_post("/quit", quit_handler)
    return app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--viewer", help="Only allow this TV address to view the stream")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--output", type=int, default=0, help="monitor index for ddagrab")
    ap.add_argument("--fps", type=int, default=60)
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--bitrate", default="8M")
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--cfr", action="store_true", help="rewrite timestamps to an exact frame grid")
    args = ap.parse_args()
    emit(event="listening", url=f"http://{args.host}:{args.port}/")
    web.run_app(make_app(args), host=args.host, port=args.port, print=None, access_log=None)


if __name__ == "__main__":
    main()
