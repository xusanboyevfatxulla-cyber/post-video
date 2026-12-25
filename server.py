# POST BOT: video server. Videoga watermark qo'yadi va tayyorini botga qaytaradi.
# Render'da: BOT_TOKEN (shart). 20 MB dan katta video uchun: API_ID va API_HASH.
# Token va kalitlar bu faylga YOZILMAYDI, faqat server sozlamalarida turadi.
import asyncio, hashlib, hmac, http.client, json, os, queue, re, shutil, struct, subprocess, tempfile, threading, time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
API_ID, API_HASH = os.environ.get("API_ID", "").strip(), os.environ.get("API_HASH", "").strip()
BIG = API_ID.isdigit() and bool(API_HASH)
API = os.environ.get("TG_API", "https://api.telegram.org")
MAX_SIDE = int(os.environ.get("MAX_SIDE", "1280"))
PRESET = os.environ.get("PRESET", "ultrafast")
MB = 1024 * 1024
KEY = hashlib.sha256(("post-video:" + TOKEN).encode()).hexdigest()
JOBS, LOCK, QUEUE = {}, threading.Lock(), queue.Queue()


def ffmpeg_path():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        return shutil.which("ffmpeg")


FF = ffmpeg_path()


class Fail(Exception):  # foydalanuvchiga ko'rsatiladigan sabab
    pass


def hide(t):
    return str(t).replace(TOKEN, "***") if TOKEN else str(t)


# ---------- Telegram ----------

