# POST BOT 11: video server. Video va dumaloq videoga watermark, qo'shiqqa nom va muqova qo'yadi va tayyorini botga qaytaradi.
# Render'da: BOT_TOKEN (shart). 20 MB dan katta video uchun: API_ID va API_HASH.
# Token va kalitlar bu faylga YOZILMAYDI, faqat server sozlamalarida turadi.
import asyncio, hashlib, hmac, http.client, json, os, queue, re, shutil, struct, subprocess, tempfile, threading, time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
API_ID, API_HASH = os.environ.get("API_ID", "").strip(), os.environ.get("API_HASH", "").strip()
BIG = API_ID.isdigit() and bool(API_HASH)
API = os.environ.get("TG_API", "https://api.telegram.org")
PRESET = os.environ.get("PRESET", "ultrafast")
MB = 1024 * 1024
VERSION = 11
MAX_MB = 200 if BIG else 20  # qabul qilinadigan video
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


def client():
    from pyrogram import Client
    return Client("video", api_id=int(API_ID), api_hash=API_HASH, bot_token=TOKEN, in_memory=True, no_updates=True)


async def send_big(chat, path, thumb, w, h, dur):  # 50 MB dan katta tayyor video
    async with client() as app:
        m = await app.send_video(chat, path, thumb=thumb, width=w, height=h, duration=round(dur), supports_streaming=True, disable_notification=True)
        if not m or not m.video:
            raise Fail("Katta videoni Telegram'ga yuborib bo'lmadi.")
        return {"message_id": m.id, "video": {"file_id": m.video.file_id}}


async def fetch_big(file_id, path):  # 20 MB dan katta fayl
    async with client() as app:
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
        raise Fail("Video 20 MB dan katta. Serverga API_ID va API_HASH qo'shilsa, 200 MB gacha ishlaydi.")
    asyncio.run(fetch_big(file_id, path))


def send_file(chat, method, field, path, name, mime, thumb=None, **extra):
    """Faylni xotiraga to'liq olmasdan yuboradi."""
    b = "----pb" + os.urandom(12).hex()
    head = b""
    for k, v in {"chat_id": chat, "disable_notification": "true", **extra}.items():
        head += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    if thumb:
        head += f'--{b}\r\nContent-Disposition: form-data; name="thumbnail"; filename="t.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'.encode() + open(thumb, "rb").read() + b"\r\n"
    safe = re.sub(r'[\r\n"\\\\/]+', " ", name).strip()
    head += f'--{b}\r\nContent-Disposition: form-data; name="{field}"; filename="{safe}"\r\nContent-Type: {mime}\r\n\r\n'.encode()
    tail = f"\r\n--{b}--\r\n".encode()
    u = urllib.parse.urlparse(API)
    c = (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(u.netloc, timeout=600)
    try:
        c.putrequest("POST", f"/bot{TOKEN}/{method}")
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
        raise Fail(r.get("description", "Telegram faylni qabul qilmadi"))
    return r["result"]


def send_video(chat, path, thumb, w, h, dur):
    if os.path.getsize(path) > 49 * MB:
        return asyncio.run(send_big(chat, path, thumb, w, h, dur))
    return send_file(chat, "sendVideo", "video", path, "video.mp4", "video/mp4", thumb, width=w, height=h, duration=round(dur), supports_streaming="true")


# ---------- Video ----------

def ff(*args, limit=1500, tick=None, dur=1):
    """tick berilsa, necha foiz bo'lganini aytib turadi."""
    cmd = [FF, "-hide_banner", "-nostdin", "-y", *(["-nostats", "-progress", "pipe:1"] if tick else []), *map(str, args)]
    with tempfile.TemporaryFile("w+", errors="replace") as err:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True, errors="replace", preexec_fn=lambda: os.nice(10))  # veb javob birinchi o'rinda
        stop = threading.Timer(limit, p.kill)
        stop.start()
        try:
            for line in p.stdout:
                if tick and line.startswith("out_time_ms=") and line[12:].strip().isdigit():
                    tick(min(99, int(int(line[12:]) / 10_000 / dur)))
            code = p.wait()
        finally:
            late = not stop.is_alive()
            stop.cancel()
        err.seek(0)
        log = err.read()
    if late:
        raise Fail("Video juda uzun, server ulgurmadi.")
    if code:
        print("ffmpeg:", log[-600:], flush=True)
        raise Fail("Videoni qayta ishlab bo'lmadi (fayl buzuq yoki juda og'ir).")
    return log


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


def seconds(log):
    t = re.search(r"Duration: (\d+):(\d+):([\d.]+)", log)
    return max(0.5, int(t[1]) * 3600 + int(t[2]) * 60 + float(t[3])) if t else 60


def circle(side, m, dur):
    """Dumaloq video: belgi doira ichidan chiqib ketmaydi."""
    r, lw0 = side / 2 * 0.95, place(side, side, m)[0]
    lw = round(min(lw0 * 1.15, side * 0.62))
    lh = max(1, round(lw * m["h"] / m["w"]))
    if lh > side * 0.5:  # kvadrat logotip
        lw, lh = round(lw * side * 0.5 / lh), round(side * 0.5)
    def half(y):  # shu balandlikda doiraning yarim eni
        far = max(abs(y - side / 2), abs(y + lh - side / 2))
        return max(0, (r * r - far * far)) ** 0.5
    reach = (r * r - (lw / 2) ** 2) ** 0.5  # markazdan yuqori-pastga eng uzoq chegara
    top, bottom = side / 2 - reach, side / 2 + reach - lh
    x, y = (side - lw) / 2, {"t": top, "c": (side - lh) / 2, "b": bottom}[m["pos"][0]]
    p, move = f"min(t/{dur:.3f},1)", m.get("move")
    if move == "lr":
        y = (side - lh) / 2 if half(y) - lw / 2 < side * 0.12 else y  # chetda yurishga joy kam bo'lsa, o'rtadan yuradi
        run = max(0, half(y) * 2 - lw)
        x = f"{(side - lw - run) / 2:.1f}+{run:.1f}*{p}"
    elif move == "tb":
        y = f"{top:.1f}+{bottom - top:.1f}*{p}"
    elif move == "snake":  # har balandlikda doira kengligiga moslashadi
        turns = min(9, max(3, round(dur / 6)))
        at = f"({top:.1f}+{bottom - top:.1f}*{p})"
        far = f"max(abs({at}-{side / 2}),abs({at}+{lh}-{side / 2}))"
        x = f"{(side - lw) / 2:.1f}-cos(PI*{turns}*{p})*max(0,sqrt(max(0,{r * r:.1f}-{far}*{far}))-{lw / 2})"
        y = at
    return lw, lh, x if isinstance(x, str) else round(x), y if isinstance(y, str) else round(y)