def tg(method, **body):
    req = urllib.request.Request(f"{API}/bot{TOKEN}/{method}", json.dumps(body).encode(), {"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)["result"]
    except urllib.error.HTTPError as e:
        raise Fail(json.loads(e.read() or b"{}").get("description", f"Telegram xatosi {e.code}"))


def fetch(file_id, path):
    f = tg("getFile", file_id=file_id)
    with urllib.request.urlopen(f"{API}/file/bot{TOKEN}/{f['file_path']}", timeout=120) as r, open(path, "wb") as o:
        shutil.copyfileobj(r, o, MB)


async def fetch_big(file_id, path):  # 20 MB dan katta fayl
    from pyrogram import Client
    async with Client("video", api_id=int(API_ID), api_hash=API_HASH, bot_token=TOKEN, in_memory=True, no_updates=True) as app:
        if not await app.download_media(file_id, file_name=path):
            raise Fail("Katta videoni Telegram'dan olib bo'lmadi.")


def get_video(file_id, size, path):
    if size <= 20 * MB:
        try:
            return fetch(file_id, path)
        except Fail as e:
            if "too big" not in str(e):
                raise
    if not BIG:
        raise Fail("Video 20 MB dan katta. Serverga API_ID va API_HASH qo'shilsa, 50 MB gacha ishlaydi.")
    asyncio.run(fetch_big(file_id, path))


def send_video(chat, path, thumb, w, h, dur):
    """Faylni xotiraga to'liq olmasdan yuboradi."""
    b = "----pb" + os.urandom(12).hex()
    head = b""
    for k, v in {"chat_id": chat, "width": w, "height": h, "duration": round(dur), "supports_streaming": "true", "disable_notification": "true"}.items():
        head += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    if thumb:
        head += f'--{b}\r\nContent-Disposition: form-data; name="thumbnail"; filename="t.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'.encode() + open(thumb, "rb").read() + b"\r\n"
    head += f'--{b}\r\nContent-Disposition: form-data; name="video"; filename="video.mp4"\r\nContent-Type: video/mp4\r\n\r\n'.encode()
    tail = f"\r\n--{b}--\r\n".encode()
    u = urllib.parse.urlparse(API)
    c = (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(u.netloc, timeout=600)
    try:
        c.putrequest("POST", f"/bot{TOKEN}/sendVideo")
        c.putheader("Content-Type", "multipart/form-data; boundary=" + b)
        c.putheader("Content-Length", str(len(head) + os.path.getsize(path) + len(tail)))
        c.endheaders()
        c.send(head)
        with open(path, "rb") as f:
            while part := f.read(256 * 1024):
                c.send(part)
        c.send(tail)
        r = json.loads(c.getresponse().read())
    finally:
        c.close()
    if not r.get("ok"):
        raise Fail(r.get("description", "Telegram videoni qabul qilmadi"))
    return r["result"]


# ---------- Video ----------

def ff(*args, limit=1500):
    r = subprocess.run([FF, "-hide_banner", "-nostdin", "-y", *map(str, args)], capture_output=True, text=True, errors="replace", timeout=limit)
    if r.returncode:
        print("ffmpeg:", r.stderr[-600:], flush=True)
        raise Fail("Videoni qayta ishlab bo'lmadi (fayl buzuq yoki juda og'ir).")
    return r.stderr


def png_size(path):
    with open(path, "rb") as f:
        return struct.unpack(">II", f.read(24)[16:24])


def place(w, h, m):
    """post-bot.js dagi place() bilan bir xil: rasm va videoda belgi bir joyda turadi."""
    side, ratio = min(w, h), m["w"] / m["h"]
    box = side * m["size"] / 100 * (1.7 if ratio > 2 else 1)
    lw = side * m["size"] * 0.3 / 100 * (m["w"] / 48) if m.get("icon") else box if ratio >= 1 else box * ratio
    lw = max(16, min(lw, w * 0.9, h * 0.9 * ratio))
    lh, gap = lw / ratio, side * 0.03
    x = {"l": gap, "c": (w - lw) / 2, "r": w - gap - lw}[m["pos"][1]]
    y = {"t": gap, "c": (h - lh) / 2, "b": h - gap - lh}[m["pos"][0]]
    return round(lw), max(1, round(lh)), max(0, round(x)), max(0, round(y))


def path(w, h, lw, lh, x, y, dur, move):
    """Harakat: bitta yurish butun video davomiga cho'ziladi, shuning uchun uzun videoda sekin yuradi."""
    gap = round(min(w, h) * 0.03)
    p, sx, sy = f"min(t/{dur:.3f},1)", max(0, w - lw - 2 * gap), max(0, h - lh - 2 * gap)
    if move == "lr":  # chapdan o'ngga
        return f"{gap}+{sx}*{p}", y
    if move == "tb":  # tepadan pastga
        return x, f"{gap}+{sy}*{p}"
    if move == "snake":  # ilon: chap-o'ng to'lqinlanib pastga tushadi
        turns = min(9, max(3, round(dur / 8)))
        return f"{gap}+{sx}*(1-cos(PI*{turns}*{p}))/2", f"{gap}+{sy}*{p}"
    return x, y


def render(src, mark, m, d):
    """src videoga mark belgisini qo'yadi. Qaytaradi: fayl, muqova, eni, bo'yi, davomiyligi."""
    first, out, thumb = f"{d}/f.png", f"{d}/out.mp4", f"{d}/t.jpg"
    log = ff("-i", src, "-map", "0:v:0", "-frames:v", 1, first)  # burilgan videoda ham to'g'ri o'lcham chiqadi
    w, h = png_size(first)
    t = re.search(r"Duration: (\d+):(\d+):([\d.]+)", log)
    dur = max(0.5, int(t[1]) * 3600 + int(t[2]) * 60 + float(t[3])) if t else 60
    k = min(1, MAX_SIDE / max(w, h))
    w, h = max(2, round(w * k / 2) * 2), max(2, round(h * k / 2) * 2)
    lw, lh, x, y = place(w, h, m)
    x, y = path(w, h, lw, lh, x, y, dur, m.get("move"))
    own = os.path.getsize(src) * 8 / dur  # asl fayldan og'ir bo'lib ketmasin, 46 MB dan ham oshmasin
    rate = int(max(250_000, min(4_000_000, own * 1.15, 46 * MB * 8 / dur * 0.92 - 130_000)))
    graph = (f"[0:v:0]scale={w}:{h},setsar=1[v];[1:v]scale={lw}:{lh},format=rgba,colorchannelmixer=aa={m['opacity'] / 100}[m];"
             f"[v][m]overlay='{x}':'{y}',format=yuv420p[o]")
    for audio in (["-c:a", "copy"], ["-c:a", "aac", "-b:a", "128k"]):
        try:
            ff("-i", src, "-i", mark, "-filter_complex", graph, "-map", "[o]", "-map", "0:a:0?", "-c:v", "libx264", "-preset", PRESET, "-crf", 25,
               "-maxrate", rate, "-bufsize", rate * 2, "-threads", 2, *audio, "-movflags", "+faststart", out)
            break
        except Fail:
            if audio[1] == "aac":
                raise
    if os.path.getsize(out) > 49 * MB:
        raise Fail("Tayyor video 50 MB dan oshib ketdi, Telegram buni qabul qilmaydi.")
    ff("-ss", min(1, dur / 3), "-i", out, "-frames:v", 1, "-vf", "scale='if(gt(iw,ih),320,-2)':'if(gt(iw,ih),-2,320)'", "-q:v", 5, thumb)
    return out, thumb if os.path.exists(thumb) else None, w, h, dur


def work(j):
    t0 = time.time()
    with tempfile.TemporaryDirectory() as d:
        get_video(j["file"], j.get("bytes", 0), f"{d}/in")
        t1 = time.time()
        fetch(j["mark"]["file"], f"{d}/m")
        out, thumb, w, h, dur = render(f"{d}/in", f"{d}/m", j["mark"], d)
        t2 = time.time()
        r = send_video(j["chat"], out, thumb, w, h, dur)
        print(f"tayyor: {dur:.0f}s video, {os.path.getsize(d + '/in') / MB:.1f} -> {os.path.getsize(out) / MB:.1f} MB, yuklash {t1 - t0:.0f}s, ishlash {t2 - t1:.0f}s, yuborish {time.time() - t2:.0f}s", flush=True)
    try:
        tg("deleteMessage", chat_id=j["chat"], message_id=r["message_id"])  # faylning raqami qoladi, chat toza turadi
    except Exception:
        pass
    return (r.get("video") or r.get("animation") or r["document"])["file_id"]


def tell(j, s):
    try:
        req = urllib.request.Request(j["cb"], json.dumps({"id": j["id"], **s}).encode(), {"content-type": "application/json", "x-key": KEY, "user-agent": "post-video"})
        urllib.request.urlopen(req, timeout=30).read()
    except Exception as e:
        print("xabar bermadi, bot o'zi so'raydi:", hide(e), flush=True)


def loop():
    while True:
        j = QUEUE.get()
        JOBS[j["id"]] = {"state": "work", "at": time.time()}
        try:
            s = {"state": "done", "file": work(j)}
        except subprocess.TimeoutExpired:
            s = {"state": "fail", "err": "Video juda uzun, server ulgurmadi."}
        except Fail as e:
            s = {"state": "fail", "err": hide(e)[:200]}
        except Exception as e:
            print("xato:", type(e).__name__, hide(e), flush=True)
            s = {"state": "fail", "err": "Video serverda xato: " + type(e).__name__}
        JOBS[j["id"]] = {**s, "at": time.time()}
        if j.get("cb"):
            tell(j, s)


class Web(BaseHTTPRequestHandler):
    def reply(self, code, data, kind="application/json"):
        b = data.encode() if isinstance(data, str) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("content-type", kind + "; charset=utf-8")
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b)

    def mine(self):
        return bool(TOKEN) and hmac.compare_digest(self.headers.get("x-key", ""), KEY)

    def do_HEAD(self):
        self.reply(200, "")

    def do_GET(self):
        if self.path == "/ping":
            return self.reply(200, {"ok": True, "big": BIG}) if self.mine() else self.reply(403, {"ok": False})
        rows = ["✅ Video server ishlayapti", "✅ BOT_TOKEN bor" if TOKEN else "❌ BOT_TOKEN yo'q: Environment bo'limiga qo'shing",
                "✅ 50 MB gacha video" if BIG else "➖ 20 MB gacha video (50 MB uchun API_ID va API_HASH kerak)"]
        self.reply(200, '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Video server</title>'
                   '<body style="font:18px/1.8 system-ui;max-width:600px;margin:40px auto;padding:0 16px">' + "<br>".join(rows), "text/html")

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        if self.path != "/job" or not self.mine() or n > 20000:
            return self.reply(403, {"ok": False})
        j = json.loads(self.rfile.read(n))
        with LOCK:  # bitta ish ikki marta boshlanmaydi
            for k in [k for k, v in JOBS.items() if time.time() - v["at"] > 7200 and v["state"] in ("done", "fail")]:
                del JOBS[k]
            s = JOBS.get(j["id"])
            new = not s or (s["state"] == "fail" and j.get("again"))
            if new:
                s = JOBS[j["id"]] = {"state": "wait", "at": time.time()}
                QUEUE.put(j)
        self.reply(200, {**s, "new": new})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    threading.Thread(target=loop, daemon=True).start()
    port = int(os.environ.get("PORT", "10000"))
    print("Video server ishga tushdi, port", port, "50 MB:", BIG, flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Web).serve_forever()