def render_note(src, mark, m, d, tick):
    first, out = f"{d}/f.png", f"{d}/note.mp4"
    dur = seconds(ff("-i", src, "-map", "0:v:0", "-frames:v", 1, first))
    side = min(640, min(png_size(first)) // 2 * 2)
    lw, lh, x, y = circle(side, m, min(dur, 60))
    graph = (f"[0:v:0]crop='min(iw,ih)':'min(iw,ih)',scale={side}:{side},setsar=1[v];[1:v]scale={lw}:{lh},format=rgba,colorchannelmixer=aa={m['opacity'] / 100}[m];"
             f"[v][m]overlay='{x}':'{y}',format=yuv420p[o]")
    ff("-i", src, "-i", mark, "-filter_complex", graph, "-map", "[o]", "-map", "0:a:0?", "-t", 60, "-c:v", "libx264", "-preset", "veryfast", "-crf", 24,
       "-maxrate", 1_500_000, "-bufsize", 3_000_000, "-threads", 2, "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", out, tick=tick, dur=dur)
    return out, side, min(dur, 60)


# ---------- Qo'shiq ----------

FOREIGN = re.compile(r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|instagram\.com|vk\.com|youtu\.be)/\S+|https?://\S+|(?<![\w.])@\w{4,32}|\b(?:www\.)?[a-z0-9-]+\.(?:com|net|org|uz|ru|me|fm|biz|info|su|cc|pro|live)\b(?:/\S*)?", re.I)


def tidy(t):
    """Begona kanal nomi va saytini olib tashlaydi."""
    t = FOREIGN.sub(" ", str(t or "").replace("_", " ") if "@" not in str(t or "") and "/" not in str(t or "") else FOREIGN.sub(" ", str(t)).replace("_", " "))
    t = re.sub(r"[(\[{]\s*[)\]}]", " ", t)
    return re.sub(r"\s+", " ", t).strip(" -–—|•·.,:;~/")


def tag(log, name):
    m = re.search(rf"^\s+{name}\s*: (.+)$", log, re.M | re.I)
    return m[1].strip() if m else ""


def render_song(src, mark, j, d):
    s, m = j["song"], j.get("mark")
    log = ff("-i", src, "-t", 0, "-f", "null", "-")
    kind = re.search(r"Audio: (\w+)", log)
    if not kind:
        raise Fail("Faylda ovoz topilmadi.")
    dur = seconds(log)
    ext, codec = {"mp3": ("mp3", ["-c:a", "copy"]), "aac": ("m4a", ["-c:a", "copy"])}.get(kind[1], ("mp3", ["-c:a", "libmp3lame", "-b:a", "192k"]))
    artist = tidy(s.get("artist")) or tidy(tag(log, "artist"))
    title = tidy(s.get("title")) or tidy(tag(log, "title"))
    if not title:
        title = tidy(re.sub(r"\.\w{2,4}$", "", s.get("file") or "")) or "Qo'shiq"
    if artist and title.lower().startswith(artist.lower() + " - "):
        title = title[len(artist) + 3:].strip() or title
    if not artist and " - " in title:
        artist, title = (x.strip() for x in title.split(" - ", 1))
    brand = s["brand"]
    # Muqova: asl rasm bo'lsa burchagiga belgi, bo'lmasa to'q fonda belgining o'zi
    cover, thumb, old = f"{d}/c.jpg", f"{d}/t.jpg", f"{d}/o.png"
    try:
        ff("-i", src, "-map", "0:v:0", "-frames:v", 1, old)
        base = ["-i", old]
        fill = "scale=640:640:force_original_aspect_ratio=increase,crop=640:640,setsar=1"
    except Fail:
        base, fill, old = ["-f", "lavfi", "-i", "gradients=s=640x640:c0=0x12324a:c1=0x1f6fa8:nb_colors=2:x0=0:y0=0:x1=639:y1=639:speed=0.00001:d=1:r=1"], "setsar=1", None
    if m:
        if old:
            lw, lh, x, y = place(640, 640, {**m, "size": max(20, m["size"]), "pos": "br"})
        else:
            k = min(600 / m["w"], 400 / m["h"])
            lw, lh = round(m["w"] * k), round(m["h"] * k)
            x, y = (640 - lw) // 2, (640 - lh) // 2
        ff(*base, "-i", mark, "-filter_complex", f"[0:v]{fill}[v];[1:v]scale={lw}:{lh},format=rgba[m];[v][m]overlay={x}:{y},format=yuvj420p[o]", "-map", "[o]", "-frames:v", 1, "-q:v", 3, cover)
    elif old:
        ff(*base, "-vf", fill + ",format=yuvj420p", "-frames:v", 1, "-q:v", 3, cover)
    else:
        cover = None
    out = f"{d}/song.{ext}"
    pic = ["-i", cover] if cover else []
    tags = {"title": f"{title} | {brand}", "artist": artist, "album": s["album"], "comment": brand}
    ff("-i", src, *pic, "-map", "0:a:0", *(["-map", "1:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic"] if cover else []), *codec, "-map_metadata", -1,
       *sum((["-metadata", f"{k}={v}"] for k, v in tags.items() if v), []), *(["-id3v2_version", 3, "-write_id3v1", 1] if ext == "mp3" else ["-movflags", "+faststart"]), out)
    if cover:
        ff("-i", cover, "-vf", "scale=320:320", "-q:v", 4, thumb)
    if os.path.getsize(out) > 49 * MB:
        raise Fail("Qo'shiq 50 MB dan katta.")
    return out, thumb if cover else None, {"title": tags["title"], **({"performer": artist} if artist else {}), "duration": round(dur)}, f"{artist + ' - ' if artist else ''}{title} ({brand}).{ext}", "audio/mpeg" if ext == "mp3" else "audio/mp4"


def quality(q, dur):
    """Siqish darajasi: (uzun tomoni, crf, eng yuqori bitreyt). Avto: 3 daqiqadan uzun video kuchliroq siqiladi."""
    light = q == "light" or (q != "high" and dur > 180)
    return (960, 27, 1_400_000) if light else (1280, 25, 4_000_000)


def render(src, mark, m, d, tick=lambda n: None):
    """src videoga mark belgisini qo'yadi. Qaytaradi: fayl, muqova, eni, bo'yi, davomiyligi."""
    first, out, thumb = f"{d}/f.png", f"{d}/out.mp4", f"{d}/t.jpg"
    log = ff("-i", src, "-map", "0:v:0", "-frames:v", 1, first)  # burilgan videoda ham to'g'ri o'lcham chiqadi
    w, h = png_size(first)
    dur = seconds(log)
    side, crf, top = quality(m.get("q"), dur)
    k = min(1, side / max(w, h))
    w, h = max(2, round(w * k / 2) * 2), max(2, round(h * k / 2) * 2)
    lw, lh, x, y = place(w, h, m)
    x, y = path(w, h, lw, lh, x, y, dur, m.get("move"))
    own = os.path.getsize(src) * 8 / dur  # asl fayldan og'ir bo'lib ketmasin, chegaradan ham oshmasin
    room = (190 if BIG else 46) * MB * 8 / dur * 0.92 - 130_000
    rate = int(max(250_000, min(top, own * 1.05, room)))
    graph = (f"[0:v:0]scale={w}:{h},setsar=1[v];[1:v]scale={lw}:{lh},format=rgba,colorchannelmixer=aa={m['opacity'] / 100}[m];"
             f"[v][m]overlay='{x}':'{y}',format=yuv420p[o]")
    for audio in (["-c:a", "copy"], ["-c:a", "aac", "-b:a", "128k"]):
        try:
            ff("-i", src, "-i", mark, "-filter_complex", graph, "-map", "[o]", "-map", "0:a:0?", "-c:v", "libx264", "-preset", PRESET, "-crf", crf,
               "-maxrate", rate, "-bufsize", rate * 2, "-threads", 2, *audio, "-movflags", "+faststart", out, limit=9000, tick=tick, dur=dur)
            break
        except Fail:
            if audio[1] == "aac":
                raise
    if os.path.getsize(out) > 49 * MB and not BIG:
        raise Fail("Tayyor video 50 MB dan oshib ketdi, buning uchun API_ID va API_HASH kerak.")
    ff("-ss", min(1, dur / 3), "-i", out, "-frames:v", 1, "-vf", "scale='if(gt(iw,ih),320,-2)':'if(gt(iw,ih),-2,320)'", "-q:v", 5, thumb)
    return out, thumb if os.path.exists(thumb) else None, w, h, dur


def work(j, tick=lambda n: None):
    t0, kind, chat = time.time(), j.get("kind", "video"), j["chat"]
    with tempfile.TemporaryDirectory() as d:
        src, mark = f"{d}/in", f"{d}/m"
        get_video(j["file"], j.get("bytes", 0), src)
        t1 = time.time()
        if j.get("mark"):
            fetch(j["mark"]["file"], mark)
        if kind == "audio":
            out, thumb, info, name, mime = render_song(src, mark, j, d)
            t2 = time.time()
            r = send_file(chat, "sendAudio", "audio", out, name, mime, thumb, **info)
        elif kind == "video_note":
            out, side, dur = render_note(src, mark, j["mark"], d, tick)
            t2 = time.time()
            r = send_file(chat, "sendVideoNote", "video_note", out, "note.mp4", "video/mp4", length=side, duration=round(dur))
        else:
            out, thumb, w, h, dur = render(src, mark, j["mark"], d, tick)
            t2 = time.time()
            r = send_video(chat, out, thumb, w, h, dur)
        print(f"tayyor: {kind}, {os.path.getsize(src) / MB:.1f} -> {os.path.getsize(out) / MB:.1f} MB, yuklash {t1 - t0:.0f}s, ishlash {t2 - t1:.0f}s, yuborish {time.time() - t2:.0f}s", flush=True)
    try:
        tg("deleteMessage", chat_id=chat, message_id=r["message_id"])  # faylning raqami qoladi, chat toza turadi
    except Exception:
        pass
    got = r.get(kind)
    if kind == "video_note" and not got:
        raise Fail("Telegram dumaloq videoni qabul qilmadi.")
    return (got or r.get("animation") or r["document"])["file_id"]


def tell(j, s):
    try:
        req = urllib.request.Request(j["cb"], json.dumps({"id": j["id"], **s}).encode(), {"content-type": "application/json", "x-key": KEY, "user-agent": "post-video"})
        urllib.request.urlopen(req, timeout=30).read()
    except Exception as e:
        print("xabar bermadi, bot o'zi so'raydi:", hide(e), flush=True)


def loop():
    while True:
        j = QUEUE.get()
        s = JOBS[j["id"]] = {"state": "work", "at": time.time(), "pct": 0}
        try:
            s = {"state": "done", "file": work(j, lambda n, s=s: s.update(pct=n))}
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
            return self.reply(200, {"ok": True, "big": BIG, "max": MAX_MB, "v": VERSION}) if self.mine() else self.reply(403, {"ok": False})
        rows = ["✅ Video server ishlayapti", "✅ BOT_TOKEN bor" if TOKEN else "❌ BOT_TOKEN yo'q: Environment bo'limiga qo'shing",
                "✅ 200 MB gacha video" if BIG else "➖ 20 MB gacha video (200 MB uchun API_ID va API_HASH kerak)"]
        self.reply(200, '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Video server</title>'
                   '<body style="font:18px/1.8 system-ui;max-width:600px;margin:40px auto;padding:0 16px">' + "<br>".join(rows), "text/html")

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        if self.path not in ("/job", "/state") or not self.mine() or n > 20000:
            return self.reply(403, {"ok": False})
        j = json.loads(self.rfile.read(n))
        if self.path == "/state":  # faqat holati, yangi ish boshlanmaydi
            return self.reply(200, JOBS.get(j["id"]) or {"state": "none"})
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
    print("Video server ishga tushdi, port", port, "chegara:", MAX_MB, "MB", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Web).serve_forever()
