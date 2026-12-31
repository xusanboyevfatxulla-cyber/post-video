# POST BOT 27: video server. Video va dumaloq videoga watermark, qo'shiqqa nom va muqova qo'yadi,
# matndan karta va kunlik ma'lumot rasmini chizadi, masjid rasmidan namoz vaqtini o'qiydi va tayyorini botga qaytaradi.
# Render'da: BOT_TOKEN (shart). 20 MB dan katta video uchun: API_ID va API_HASH.
# Token va kalitlar bu faylga YOZILMAYDI, faqat server sozlamalarida turadi.
import asyncio, collections, datetime, functools, glob, hashlib, hmac, html, http.client, json, math, os, queue, re, shutil, struct, subprocess, tempfile, threading, time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
API_ID, API_HASH = os.environ.get("API_ID", "").strip(), os.environ.get("API_HASH", "").strip()
BIG = API_ID.isdigit() and bool(API_HASH)
API = os.environ.get("TG_API", "https://api.telegram.org")
PRESET = os.environ.get("PRESET", "ultrafast")
MB = 1024 * 1024
VERSION = 23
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


SPEEDS = {"slow": 0.1, "mid": 0.17, "fast": 0.28}  # soniyasiga videoning qisqa tomonidan qancha qismini bosadi


def pace(side, m):
    """Belgi tezligi (piksel/soniya). Video uzunligiga bog'liq emas: hamma videoda bir xil."""
    return max(4, side * SPEEDS.get(m.get("speed"), SPEEDS["slow"]))


def sway(length, v):
    """0 dan length gacha borib, xuddi shu tezlikda qaytadi."""
    return f"({length}-abs(mod(t*{v:.3f},{2 * length})-{length}))" if length > 0 else "0"


def path(w, h, lw, lh, x, y, v, move):
    gap = round(min(w, h) * 0.03)
    sx, sy = max(0, w - lw - 2 * gap), max(0, h - lh - 2 * gap)
    if move == "lr":  # chapdan o'ngga va orqaga
        return f"{gap}+{sway(sx, v)}", y
    if move == "tb":  # tepadan pastga va orqaga
        return x, f"{gap}+{sway(sy, v)}"
    if move == "snake":  # ilon izi: to'g'ri yo'l va yarim doira burilishlar. Tezlik hech qayerda o'zgarmaydi
        if sx < 8 or sy < 8:
            return path(w, h, lw, lh, x, y, v, "tb" if sy > sx else "lr")
        rows = max(2, round(sy / (sx * 0.6)))
        r = min(sx / 2, sy / (2 * rows))
        lane = max(0, sx - 2 * r)
        one = lane + math.pi * r  # bitta yo'lak va burilish
        whole = rows * one + lane
        # 0: yo'lda bosilgan masofa, 1: nechanchi yo'lak, 2: yo'lak ichidagi joyi, 3: burilish burchagi
        at = f"st(0,{whole:.3f}-abs(mod(t*{v:.3f},{2 * whole:.3f})-{whole:.3f}));st(1,min({rows},floor(ld(0)/{one:.3f})));st(2,ld(0)-ld(1)*{one:.3f});st(3,max(0,ld(2)-{lane:.3f})/{r:.3f});"
        side = f"({r:.3f}+min(ld(2),{lane:.3f})+{r:.3f}*sin(ld(3)))"
        return (f"{at}{gap}+if(mod(ld(1),2),{sx}-{side},{side})", f"{at}{gap}+ld(1)*{2 * r:.3f}+{r:.3f}*(1-cos(ld(3)))")
    return x, y


def seconds(log):
    t = re.search(r"Duration: (\d+):(\d+):([\d.]+)", log)
    return max(0.5, int(t[1]) * 3600 + int(t[2]) * 60 + float(t[3])) if t else 60


def circle(side, m):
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
    v, move = pace(side, m), m.get("move")
    if move == "lr":
        y = (side - lh) / 2 if half(y) - lw / 2 < side * 0.12 else y  # chetda yurishga joy kam bo'lsa, o'rtadan yuradi
        run = max(0, half(y) * 2 - lw)
        x = f"{(side - lw - run) / 2:.1f}+{sway(round(run), v)}"
    elif move == "tb":
        y = f"{top:.1f}+{sway(round(bottom - top), v)}"
    elif move == "snake":  # har balandlikda doira kengligiga moslashadi
        run = max(20, half((side - lh) / 2) * 2 - lw)  # o'rtadagi eng keng yo'l
        at = f"({top:.1f}+{sway(round(bottom - top), v * 0.35)})"
        far = f"max(abs({at}-{side / 2}),abs({at}+{lh}-{side / 2}))"
        x = f"{(side - lw) / 2:.1f}-(1-2*abs(mod(t*{v / run:.4f},2)-1))*max(0,sqrt(max(0,{r * r:.1f}-{far}*{far}))-{lw / 2})"
        y = at
    return lw, lh, x if isinstance(x, str) else round(x), y if isinstance(y, str) else round(y)


def render_note(src, mark, m, d, tick):
    first, out = f"{d}/f.png", f"{d}/note.mp4"
    dur = seconds(ff("-i", src, "-map", "0:v:0", "-frames:v", 1, first))
    side = min(640, min(png_size(first)) // 2 * 2)
    lw, lh, x, y = circle(side, m)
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


# ---------- Kartalar (rasm) ----------

W, H = 1280, 960
THEMES = {"blue": ("#0b2a4a", "#1f7fc4", "#7fd0ff"), "dark": ("#0c0d12", "#33384a", "#ffc857"),
          "green": ("#06301f", "#1c8f5a", "#b6f58a"), "sunset": ("#3a1050", "#e2603f", "#ffd27a")}


def font(size, bold=True):
    from PIL import ImageFont
    names = ("Inter-Bold.otf", "Inter-Bold.ttf", "DejaVuSans-Bold.ttf") if bold else ("Inter-Medium.otf", "Inter-Medium.ttf", "DejaVuSans.ttf")
    for n in names:
        for p in glob.glob(f"/usr/share/fonts/**/{n}", recursive=True):
            return ImageFont.truetype(p, size)
    raise Fail("Serverda shrift yo'q: GitHub'ga yangi Dockerfile ni ham yuklang.")


def plain(t):
    """Shriftda yo'q belgilar (emoji) olib tashlanadi."""
    t = "".join(c if ord(c) < 0x2190 and c.isprintable() and not 0x200B <= ord(c) <= 0x200F else " " for c in str(t or "").replace("\n", " "))
    return re.sub(r"\s+", " ", re.sub("[ʻ‘’ʼ`´]", "'", t)).strip()


def canvas(theme):
    from PIL import Image, ImageColor, ImageDraw
    a, b, accent = THEMES.get(theme) or THEMES["blue"]
    ramp = Image.linear_gradient("L").rotate(35, expand=True)
    k = ramp.width // 4
    ramp = ramp.crop((k, k, ramp.width - k, ramp.height - k)).resize((W, H))
    im = Image.composite(Image.new("RGB", (W, H), ImageColor.getrgb(b)), Image.new("RGB", (W, H), ImageColor.getrgb(a)), ramp)
    glow = Image.new("L", (W // 2, H // 2), 0)
    d = ImageDraw.Draw(glow)
    d.ellipse((430, -170, 830, 230), fill=26)
    d.ellipse((500, -100, 760, 160), fill=40)
    d.ellipse((-140, 330, 180, 650), fill=18)
    im.paste(Image.new("RGB", (W, H), "white"), (0, 0), glow.resize((W, H)))
    return im, accent


def wrap(text, f, width):
    lines, cur = [], ""
    for word in text.split():
        while f.getlength(word) > width:  # juda uzun so'z bo'linadi
            n = max(1, int(len(word) * width / f.getlength(word)) - 1)
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(word[:n])
            word = word[n:]
        if f.getlength((cur + " " + word).strip()) <= width:
            cur = (cur + " " + word).strip()
        else:
            lines.append(cur)
            cur = word
    return lines + [cur] if cur else lines


def footer(im, d, j, mark, note=""):
    """Pastki qator: kanal belgisi va manba."""
    from PIL import Image
    y = H - 96
    d.line((80, y - 40, W - 80, y - 40), fill=(255, 255, 255, 60), width=2)
    if mark:
        try:
            m = Image.open(mark).convert("RGBA")
            tall = m.width / m.height < 2
            h = 84 if tall else 56
            m = m.resize((max(1, min(700, round(m.width * h / m.height))), h))
            im.paste(m, (80, y + 20 - h // 2), m)
        except OSError:
            mark = None
    if not mark:
        d.text((80, y + 20), plain(j["brand"]), font=font(38), fill="white", anchor="lm")
    if note:
        d.text((W - 80, y + 20), note, font=font(20, False), fill=(255, 255, 255, 150), anchor="rm")


def draw_card(j, mark, out):
    from PIL import ImageDraw
    im, accent = canvas(j.get("theme"))
    d = ImageDraw.Draw(im, "RGBA")
    d.rounded_rectangle((80, 84, 92, 128), 6, fill=accent)
    d.text((112, 106), plain(j.get("date")), font=font(32, False), fill=(255, 255, 255, 210), anchor="lm")
    title = plain(j["title"])
    for size in range(104, 41, -4):
        f = font(size)
        lines = wrap(title, f, W - 160)
        if len(lines) * size * 1.22 <= 560:
            break
    step = size * 1.22
    y = 170 + (H - 136 - 170 - len(lines) * step) / 2
    for n, x in enumerate(lines[: int(600 / step) + 1]):
        d.text((80, y + n * step), x, font=f, fill="white")
    footer(im, d, j, mark)
    im.save(out, quality=93)


def cloud(d, x, y, k, fill):
    for a, b, r in ((-70, 10, 48), (-15, -25, 66), (55, 5, 54)):
        d.ellipse((x + (a - r) * k, y + (b - r) * k, x + (a + r) * k, y + (b + r) * k), fill=fill)
    d.rounded_rectangle((x - 112 * k, y + 5 * k, x + 106 * k, y + 59 * k), 27 * k, fill=fill)


def sky(im, icon, x, y, size=330):
    """Ob-havo belgisi (4 baravar katta chizilib, silliq kichraytiriladi)."""
    from PIL import Image, ImageDraw
    k, S = 3, 330 * 3
    a = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(a)
    c, sun, white = S / 2, "#ffd34d", (244, 248, 252, 255)
    def star(sx, sy, r):
        for i in range(12):
            t = i * math.pi / 6
            d.line((sx + math.cos(t) * r * 1.3, sy + math.sin(t) * r * 1.3, sx + math.cos(t) * r * 1.62, sy + math.sin(t) * r * 1.62), fill=sun, width=int(r * 0.15))
        d.ellipse((sx - r, sy - r, sx + r, sy + r), fill=sun)
    if icon == "sun":
        star(c, c, 82 * k)
    elif icon == "partly":
        star(c + 45 * k, c - 45 * k, 58 * k)
        cloud(d, c - 15 * k, c + 35 * k, k, white)
    elif icon == "fog":
        for i, (l, r) in enumerate(((-90, 60), (-60, 100), (-100, 80), (-50, 70))):
            d.rounded_rectangle((c + l * k, c + (i * 38 - 70) * k, c + r * k, c + (i * 38 - 52) * k), 9 * k, fill=white)
    else:
        cloud(d, c, c - 30 * k, k, white if icon == "cloud" else (214, 224, 234, 255))
        for i in range(3):
            px = c + (i * 60 - 62) * k
            if icon == "rain":
                d.line((px + 10 * k, c + 55 * k, px - 8 * k, c + 105 * k), fill="#6cc4ff", width=11 * k)
            elif icon == "snow":
                for t in (0, 60, 120):
                    e = math.radians(t)
                    d.line((px - math.cos(e) * 20 * k, c + 82 * k - math.sin(e) * 20 * k, px + math.cos(e) * 20 * k, c + 82 * k + math.sin(e) * 20 * k), fill="white", width=5 * k)
        if icon == "thunder":
            d.polygon([(c + a1 * k, c + b1 * k) for a1, b1 in ((15, 20), (-35, 82), (-5, 82), (-20, 135), (40, 62), (8, 62))], fill=sun)
    a = a.resize((size, size), Image.LANCZOS)
    im.paste(a, (round(x - size / 2), round(y - size / 2)), a)


def deg(n):
    return f"{'+' if n > 0 else '−' if n < 0 else ''}{abs(n)}°"


CYR = {"kechasi": "кечаси", "kunduzi": "кундузи", "Shamol": "Шамол", "Yog'in": "Ёғин", "Yog'in kutilmaydi": "Ёғин кутилмайди", "mm": "мм", "m/s": "м/с", "so'm": "сўм", "kursi": "курси",
       "oldingi kursga nisbatan": "олдинги курсга нисбатан", "o'zgarmadi": "ўзгармади", "Namoz": "Намоз", "Ob-havo": "Об-ҳаво", "Valyuta kursi": "Валюта курси", "Kurs": "Курс"}


def draw_daily(j, bg, mark, out):
    """Kunlik ma'lumot: foydalanuvchi rasmi ustida shaffof oynalar. Rasm ko'rinib turadi."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageStat
    w, h = 1080, 1350
    W_ = lambda t: CYR.get(t, t) if j.get("cyr") else t
    im = None
    if bg:
        try:
            im = ImageOps.fit(ImageOps.exif_transpose(Image.open(bg)).convert("RGB"), (w, h), Image.LANCZOS)
        except OSError:
            im = None
    if im is None:
        im = canvas(j.get("theme"))[0].resize((w, h))
    # Faqat tepa (sarlavha) va past (manba) sal qoraytiriladi
    veil = Image.new("L", (1, h))
    for y in range(h):
        veil.putpixel((0, y), round(max(0, 1 - y / 330) * 135 if y < 330 else max(0, (y - 1130) / 220) * 185))
    im.paste(Image.new("RGB", (w, h), (4, 8, 22)), (0, 0), veil.resize((w, h)))
    soft = im.resize((w // 4, h // 4)).filter(ImageFilter.GaussianBlur(2)).resize((w, h))
    gold, dim = (255, 214, 130, 255), (255, 255, 255, 235)
    ink = Image.new("RGBA", (w, h), (255, 255, 255, 0))  # yozuvlar alohida: tagiga soya tushadi
    d = ImageDraw.Draw(ink)

    def glass(x0, y0, x1, y1, r=30):
        m = Image.new("L", (w, h), 0)
        ImageDraw.Draw(m).rounded_rectangle((x0, y0, x1, y1), r, fill=255)
        part = soft.crop((x0, y0, x1, y1))
        light = ImageStat.Stat(part.convert("L")).mean[0]
        k = min(0.46, max(0.14, 0.14 + (light - 60) / 520))  # yorug' rasmda to'qroq, to'q rasmda ochroq
        im.paste(Image.blend(soft, Image.new("RGB", (w, h), (14, 24, 52)), k), (0, 0), m)
        ImageDraw.Draw(im, "RGBA").rounded_rectangle((x0, y0, x1, y1), r, outline=(255, 255, 255, 95), width=2)

    wx, rates, pray = j.get("wx"), j.get("rates") or [], j.get("namoz")
    L, X = 80, w - 80
    p0, p1 = 890, 1180
    y1 = p0 - 24 if pray else p1
    y0 = y1 - 240
    mid = (L + X) // 2
    wr, rl = (mid - 12 if rates else X), (mid + 12 if wx else L)
    if wx:
        glass(L, y0, wr, y1)
    if rates:
        glass(rl, y0, X, y1)
    if pray:
        glass(L, p0, X, p1)

    def fit(t, room, top, low, bold=True):
        return font(next((z for z in range(top, low, -2) if font(z, bold).getlength(t) <= room), low), bold)

    title = plain(j["title"])
    d.text((L, 112), title, font=fit(title, w - 160, 92, 44), fill="white", anchor="lm")
    t = plain(j["date"])
    d.text((L, 196), t, font=fit(t, w - 160, 42, 26, False), fill=gold, anchor="lm")
    if wx:
        span = wr - L
        sky(ink, wx["icon"], L + span * 0.25, y0 + 84, 140)
        d.text((L + span * 0.69, y0 + 66), deg(wx["day"]), font=font(74), fill="white", anchor="mm")
        d.text((L + span * 0.69, y0 + 122), W_("kechasi") + " " + deg(wx["night"]), font=font(26, False), fill=dim, anchor="mm")
        t = plain(wx["text"])
        d.text((L + span / 2, y0 + 168), t, font=fit(t, span - 40, 32, 20), fill="white", anchor="mm")
        t = "" if wx.get("wind") is None else f"{W_('Shamol')} {wx['wind']} {W_('m/s')}" + ("  " + W_("Yog'in") + f" {str(wx['rain']).replace('.', ',')} " + W_("mm") if wx.get("rain") else "")
        d.text((L + span / 2, y0 + 208), t, font=fit(t, span - 40, 24, 16, False), fill=dim, anchor="mm")
    if len(rates) > 1:  # ro'yxat: 2-4 ta valyuta
        step = (y1 - y0) / len(rates)
        big, small = (40, 24) if len(rates) < 4 else (36, 21)
        for n, r in enumerate(rates):
            y, up = y0 + step * (n + 0.5), r.get("diff")
            if n:
                d.line((rl + 28, y0 + step * n, X - 28, y0 + step * n), fill=(255, 255, 255, 90), width=2)
            d.text((rl + 28, y), r["name"], font=font(30, False), fill=dim, anchor="lm")
            f, g = font(big), font(small)
            d.text((X - 28, y), r["rate"], font=f, fill="white", anchor="rm")
            if up:
                t, col = f"{abs(up):.2f}".replace(".", ","), "#ffc2b4" if up > 0 else "#b6f5c4"
                x = X - 28 - f.getlength(r["rate"]) - 18 - g.getlength(t)
                d.text((x, y + 2), t, font=g, fill=col, anchor="lm")
                d.polygon([(x - 24, y + 9), (x - 8, y + 9), (x - 16, y - 5)] if up > 0 else [(x - 24, y - 4), (x - 8, y - 4), (x - 16, y + 10)], fill=col)
    elif rates:
        r, c, up = rates[0], (rl + X) / 2, rates[0]["diff"]
        if up is None:
            y0 += 34  # farqi yozilmasa, o'rtaga tushadi
        d.text((c, y0 + 44), r["name"] + " " + W_("kursi"), font=font(30, False), fill=dim, anchor="mm")
        f, g = font(68), font(28, False)
        a, b = f.getlength(r["rate"]), g.getlength(W_("so'm"))
        x = c - (a + 12 + b) / 2
        d.text((x, y0 + 132), r["rate"], font=f, fill="white", anchor="ls")
        d.text((x + a + 12, y0 + 132), W_("so'm"), font=g, fill=dim, anchor="ls")
        if up:
            t, f, col = f"{abs(up):.2f}".replace(".", ",") + " " + W_("so'm"), font(28), "#ffc2b4" if up > 0 else "#b6f5c4"
            n = f.getlength(t)
            x = c - (n + 32) / 2
            d.polygon([(x, y0 + 182), (x + 22, y0 + 182), (x + 11, y0 + 163)] if up > 0 else [(x, y0 + 164), (x + 22, y0 + 164), (x + 11, y0 + 183)], fill=col)
            d.text((x + 32, y0 + 173), t, font=f, fill=col, anchor="lm")
            d.text((c, y0 + 210), W_("oldingi kursga nisbatan"), font=font(22, False), fill=dim, anchor="mm")
        elif up is not None:
            d.text((c, y0 + 180), W_("o'zgarmadi"), font=font(26, False), fill=dim, anchor="mm")
    if pray:
        t = plain(pray["title"])
        d.text((w / 2, p0 + 42), t, font=fit(t, X - L - 80, 34, 22), fill=gold, anchor="mm")
        rows = pray["rows"]
        for n, line in enumerate([rows[:3], rows[3:]]):
            for i, (name, at) in enumerate(line):
                x, y = L + (X - L) * (i + 0.5) / len(line), p0 + 94 + n * 98
                if len(rows) <= 3:  # vaqt kam (juma): yirik va oynaning o'rtasida
                    d.text((x, p0 + 114), name, font=fit(name, (X - L) / len(line) - 40, 36, 22, False), fill=dim, anchor="mm")
                    d.text((x, p0 + 196), at, font=font(92 if len(rows) < 3 else 76), fill="white", anchor="mm")
                    continue
                d.text((x, y), name, font=font(26, False), fill=dim, anchor="mm")
                d.text((x, y + 42), at, font=font(50), fill="white", anchor="mm")
    y = 1272
    if mark:
        try:
            m = Image.open(mark).convert("RGBA")
            q = 84 if m.width / m.height < 2 else 54
            m = m.resize((max(1, min(440, round(m.width * q / m.height))), q))
            ink.paste(m, (L, y - q // 2), m)
        except OSError:
            mark = None
    if not mark:
        d.text((L, y), plain(j["brand"]), font=font(38), fill="white", anchor="lm")
    src = [f"{W_('Namoz')}: {pray['src']}" if pray else "", W_("Ob-havo") + ": MET Norway, CC BY 4.0" if wx else "", W_("Valyuta kursi") + ": cbu.uz" if rates else ""]
    src = [x for x in src if x]
    for n, t in enumerate(src):
        d.text((X, y + (n - (len(src) - 1) / 2) * 29), plain(t), font=font(21, False), fill=(255, 255, 255, 225), anchor="rm")
    shade = ink.getchannel("A").resize((w // 2, h // 2)).filter(ImageFilter.GaussianBlur(3)).resize((w, h))
    im.paste(Image.new("RGB", (w, h), (0, 4, 16)), (0, 0), ImageChops.offset(shade, 0, 2).point(lambda v: min(200, round(v * 1.1))))
    im.paste(ink, (0, 0), ink)
    im.save(out, quality=93)


# ---------- Fon videosi: uzun videodan eng yaxshi bo'lakni qirqish ----------

PIECE = 15  # soniya


def pieces(src, d, dur):
    """Bo'laklarning boshlanish vaqtlari, eng yaxshisi birinchi. Faqat kalit kadrlar ko'riladi, shuning uchun tez."""
    from PIL import Image, ImageFilter, ImageStat
    if dur <= PIECE + 2:
        return [0]
    log = ff("-skip_frame", "nokey", "-i", src, "-map", "0:v:0", "-vf", "scale=90:160,format=gray,showinfo", "-fps_mode", "passthrough", "-f", "rawvideo", f"{d}/k.raw")
    at, shots, prev = [float(x) for x in re.findall(r"pts_time:([\d.]+)", log)], [], None
    with open(f"{d}/k.raw", "rb") as f:
        for t in at:
            b = f.read(90 * 160)
            if len(b) < 90 * 160:
                break
            im = Image.frombytes("L", (90, 160), b)
            light = ImageStat.Stat(im).mean[0]
            jump = 0 if prev is None else sum(abs(x - y) for x, y in zip(b[::7], prev[::7])) / len(b[::7])
            shots.append((t, light, ImageStat.Stat(im.filter(ImageFilter.FIND_EDGES)).stddev[0], jump > 34))
            prev = b
    sharp = sorted(x[2] for x in shots)[len(shots) // 2] if shots else 1
    cuts, rate = [x[0] for x in shots if x[3]], []
    starts = {float(t) for t in range(0, int(dur - PIECE) + 1)} | {c + 0.1 for c in cuts if c + 0.1 + PIECE <= dur}
    for t in starts:
        inside = [x for x in shots if t <= x[0] <= t + PIECE] or [min(shots, key=lambda x: abs(x[0] - t))] if shots else []
        if not inside:
            rate.append((0, t)); continue
        light = min(x[1] for x in inside)
        score = min(1.6, sum(x[2] for x in inside) / len(inside) / max(sharp, 1)) - 0.8 * sum(t + 0.3 < c < t + PIECE - 0.3 for c in cuts)
        score -= 1.5 if light < 14 else 0.4 if light < 30 else 0
        rate.append((score - (0.05 if t < 1 else 0) - t * 1e-6, t))
    out = []
    for _, t in sorted(rate, reverse=True):
        if all(abs(t - x) >= PIECE - 0.5 for x in out):
            out.append(round(t, 1))
    return out[:12]


def cut_piece(src, j, d, tick):
    dur = seconds(ff("-i", src, "-t", 0, "-f", "null", "-"))
    if j.get("ss") is not None:
        found, ss = [], max(0, min(float(j["ss"]), max(0, dur - 3)))
    else:
        found = pieces(src, d, dur)
        ss = found[int(j.get("n") or 0) % len(found)]
    out, thumb, n = f"{d}/piece.mp4", f"{d}/t.jpg", min(PIECE, dur - ss)
    ff("-ss", ss, "-i", src, "-t", n, "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,setsar=1,fps=30,format=yuv420p",
       "-c:v", "libx264", "-preset", "veryfast", "-crf", 22, "-maxrate", 5_000_000, "-bufsize", 10_000_000, "-threads", 2, "-c:a", "aac", "-b:a", "128k", "-ac", 2, "-movflags", "+faststart", out, tick=tick, dur=n)
    ff("-ss", min(1, n / 3), "-i", out, "-frames:v", 1, "-vf", "scale=-2:320", "-q:v", 5, thumb)
    return out, thumb, n, {"ss": ss, "sec": round(n, 1), "count": len(found)}


# ---------- Kunlik ma'lumot videoda: shaffof oynalar, yozuv harfma-harf chiqadi ----------

def daily_video(j, clip, mark, sound, d, tick):
    from PIL import Image, ImageDraw, ImageFilter, ImageStat
    W, H, Q = 720, 1280, 2 / 3
    dur, still = seconds(ff("-i", clip, "-t", 0, "-f", "null", "-")), f"{d}/still.png"
    ff("-ss", min(1, dur / 3), "-i", clip, "-frames:v", 1, "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}", still)
    gray = Image.open(still).convert("L")
    F = lambda z, b=True: font(round(z * Q), b)
    W_ = lambda t: CYR.get(t, t) if j.get("cyr") else t
    gold, white, dim = (255, 214, 130, 255), (255, 255, 255, 255), (255, 255, 255, 238)
    wx, rates, pray = j.get("wx"), (j.get("rates") or [])[:4], j.get("namoz")
    top = round((372 if wx else 130) * Q)
    low = round((210 if not rates else 300 if len(rates) < 3 else 410) * Q)
    dark = lambda box: round(min(150, max(62, 62 + (ImageStat.Stat(gray.crop(box)).mean[0] - 50) * 0.62)))  # yorug' videoda to'qroq
    pa, pc = dark((0, 0, W, top)), dark((0, H - low, W, H))
    base, icons, frame = (Image.new("RGBA", (W, H)) for _ in range(3))
    g = ImageDraw.Draw(base)
    line = round(282 * Q) if wx else top
    g.rectangle((0, 0, W, line), fill=(8, 20, 46, pa))
    if wx:
        g.rectangle((0, line, W, top), fill=(8, 20, 46, min(170, pa + 22)))
    g.rectangle((0, H - low, W, H), fill=(8, 20, 46, pc))
    for y in {line, top - 1, H - low}:
        g.line((0, y, W, y), fill=(255, 214, 130, 170), width=2)
    text = []  # boshlanish, yozuv, x (chap), y, shrift, rang, harf/soniya

    def fit(t, room, z, bold=True):
        while z > 16 and F(z, bold).getlength(t) > room * Q:
            z -= 2
        return F(z, bold)

    def mid(at, x, y, t, f, c=white, cps=18):
        text.append((at, t, x * Q - f.getlength(t) / 2, y * Q, f, c, cps))

    def left(at, x, y, t, f, c=white):
        text.append((at, t, x * Q, y * Q, f, c, 18))

    t = plain(j["date"])
    if wx:
        sky(icons, wx["icon"], round(160 * Q), round(140 * Q), round(200 * Q))
        mid(0.5, 665, 62, t, fit(t, 780, 46), gold)
        for at, x, n, name in ((1.3, 490, wx["day"], "kunduzi"), (1.7, 840, wx["night"], "kechasi")):
            mid(at, x, 160, deg(n), F(124))
            mid(at + 0.1, x, 246, W_(name), F(30, False), dim)
        rain = "" if wx.get("wind") is None and not wx.get("rain") else W_("Yog'in") + f" {str(wx['rain']).replace('.', ',')} " + W_("mm") if wx.get("rain") else W_("Yog'in kutilmaydi")
        t = plain(wx["text"]) + (".  " + rain if rain else "")
        mid(2.1, 540, 327, t, fit(t, 1000, 40))
    else:
        mid(0.5, 540, 64, t, fit(t, 1000, 50), gold)
    y0, sign = 1920 - low / Q, {"usd": "$", "eur": "€", "rub": "₽", "cny": "¥"}
    for n, r in enumerate(rates):
        x, y, at = (44, 372)[n % 2], y0 + 34 + n // 2 * 120 + (32 if len(rates) < 3 else 0), 1.4 + n * 0.4
        coin = Image.new("RGBA", (400, 400))
        e = ImageDraw.Draw(coin)
        e.ellipse((8, 8, 392, 392), fill="#d99a1e")
        e.ellipse((32, 32, 368, 368), fill="#ffd257")
        e.ellipse((60, 60, 340, 340), outline="#d99a1e", width=12)
        e.text((200, 200), sign.get(r.get("code"), "$"), font=font(200), fill="#a86a08", anchor="mm")
        icons.alpha_composite(coin.resize((round(92 * Q),) * 2, Image.LANCZOS), (round(x * Q), round(y * Q)))
        up = r.get("diff")
        left(at, x + 106, y + (46 if up is None else 20), r["rate"], F(44))
        if up is not None:
            left(at + 0.35, x + 106, y + 74, f"{'+' if up > 0 else '−' if up < 0 else ''}{abs(up):.2f}".replace(".", ","), F(30), (255, 194, 180, 255) if up > 0 else (182, 245, 196, 255) if up < 0 else dim)
    room = 360 if rates else 560
    ly = round((y0 + (112 if rates else 80) + (40 if len(rates) > 2 else 0)) * Q)
    lx = round((1044 - room if rates else 540 - room / 2) * Q)
    if mark:
        try:
            m = Image.open(mark).convert("RGBA")
            k = min(room * Q / m.width, 110 * Q / m.height)
            m = m.resize((max(1, round(m.width * k)), max(1, round(m.height * k))), Image.LANCZOS)
            icons.alpha_composite(m, (round(1044 * Q) - m.width if rates else (W - m.width) // 2, ly - m.height // 2))
        except (OSError, ValueError):
            mark = None
    if not mark:
        t = plain(j["brand"])
        ImageDraw.Draw(icons).text((lx + room * Q / 2, ly), t, font=fit(t, room, 44), fill="white", anchor="mm")
    t = "   ·   ".join(x for x in (W_("Ob-havo") + ": MET Norway, CC BY 4.0" if wx else "", W_("Kurs") + ": cbu.uz" if rates else "", f"{W_('Namoz')}: {plain(pray['src'])}" if pray else "") if x)
    if t:
        mid(1.6, 540, 1920 - 58, t, fit(t, 1000, 22, False), dim, 34)
    t, bx, by = plain(j["title"]), round(42 * Q), top + round(78 * Q)
    f = fit(t, 620, 62)
    bw, bh = round(f.getlength(t) + 80), round(150 * Q)
    e = ImageDraw.Draw(frame)
    for x, y, sx, sy in ((bx, by, 1, 1), (bx + bw, by, -1, 1), (bx, by + bh, 1, -1), (bx + bw, by + bh, -1, -1)):
        e.line((x, y, x + 36 * sx, y), fill="white", width=3)
        e.line((x, y, x, y + 23 * sy), fill="white", width=3)
    mid(1.0, (bx + bw / 2) / Q, (by + bh / 2) / Q, t, f)
    end = min(dur, max(x[0] + len(x[1]) / x[6] for x in text) + 0.2)
    fps, out = 15, f"{d}/daily.mp4"

    def fade(im, k):
        if k >= 1:
            return im
        im = im.copy()
        im.putalpha(im.getchannel("A").point(lambda v: round(v * max(0, k))))
        return im

    cmd = [FF, "-hide_banner", "-loglevel", "error", "-y", "-i", clip, "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-", "-filter_complex",
           f"[0:v:0]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps=30[v];[v][1:v]overlay=eof_action=repeat,format=yuv420p[o]", "-map", "[o]", *(["-map", "0:a:0?", "-c:a", "aac", "-b:a", "128k"] if sound else []),
           "-t", f"{min(dur, 60):.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-maxrate", "4M", "-bufsize", "8M", "-threads", "2", "-movflags", "+faststart", out]
    with tempfile.TemporaryFile("w+", errors="replace") as err:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err, preexec_fn=lambda: os.nice(10))
        stop = threading.Timer(1500, p.kill)
        stop.start()
        black = Image.new("L", (W, H), 0)
        try:
            total = max(1, round(end * fps))
            for n in range(total + 1):
                t = 99 if n == total else n / fps  # oxirgi kadrda hammasi to'liq
                im, ink = fade(base, t / 0.5).copy(), Image.new("RGBA", (W, H), (255, 255, 255, 0))
                ink.alpha_composite(fade(icons, (t - 0.4) / 0.5))
                ink.alpha_composite(fade(frame, (t - 0.8) / 0.4))
                pen = ImageDraw.Draw(ink)
                for at, s, x, y, f, c, cps in text:
                    if t >= at:
                        pen.text((x, y), s[:int((t - at) * cps) + 1], font=f, fill=c, anchor="lm")
                shade = ink.getchannel("A").resize((W // 2, H // 2)).filter(ImageFilter.GaussianBlur(1.6)).resize((W, H)).point(lambda v: min(215, round(v * 1.5)))
                im.alpha_composite(Image.merge("RGBA", (black, black, black, shade)))
                im.alpha_composite(ink)
                p.stdin.write(im.tobytes())
                tick(round(60 * n / total))
            p.stdin.close()
        except BrokenPipeError:
            pass
        code = p.wait()
        stop.cancel()
        err.seek(0)
        if code:
            print("ffmpeg:", err.read()[-600:], flush=True)
            raise Fail("Kunlik video chiqmadi.")
    thumb = f"{d}/t.jpg"
    ff("-ss", max(0, min(end, dur - 0.5)), "-i", out, "-frames:v", 1, "-vf", "scale=-2:320", "-q:v", 5, thumb)
    return out, thumb, min(dur, 60), still


# ---------- Namoz vaqti ----------

MONTH = [("yanvar", "январ"), ("fevral", "феврал"), ("mart", "март"), ("aprel", "апрел"), ("may", "май"), ("iyun", "июн"), ("iyul", "июл"), ("avgust", "август"), ("sentabr", "сентабр", "сентябр"), ("oktabr", "октабр", "октябр"), ("noyabr", "ноябр"), ("dekabr", "декабр")]
NAMOZ, TOSHKENT = {}, (41.31, 69.28)


def sun_times(lat, lon, day):
    """Bomdod, quyosh, peshin, asr (hanafiy), shom, xufton: daqiqada, Toshkent vaqti (UTC+5)."""
    r = math.radians
    g = 2 * math.pi / 365 * (day.timetuple().tm_yday - 0.5)
    eq = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    dec = 0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g)
    noon = 720 - 4 * lon - eq + 300
    ha = lambda alt: 4 * math.degrees(math.acos((math.sin(r(alt)) - math.sin(r(lat)) * math.sin(dec)) / (math.cos(r(lat)) * math.cos(dec))))
    asr = math.degrees(math.atan(1 / (2 + math.tan(abs(r(lat) - dec)))))
    return [noon - ha(-15.5), noon - ha(-0.833), noon, noon + ha(asr), noon + ha(-0.833), noon + ha(-15.5)]


def clock(m):
    return "%02d:%02d" % divmod(round(m), 60)


def page(url):
    req = urllib.request.Request(url, headers={"user-agent": "Mozilla/5.0 (compatible; post-bot)"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read(3 * MB).decode("utf-8", "replace")


def strip(t):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(script|style).*?</\1>", " ", t))))


def hijri(t, day):
    """Matndan hijriy sanani oladi. Hisoblangan sanadan 2 kundan ko'p farq qilsa, olinmaydi."""
    n = day.toordinal() - 227015  # 1-muharram 1-yil (fuqarolik hisobi)
    y = (30 * n + 10646) // 10631
    left = n - ((y - 1) * 354 + (3 + 11 * y) // 30)
    mo = min(11, int((left + 0.5) / 29.5))
    dd = left - (mo * 59 + 1) // 2 + 1
    for m in re.finditer(r"(?<!\d)(\d{1,2})[\s\-–—.,]{1,8}([^\W\d_][\w'‘’ʻʼ`]*(?: (?:ul|ус|ул|us)[\w-]*)?)[\s\-–—.,]{1,8}(14\d\d)(?!\d)", t):
        off = abs(int(m[1]) - dd)
        if int(m[3]) == y and 1 <= int(m[1]) <= 30 and (off <= 2 or off >= 27):
            return [int(m[1]), m[2].lower(), y]
    return None


def find_post(text, ch, day):
    """Kanal sahifasidan shu kunning namoz vaqti postini topadi."""
    parts, best = re.split(rf'data-post="{re.escape(ch)}/(\d+)"', text, flags=re.I), None
    for n, body in zip(parts[1::2], parts[2::2]):
        t = strip(body).lower()
        if not re.search(r"namoz|намоз", t):
            continue
        for m in re.finditer(r"(?<!\d)(\d{1,2})[\s\-–—.,]{1,8}([a-zа-яўқғҳ]+)[\s\-–—.,]{1,8}(20\d\d)", t):
            if int(m[1]) == day.day and int(m[3]) == day.year and m[2].startswith(MONTH[day.month - 1]):
                best = int(n), hijri(t, day)
    return best


def biggest(x):
    """Xabar ichidagi eng katta rasm (post turi qanday bo'lsa ham)."""
    found = []
    def walk(v):
        if isinstance(v, dict):
            if v.get("file_id") and v.get("width") and v.get("height") and not v.get("duration"):
                found.append((v["width"] * v["height"], v["file_id"]))
            for y in v.values():
                walk(y)
        elif isinstance(v, list):
            for y in v:
                walk(y)
    walk({k: v for k, v in x.items() if k not in ("chat", "from", "sender_chat", "forward_origin", "forward_from_chat")})
    return max(found)[1] if found else None


async def grab(ch, n, path):
    async with client() as app:
        m = await app.get_messages(ch, n)
        if not m or getattr(m, "empty", False) or not await app.download_media(m, file_name=path):
            raise Fail("rasm yo'q")


def get_picture(ch, n, chat, path):
    try:  # 1-yo'l: postni o'zimizga uzatib, rasmini olamiz va xabarni o'chiramiz
        r = tg("forwardMessage", chat_id=chat, from_chat_id="@" + ch, message_id=n, disable_notification=True)
        try:
            tg("deleteMessage", chat_id=chat, message_id=r["message_id"])
        except Exception:
            pass
        f = biggest(r)
        if f:
            return fetch(f, path)
        print("masjid posti turi:", [k for k in r if k not in ("chat", "from")], flush=True)
    except Exception as e:
        print("masjid rasmi, 1-yo'l:", hide(e), flush=True)
    if not BIG:
        raise Fail("rasmni olib bo'lmadi")
    asyncio.run(grab(ch, n, path))  # 2-yo'l: API_ID va API_HASH orqali


def valid(times, est, day_no, text):
    """5 vaqt, sanasi to'g'ri va hisoblangan vaqtga mos bo'lsagina qabul qilinadi."""
    if len(times) != 5 or not re.search(rf"(?<!\d){day_no}(?!\d)", text):
        return False
    lim = [(est[0] - 6, est[1] + 2), (est[2] - 6, est[2] + 100), (est[3] - 12, est[3] + 70), (est[4] - 4, est[4] + 25), (est[5] - 12, est[5] + 80)]
    return all(a <= t <= b for t, (a, b) in zip(times, lim))


def read_picture(path, est, day):
    from PIL import Image
    im = Image.open(path).convert("L")
    im = im.resize((1080, round(im.height * 1080 / im.width)))
    seen = []
    for cut, light in ((70, False), (105, False), (200, True), (45, False)):
        im.point(lambda v: (0 if v > cut else 255) if light else (0 if v < cut else 255)).save(path + ".png")
        for psm in ("11", "4"):
            t = subprocess.run(["tesseract", path + ".png", "-", "--psm", psm, "-l", "eng"], capture_output=True, text=True, errors="replace", timeout=240).stdout
            times = sorted({int(a) * 60 + int(b) for a, b in re.findall(r"(?<!\d)([01]\d|2[0-3])\s?:\s?([0-5]\d)(?!\d)", t)})
            if valid(times, est, day.day, t):
                return [clock(x) for x in times]
            seen.append([clock(x) for x in times])
    raise Fail(f"vaqtlar shubhali: {seen[:3]}")


def from_muslim(lat, lon, day):
    t = strip(page("https://muslim.uz/uz"))
    lab = [r"(?:Tong|Bomdod|Тонг|Бомдод)", r"(?:Quyosh|Қуёш)", r"(?:Peshin|Пешин)", r"(?:Asr|Аср)", r"(?:Shom|Шом)", r"(?:Xufton|Хуфтон)"]
    m = re.search(r"\D{1,12}?".join(rf"{x}\D{{1,12}}?(\d\d:\d\d)" for x in lab), t, re.I)
    if not m:
        raise Fail("muslim.uz jadvali topilmadi")
    base = [int(x[:2]) * 60 + int(x[3:]) for x in m.groups()]
    when = day
    for x in re.finditer(r"(\d{1,2})[\s-]+([A-Za-zА-Яа-яўқғҳ]+),?\s+(20\d\d)", t):
        k = next((i for i, n in enumerate(MONTH) if x[2].lower().startswith(n)), None)
        if k is not None:
            when = datetime.date(int(x[3]), k + 1, int(x[1]))
            break
    if abs((day - when).days) > 3:
        raise Fail("muslim.uz sanasi eski")
    there = sun_times(*TOSHKENT, when)
    if any(abs(a - b) > 15 for a, b in zip(base, there)):
        raise Fail("muslim.uz vaqtlari shubhali")
    here = sun_times(lat, lon, day)  # shahar va kun farqi quyosh bo'yicha
    return [clock(a + b - c) for a, b, c in zip(base, here, there)], hijri(t, day) if when == day else None


def find_namoz(q):
    day, lat, lon, why = datetime.date.fromisoformat(q["date"]), float(q["lat"]), float(q["lon"]), ""
    ch = q.get("ch") if re.fullmatch(r"[A-Za-z]\w{3,31}", q.get("ch") or "") else None
    entry = hij = bad = None
    try:
        entry, hij = from_muslim(lat, lon, day)
    except Exception as e:
        print("muslim.uz:", type(e).__name__, hide(e), flush=True)
        bad = hide(e) if isinstance(e, Fail) else "muslim.uz ochilmadi"
    if ch:
        try:
            n = find_post(page(f"https://t.me/s/{ch}?q=%23namoz_vaqtlari"), ch, day) or find_post(page(f"https://t.me/s/{ch}"), ch, day)
            if not n:
                raise Fail("shu kunning posti hali yo'q")
            n, h = n
            hij = h or hij
            with tempfile.TemporaryDirectory() as d:
                get_picture(ch, n, q["chat"], f"{d}/p")
                t = read_picture(f"{d}/p", sun_times(lat, lon, day), day)
            return {"state": "done", "by": "masjid", "times": t, "link": f"https://t.me/{ch}/{n}", "entry": entry, "hijri": hij}
        except Exception as e:
            why = hide(e) if isinstance(e, Fail) else type(e).__name__
            print("masjid:", type(e).__name__, hide(e), flush=True)
    if entry:
        return {"state": "done", "by": "muslim", "times": entry, "link": "https://muslim.uz", "why": why, "entry": entry, "hijri": hij}
    return {"state": "fail", "err": (why + "; " if why else "") + bad}


# ---------- Ramazon taqvimi rasmdan ----------

def words(im, psm, d):
    """Rasmdagi vaqtlar [(daqiqa, x, y)] va kun raqamlari [(son, x, y)]."""
    im.save(f"{d}/w.png")
    t = subprocess.run(["tesseract", f"{d}/w.png", "-", "--psm", psm, "-l", "eng", "tsv"], capture_output=True, text=True, errors="replace", timeout=400).stdout
    times, nums = [], []
    for r in t.splitlines()[1:]:
        c = r.split("\t")
        if len(c) < 12 or not c[11].strip() or float(c[10]) < 20:
            continue
        x, y, w, h, v = int(c[6]), int(c[7]), int(c[8]), int(c[9]), c[11].strip()
        found = list(re.finditer(r"(?<!\d)([012]?\d)\s?[:.\-–;]\s?([0-5]\d)(?!\d)", v))
        for m in found:
            if int(m[1]) < 24:
                times.append((int(m[1]) * 60 + int(m[2]), x + w * (m.start() + m.end()) / 2 / len(v), y + h / 2))
        m = re.match(r"\D?0?(\d{1,2})(?!\d)", v)
        if m and 1 <= int(m[1]) <= 31:
            nums.append((int(m[1]), x + w / 2, y + h / 2))
    return times, nums


def groups(vals, gap):
    out = []
    for v in sorted(vals):
        if out and v - out[-1][-1] <= gap:
            out[-1].append(v)
        else:
            out.append([v])
    return out


def middle(v):
    v = sorted(v)
    return v[len(v) // 2]


def table(times, nums, W, est, guess):
    """Vaqtlardan jadval yig'adi: {kun: (saharlik, iftorlik)}. Hisoblangan vaqtga yaqin bo'lmagani olinmaydi."""
    days = [est(guess + datetime.timedelta(i)) for i in range(-2, 32)]
    near = lambda t, k: any(abs(t - e[k]) <= 12 for e in days)
    sah, ift = [x for x in times if near(x[0], 0)], [x for x in times if near(x[0], 4)]
    cols = [g for g in groups([x[1] for x in sah], W * 0.03) if len({round(x[2] / 12) for x in sah if g[0] <= x[1] <= g[-1]}) >= 5]
    if not cols:
        return None
    size = lambda g: len(groups([x[2] for x in sah if g[0] <= x[1] <= g[-1]], 6))
    if len(cols) > 1 and size(cols[0]) >= 24:
        cols = cols[:1]  # bitta uzun jadvalda ikkita yaqin ustun (saharlik va bomdod): birinchisi
    ys = [[middle(g) for g in groups([x[2] for x in sah if c[0] <= x[1] <= c[-1]], 6)] for c in cols]
    steps = [b - a for y in ys for a, b in zip(y, y[1:])]
    step = middle(steps)
    good = [a for a in steps if abs(a - step) < step * 0.25]
    step = sum(good) / len(good)
    top = min(y[0] for y in ys)
    # qatorlar bir tekis bo'lmasa ham, har qadam alohida sanaladi
    place = []
    for y in ys:
        at, m = round((y[0] - top) / step), {}
        for i, v in enumerate(y):
            at += round((v - y[i - 1]) / step) if i else 0
            m[v] = at
        place.append(m)
    per = max(max(m.values()) for m in place) + 1
    if per * len(cols) > 33 + per:
        return None
    a_votes, b_votes, dom, num = {}, {}, {}, {}
    for p, (c, m) in enumerate(zip(cols, place)):
        right = cols[p + 1][0] if p + 1 < len(cols) else W * 2
        left = cols[p - 1][-1] if p else 0
        cx = middle(c)
        pick = lambda y: next((i for v, i in m.items() if abs(v - y) < step * 0.4), None)
        gaps = [min((b[1] - cx for b in ift if cx < b[1] < right and abs(b[2] - v) < step * 0.4), default=None) for v in m]
        gaps = [g for g in gaps if g is not None]
        if len(gaps) < 4:
            return None
        dx = middle(gaps)
        for t, x, y in sah:
            if c[0] <= x <= c[-1] and pick(y) is not None:
                a_votes.setdefault(p * per + pick(y), []).append(t)
        for t, x, y in ift:
            if abs(x - cx - dx) < W * 0.03 and pick(y) is not None:
                b_votes.setdefault(p * per + pick(y), []).append(t)
        for n, x, y in nums:
            if left + (dx * 1.2 if p else 0) < x < c[0] - 5 and pick(y) is not None:
                num.setdefault(p * per + pick(y), set()).add(n)
    # sana: qatordagi kun raqamlari qaysi boshlanishga mos kelsa
    score = lambda k: sum((guess + datetime.timedelta(k + i)).day in v for i, v in num.items())
    best = max(range(-3, 9), key=lambda k: (score(k), -abs(k)))
    sure = score(best) >= max(5, len(num) * 0.5)
    first = guess + datetime.timedelta(best if sure else 0)
    skip = max(range(0, 9), key=lambda k: (sum(i + 1 + k in v for i, v in num.items()), -k))  # yuqoridan o'qilmay qolgan qatorlar
    skip = skip if sum(i + 1 + skip in v for i, v in num.items()) >= max(5, len(num) * 0.5) else 0
    top_vote = lambda v: (lambda c: c[0][0] if len(c) == 1 or c[0][1] > c[1][1] else None)(collections.Counter(v).most_common(2))
    res = {}
    for k, votes in ((0, a_votes), (4, b_votes)):
        val = {i: top_vote(v) for i, v in votes.items()}
        off = {i: v - est(first + datetime.timedelta(i))[k] for i, v in val.items() if v is not None and 0 <= i < 31}
        for i, r in off.items():  # qo'shni kunlardan ajralib qolgan vaqt xato o'qilgan
            by = [off[j] for j in off if j != i and abs(j - i) <= 5]
            if len(by) >= 3 and abs(r - middle(by)) <= 2:
                res.setdefault(i, {})[k] = val[i]
    rows = {first + datetime.timedelta(i): (v[0], v[4]) for i, v in sorted(res.items()) if len(v) == 2 and i + skip < 30}
    solid = sum(1 for i in res if len(a_votes.get(i, [])) > 1 and len(b_votes.get(i, [])) > 1)
    return {"rows": rows, "sure": sure, "start": first - datetime.timedelta(skip), "solid": solid} if rows else None


def read_calendar(path, lat, lon, guess):
    from PIL import Image, ImageOps, ImageFilter, ImageChops
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    k = min(2600 / im.height, 2400 / im.width)
    g = ImageOps.autocontrast(im.convert("L").resize((round(im.width * k), round(im.height * k)), Image.LANCZOS))
    est = functools.lru_cache(None)(lambda day: sun_times(lat, lon, day))
    flat = lambda a: ImageOps.autocontrast(ImageChops.subtract(a, a.filter(ImageFilter.BoxBlur(40)), 1, 128), cutoff=1)
    times, nums, best = [], [], None
    with tempfile.TemporaryDirectory() as d:
        for f, psm in ((lambda: g, "6"), (lambda: g, "11"), (lambda: flat(g), "11"), (lambda: ImageOps.invert(flat(g)), "6")):
            a, b = words(f(), psm, d)
            times += a
            nums += b
            r = table(times, nums, g.width, est, guess) if len(times) > 20 else None
            if r and (not best or len(r["rows"]) >= len(best["rows"])):
                best = r
            if best and best["solid"] >= 29 and len(best["rows"]) >= 29:
                break
    if not best or len(best["rows"]) < 15:
        raise Fail("rasmdagi jadval aniq o'qilmadi")
    out = []
    for day, (a, b) in best["rows"].items():
        here, there = est(day), sun_times(*TOSHKENT, day)
        out.append([day.isoformat(), clock(a), clock(b), round(here[0] - there[0]), round(here[4] - there[4])])
    return {"rows": out, "sure": best["sure"], "start": best["start"].isoformat()}


def find_calendar(ch, guess):
    """Masjid kanalidan shu yilgi Ramazon taqvimi rasmli postlarini topadi, yangisi oldin."""
    found = {}
    for w in ("Рамазон", "Ramazon", "тақвим", "taqvim"):
        text = page(f"https://t.me/s/{ch}?q=" + urllib.parse.quote(w))
        parts = re.split(rf'data-post="{re.escape(ch)}/(\d+)"', text, flags=re.I)
        for n, body in zip(parts[1::2], parts[2::2]):
            t, at = strip(body).lower(), re.search(r'datetime="(\d{4}-\d\d-\d\d)', body)
            if at and "message_photo" in body and re.search(r"ramazon|рамазон", t) and re.search(r"taqvim|тақвим|saharlik|саҳарлик|iftor|ифтор", t):
                if -45 <= (datetime.date.fromisoformat(at[1]) - guess).days <= 10:
                    found[int(n)] = 1
    return sorted(found, reverse=True)[:4]


def calendar(j):
    lat, lon, guess = float(j["lat"]), float(j["lon"]), datetime.date.fromisoformat(j["day"])
    with tempfile.TemporaryDirectory() as d:
        if j.get("file"):
            fetch(j["file"], f"{d}/p")
            return read_calendar(f"{d}/p", lat, lon, guess)
        if not re.fullmatch(r"[A-Za-z]\w{3,31}", j.get("ch") or ""):
            raise Fail("kanal yo'q")
        posts = find_calendar(j["ch"], guess)
        for n in posts:
            try:
                get_picture(j["ch"], n, j["chat"], f"{d}/p")
                return {**read_calendar(f"{d}/p", lat, lon, guess), "link": f"https://t.me/{j['ch']}/{n}"}
            except Exception as e:
                print("taqvim:", n, type(e).__name__, hide(e), flush=True)
        raise Fail("taqvim rasmi bor, lekin aniq o'qilmadi" if posts else "taqvim hali qo'yilmagan")


def namoz(q):
    k = f"{q['date']}|{q.get('ch')}|{q['lat']}|{q['lon']}"
    with LOCK:
        s = NAMOZ.get(k)
        old = s and s["state"] != "wait" and time.time() - s["at"] > (300 if s["state"] == "fail" or s.get("why") else 43200)
        if s and not old:
            return s
        for x in [x for x, v in NAMOZ.items() if time.time() - v["at"] > 90000]:
            del NAMOZ[x]
        NAMOZ[k] = {"state": "wait", "at": time.time()}
    def go():
        try:
            r = find_namoz(q)
        except Exception as e:
            r = {"state": "fail", "err": type(e).__name__}
        NAMOZ[k] = {**r, "at": time.time()}
    threading.Thread(target=go, daemon=True).start()
    return NAMOZ[k]


def outside(q):
    """Ob-havo va kurs: Cloudflare'dan olib bo'lmasa, shu yerdan olinadi. Faqat shu ikki manzil."""
    if q.get("what") == "kurs":
        u = "https://cbu.uz/uz/arkhiv-kursov-valyut/json/" + (f"all/{q['date']}/" if re.fullmatch(r"\d{4}-\d\d-\d\d", str(q.get("date", ""))) else "")
    else:
        u = f"https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={float(q['lat']):.2f}&lon={float(q['lon']):.2f}"
    site = q.get("site") if str(q.get("site", "")).startswith("https://") else "https://t.me"
    with urllib.request.urlopen(urllib.request.Request(u, headers={"user-agent": f"post-bot/{VERSION} {site}"}), timeout=15) as r:
        return json.load(r)


def quality(q, dur):
    """Siqish darajasi: (uzun tomoni, crf, eng yuqori bitreyt). Avto: 3 daqiqadan uzun video kuchliroq siqiladi."""
    light = q == "light" or (q != "high" and dur > 180)
    return (960, 27, 1_400_000) if light else (1280, 25, 4_000_000)


# ---------- Obuna animatsiyasi ----------
# Istalgan kanal nomi va logotipi bilan shaffof fonli tugma chizadi yoki foydalanuvchining shaffof videosini oladi
SUB_W, SUB_H, SUB_FPS, SUB_LEN = 720, 200, 30, 6.7
# fon, hoshiya, nom, tugma (chap, o'ng), tugma yozuvi, bosilgandan keyingi fon va yozuv
SUB_LOOK = {
    "oq": ((255, 255, 255, 255), None, (15, 18, 28), ((24, 160, 251), (58, 84, 240)), (255, 255, 255), (236, 236, 243, 255), (22, 24, 34)),
    "qora": ((18, 20, 28, 250), (255, 255, 255, 40), (255, 255, 255), ((24, 160, 251), (58, 84, 240)), (255, 255, 255), (48, 51, 64, 255), (235, 238, 245)),
    "oyna": ((20, 28, 40, 130), (255, 255, 255, 150), (255, 255, 255), ((38, 190, 110), (22, 150, 82)), (255, 255, 255), (255, 255, 255, 70), (255, 255, 255)),
    "rang": ((225, 48, 108, 255), None, (255, 255, 255), ((255, 255, 255), (255, 255, 255)), (190, 30, 100), (255, 255, 255, 75), (255, 255, 255)),
}


def ease(t, a, b):
    t = min(1, max(0, (t - a) / (b - a)))
    return t * t * (3 - 2 * t)


def pop(t, a, b):
    """0 dan 1 gacha, oxirida ozgina oshib qaytadi."""
    t = min(1, max(0, (t - a) / (b - a)))
    return 1 + 2.4 * (t - 1) ** 3 + 1.4 * (t - 1) ** 2


def mix(a, b, k):
    return tuple(round(x + (y - x) * k) for x, y in zip(a, b))


def ramp(w, h, a, b):
    from PIL import Image
    line = Image.new("RGB", (256, 1))
    for i in range(256):
        line.putpixel((i, 0), mix(a, b, i / 255))
    return line.resize((max(1, w), max(1, h)), Image.BILINEAR)


def capsule(w, h, k=3):
    from PIL import Image, ImageDraw
    m = Image.new("L", (max(1, w) * k, max(1, h) * k), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, m.width - 1, m.height - 1), min(m.size) / 2, fill=255)
    return m.resize((max(1, w), max(1, h)), Image.LANCZOS)


def avatar(logo, name, d, font):
    """Doira logotip, atrofida rangli halqa. Logotip bo'lmasa, nomning birinchi harfi."""
    from PIL import Image, ImageDraw
    k = 3
    D, ring = d * k, round(d * k * 0.045)
    out = Image.new("RGBA", (D, D))
    halo = Image.new("RGB", (D, D))
    cols = [(250, 160, 60), (225, 48, 108), (150, 50, 190), (90, 80, 220), (225, 48, 108), (250, 160, 60)]
    px = Image.new("RGB", (len(cols), 1))
    px.putdata(cols)
    halo.paste(px.resize((D, D), Image.BICUBIC).rotate(60, Image.BICUBIC, fillcolor=cols[1]))
    out.paste(halo, (0, 0), capsule(D, D, 1))
    white = D - 2 * ring
    out.paste((255, 255, 255, 255), (ring, ring, ring + white, ring + white), capsule(white, white, 1))
    pic = white - 2 * ring
    if logo:
        im = logo.convert("RGBA")
        s = min(im.size)
        if max(im.size) <= s * 1.15:
            im = im.crop(((im.width - s) // 2, (im.height - s) // 2, (im.width + s) // 2, (im.height + s) // 2)).resize((pic, pic), Image.LANCZOS)
        else:  # cho'zinchoq logotip kesilmaydi, doira ichiga sig'diriladi
            im.thumbnail((round(pic * 0.86),) * 2, Image.LANCZOS)
        face = Image.new("RGBA", (pic, pic), (255, 255, 255, 255))
        face.alpha_composite(im, ((pic - im.width) // 2, (pic - im.height) // 2))
    else:
        face = ramp(pic, pic, (24, 160, 251), (58, 84, 240)).convert("RGBA")
        letter = next((c for c in name if c.isalnum()), "K").upper()
        ImageDraw.Draw(face).text((pic / 2, pic / 2), letter, font=font(round(pic * 0.52)), fill="white", anchor="mm")
    out.paste(face, (2 * ring, 2 * ring), capsule(pic, pic, 1))
    return out.resize((d, d), Image.LANCZOS)


def sub_frames(name, logo, style, font, scale=1.0, words=("Obuna bo‘lish", "Obuna bo‘ldim")):
    """Har kadr uchun RGBA rasm beradi. Bir xil kadrlar qayta chizilmaydi."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter
    back, edge, ink, grad, btn_ink, done_bg, done_ink = SUB_LOOK.get(style, SUB_LOOK["oq"])
    ring = (255, 255, 255) if sum(grad[0]) < 700 else (120, 20, 70)  # oq tugmada bosish belgisi ham ko'rinsin
    S = lambda v: max(1, round(v * scale))
    W, H, ph, full, cx, cy = S(SUB_W), S(SUB_H), S(98), S(600), S(SUB_W) // 2, S(SUB_H) // 2
    av = avatar(logo, name, S(86), font)
    bh, small = S(58), font(S(25))
    bw = round(max(small.getlength(w) for w in words)) + S(44)
    # nom sig'maguncha kichrayadi, juda uzuni qisqartiriladi
    room, size = full - S(6) - S(86) - S(16) - bw - S(20) - S(12), 31
    while size > 21 and font(S(size)).getlength(name) > room:
        size -= 1
    big, label = font(S(size)), name
    while big.getlength(label) > room and len(label) > 2:
        label = label[:-2].rstrip(" .…") + "…"
    text = Image.new("RGBA", (round(big.getlength(label)) + S(4), ph))
    ImageDraw.Draw(text).text((0, ph / 2), label, font=big, fill=ink + (255,), anchor="lm")
    full = min(full, S(6) + S(86) + S(16) + text.width + S(24) + bw + S(20))  # qisqa nomda tugma ham ixcham

    def button(k_done, squeeze):
        """squeeze: 0 to'liq tugma, 1 doira ichida belgi."""
        w = round(bw + (bh - bw) * squeeze)
        im = Image.new("RGBA", (w, bh))
        im.paste(ramp(w, bh, *grad), (0, 0), capsule(w, bh))
        if k_done:
            top = Image.new("RGBA", (w, bh))
            top.paste(done_bg, (0, 0, w, bh))
            top.putalpha(ImageChops.multiply(capsule(w, bh), Image.new("L", (w, bh), done_bg[3])))
            im = Image.blend(im, top, k_done)
        d = ImageDraw.Draw(im)
        a = max(0, 1 - squeeze * 2.5)
        if a:
            t = Image.new("RGBA", im.size)
            ImageDraw.Draw(t).text((w / 2, bh / 2), words[1 if k_done else 0], font=small, fill=(done_ink if k_done else btn_ink) + (round(255 * a),), anchor="mm")
            im.alpha_composite(t)
        if squeeze > 0.6:
            k = 3
            c = Image.new("RGBA", (bh * k, bh * k))
            p = [(0.30, 0.52), (0.44, 0.66), (0.71, 0.37)]
            ImageDraw.Draw(c).line([(x * bh * k, y * bh * k) for x, y in p], fill=(done_ink if k_done > 0.5 else btn_ink) + (round(255 * (squeeze - 0.6) / 0.4),), width=round(bh * k * 0.085), joint="curve")
            im.alpha_composite(c.resize((bh, bh), Image.LANCZOS), ((w - bh) // 2, 0))
        return im

    def draw(t):
        im = Image.new("RGBA", (W, H))
        size_ = pop(t, 0, 0.4) if t < 3 else 1 - ease(t, 6.3, 6.66)
        if size_ <= 0.02:
            return im
        k = pop(t, 0.85, 1.45) if t < 3 else 1 - ease(t, 5.2, 5.65)
        w = round(ph + (full - ph) * max(0, k))
        x0 = cx - w // 2
        shape = capsule(w, ph)
        # soya
        sh = Image.new("L", (W, H))
        sh.paste(shape.point(lambda v: v * 80 // 255), (x0, cy - ph // 2 + S(7)))
        sh = sh.filter(ImageFilter.GaussianBlur(S(9)))
        if back[3] < 200:  # shaffof tugma ostidan soya ko'rinmasin
            hole = Image.new("L", (W, H))
            hole.paste(shape, (x0, cy - ph // 2))
            sh = ImageChops.subtract(sh, hole)
        im.putalpha(sh)
        body = Image.new("RGBA", (w, ph), back[:3] + (0,))
        body.putalpha(shape.point(lambda v: v * back[3] // 255))
        if edge:
            e = S(2)
            inner = Image.new("L", (w, ph))
            inner.paste(capsule(w - 2 * e, ph - 2 * e), (e, e))
            line = Image.new("RGBA", (w, ph), edge[:3] + (0,))
            line.putalpha(ImageChops.subtract(shape, inner).point(lambda v: v * edge[3] // 255))
            body.alpha_composite(line)
        a = ease(t, 1.3, 1.7) if t < 3 else 1 - ease(t, 5.0, 5.25)
        if a > 0:
            inside = Image.new("RGBA", (w, ph))
            inside.alpha_composite(text, (S(6) + S(86) + S(16) + round(S(14) * (1 - a)), 0))
            press = 1 - 0.07 * (ease(t, 2.3, 2.42) - ease(t, 2.5, 2.65))
            squeeze = ease(t, 2.65, 2.95) - ease(t, 3.55, 3.85)
            b = button(ease(t, 3.4, 3.6), squeeze)
            s = press * (pop(t, 1.4, 1.8) if t < 3 else 1)
            if abs(s - 1) > 0.004:
                b = b.resize((max(1, round(b.width * s)), max(1, round(b.height * s))), Image.LANCZOS)
            bx, by = full - S(20) - bw // 2, ph // 2
            at = (bx - b.width // 2 - (full - w), by - b.height // 2)
            if at[0] > 0:
                inside.alpha_composite(b, at)
            tap = ease(t, 2.05, 2.2) - ease(t, 2.5, 2.65)
            if tap > 0:
                r = S(20 + 5 * ease(t, 2.3, 2.45))
                q = Image.new("RGBA", (r * 6, r * 6))
                ImageDraw.Draw(q).ellipse((3, 3, r * 6 - 4, r * 6 - 4), fill=ring + (round(120 * tap),), outline=ring + (round(240 * tap),), width=S(3) * 3)
                q = q.resize((r * 2, r * 2), Image.LANCZOS)
                inside.alpha_composite(q, (bx - r, by - r))
            if a < 1:
                inside.putalpha(inside.getchannel("A").point(lambda v: round(v * a)))
            body.alpha_composite(inside)
        # logotip: chiqishda va ketishda aylanadi
        turn = math.cos(math.pi * 2 * ease(t, 0.1, 0.85)) if t < 3 else math.cos(math.pi * 2 * ease(t, 5.6, 6.35))
        f = av if abs(turn) > 0.995 else av.resize((max(2, round(av.width * abs(turn))), av.height), Image.LANCZOS)
        body.alpha_composite(f, (S(6) + (av.width - f.width) // 2, (ph - av.height) // 2))
        im.alpha_composite(body, (x0, cy - ph // 2))
        tilt = -2.2 * math.sin(math.pi * min(1, max(0, (t - 0.85) / 0.75)))
        if abs(tilt) > 0.05:
            im = im.rotate(tilt, Image.BICUBIC, center=(cx, cy))
        if abs(size_ - 1) > 0.004:
            q = im.resize((max(1, round(W * size_)), max(1, round(H * size_))), Image.LANCZOS)
            im = Image.new("RGBA", (W, H))
            if size_ > 1:
                im = q.crop(((q.width - W) // 2, (q.height - H) // 2, (q.width - W) // 2 + W, (q.height - H) // 2 + H))
            else:
                im.alpha_composite(q, ((W - q.width) // 2, (H - q.height) // 2))
        return im

    last = None
    for i in range(round(SUB_LEN * SUB_FPS)):
        t = i / SUB_FPS
        still = 1.85 < t < 2.0 or 3.0 < t < 3.35 or 3.9 < t < 4.95
        if not (still and last and last[1]):
            last = (draw(t), still)
        yield last[0]


def sub_own(path):
    """Foydalanuvchining shaffof videosi: (dekoder, qirqish, asosiy qismi eni va bo'yi, markazi, davomiyligi)."""
    from PIL import Image
    log = subprocess.run([FF, "-hide_banner", "-i", path], capture_output=True, text=True, errors="replace", timeout=60).stderr
    c = re.search(r"Video: (\w+)", log)
    size = re.search(r"Video: .*?[ ,](\d{2,5})x(\d{2,5})", log)
    if not c or not size:
        raise Fail("Animatsiya fayli ochilmadi.")
    if "Duration: N/A" in log:
        raise Fail("Bu animatsiya emas, qimirlamaydigan rasm.")
    dec = {"vp9": ["-c:v", "libvpx-vp9"], "vp8": ["-c:v", "libvpx"]}.get(c[1], [])
    dur, w, h = seconds(log), int(size[1]), int(size[2])
    if dur > 15:
        raise Fail("Animatsiya 15 soniyadan qisqa bo'lsin.")
    if w * h > 1920 * 1920:
        raise Fail("Animatsiya o'lchami juda katta.")
    sw = 360
    sh = max(2, round(h * sw / w))
    q = subprocess.run([FF, "-v", "error", *dec, "-i", path, "-vf", f"fps=4,scale={sw}:{sh},format=rgba", "-f", "rawvideo", "-"], capture_output=True, timeout=300).stdout
    step, boxes = sw * sh * 4, []
    for i in range(len(q) // step):
        a = Image.frombytes("RGBA", (sw, sh), q[i * step:(i + 1) * step]).getchannel("A")
        if a.getextrema()[0] > 200:
            raise Fail("Animatsiyaning foni shaffof emas. Fonsiz .webm yoki .mov faylni «fayl» qilib yuboring.")
        b = a.point(lambda v: 255 if v > 40 else 0).getbbox()
        if b:
            boxes.append(b)
    if not boxes:
        raise Fail("Animatsiya bo'm-bo'sh ko'rindi.")
    k = w / sw
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    wide = sorted(boxes, key=lambda b: b[2] - b[0])[len(boxes) * 3 // 4]  # to'liq ochilgan holati
    x0, y0, x1, y1 = max(0, x0 - 8), max(0, y0 - 8), min(sw, x1 + 8), min(sh, y1 + 8)
    crop = (round(x0 * k), round(y0 * k), max(2, round((x1 - x0) * k)), max(2, round((y1 - y0) * k)))
    return dec, crop, (wide[2] - wide[0]) * k, (wide[3] - wide[1]) * k, (wide[0] + wide[2]) / 2 * k - crop[0], (wide[1] + wide[3]) / 2 * k - crop[1], dur


def sub_layer(sub, w, h, dur, d):
    """(ffmpeg kirishi, filtri, x, y) yoki video juda qisqa bo'lsa None."""
    base = min(w, 0.9 * h) * min(110, max(40, float(sub.get("size") or 80))) / 100
    full = base * 600 / SUB_W  # tugmaning o'zi
    if sub.get("file"):
        fetch(sub["file"], f"{d}/own")
        dec, (cx, cy, cw, ch), bw, bh, mx, my, long = sub_own(f"{d}/own")
        k = min(full / bw, h * 0.45 / bh)
        W, H = max(2, round(cw * k)), max(2, round(ch * k))
        box, mid, src = (bw * k, bh * k), (mx * k, my * k), [*dec, "-i", f"{d}/own"]
        vf = f"crop={cw}:{ch}:{cx}:{cy},scale={W}:{H},format=rgba"
    else:
        long = SUB_LEN
        box, vf = (full, base * 98 / SUB_W), "format=rgba"
    if dur < long + 0.8:
        return None
    if not sub.get("file"):
        from PIL import Image
        name = re.sub(r"\s+", " ", re.sub(r"[^\w\s.,'’‘ʻʼ`\"&+\-–|@#!?/()№:]", "", str(sub.get("name") or ""))).strip() or "Kanal"
        logo = None
        if sub.get("logo"):
            try:
                fetch(sub["logo"], f"{d}/pic")
                logo = Image.open(f"{d}/pic")
                logo.load()
            except Exception as e:
                print("obuna logotipi:", type(e).__name__, hide(e), flush=True)
                logo = None
        words = ("Обуна бўлиш", "Обуна бўлдим") if re.search("[А-Яа-яЎўҚқҒғҲҳ]", name) else ("Obuna bo‘lish", "Obuna bo‘ldim")
        p = None
        for im in sub_frames(name, logo, sub.get("look"), font, base / SUB_W, words):
            if not p:
                mid = (im.width / 2, im.height / 2)
                p = subprocess.Popen([FF, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{im.width}x{im.height}", "-r", str(SUB_FPS), "-i", "-", "-c:v", "qtrle", "-pix_fmt", "argb", f"{d}/sub.mov"], stdin=subprocess.PIPE)
            p.stdin.write(im.tobytes())
        p.stdin.close()
        if p.wait():
            raise Fail("Obuna animatsiyasi chizilmadi.")
        src = ["-i", f"{d}/sub.mov"]
    when = sub.get("when")
    at = (dur - long) / 2 if when == "mid" else dur - long - 0.4 if when == "end" else min(2, dur - long - 0.4)
    pos = sub.get("pos") if re.fullmatch("[tcb][lcr]", str(sub.get("pos"))) else "cc"
    # markaz atrofidagi nuqtalar; tugma hech qachon chekkaga chiqib ketmaydi
    x = w * {"l": 0.32, "c": 0.5, "r": 0.68}[pos[1]]
    y = h * {"t": 0.32, "c": 0.5, "b": 0.68}[pos[0]]
    fit = lambda v, half, side, gap: min(max(v, half + side * gap), side - half - side * gap) if half * 2 < side * (1 - 2 * gap) else side / 2
    x, y = fit(x, box[0] / 2, w, 0.05), fit(y, box[1] / 2, h, 0.12)
    return ["-itsoffset", f"{max(0.1, at):.3f}", *src], vf, round(x - mid[0]), round(y - mid[1])


def render(src, mark, m, d, tick=lambda n: None, sub=None, q=None, strict=False):
    """src videoga mark belgisini qo'yadi. Qaytaradi: fayl, muqova, eni, bo'yi, davomiyligi."""
    first, out, thumb = f"{d}/f.png", f"{d}/out.mp4", f"{d}/t.jpg"
    log = ff("-i", src, "-map", "0:v:0", "-frames:v", 1, first)  # burilgan videoda ham to'g'ri o'lcham chiqadi
    w, h = png_size(first)
    dur = seconds(log)
    side, crf, top = quality(m.get("q") if m else q, dur)
    k = min(1, side / max(w, h))
    w, h = max(2, round(w * k / 2) * 2), max(2, round(h * k / 2) * 2)
    own = os.path.getsize(src) * 8 / dur  # asl fayldan og'ir bo'lib ketmasin, chegaradan ham oshmasin
    room = (190 if BIG else 46) * MB * 8 / dur * 0.92 - 130_000
    rate = int(max(250_000, min(top, own * 1.05, room)))
    inputs, graph, now = ["-i", src], f"[0:v:0]scale={w}:{h},setsar=1[v]", "v"
    if m:
        lw, lh, x, y = place(w, h, m)
        x, y = path(w, h, lw, lh, x, y, pace(min(w, h), m), m.get("move"))
        inputs += ["-i", mark]
        graph += f";[1:v]scale={lw}:{lh},format=rgba,colorchannelmixer=aa={m['opacity'] / 100}[m];[v][m]overlay='{x}':'{y}'[w]"
        now = "w"
    layer = None
    if sub:
        try:
            layer = sub_layer(sub, w, h, dur, d)
        except Exception as e:  # animatsiya chiqmasa ham post to'xtab qolmaydi
            if strict:
                raise
            print("obuna animatsiyasi:", type(e).__name__, hide(e), flush=True)
    if layer:
        n = 2 if m else 1
        inputs += layer[0]
        graph += f";[{n}:v:0]{layer[1]}[s];[{now}][s]overlay={layer[2]}:{layer[3]}:eof_action=pass[z]"
        now = "z"
    graph += f";[{now}]format=yuv420p[o]"
    for audio in (["-c:a", "copy"], ["-c:a", "aac", "-b:a", "128k"]):
        try:
            ff(*inputs, "-filter_complex", graph, "-map", "[o]", "-map", "0:a:0?", "-c:v", "libx264", "-preset", PRESET, "-crf", crf,
               "-maxrate", rate, "-bufsize", rate * 2, "-threads", 2, *audio, "-movflags", "+faststart", out, limit=9000, tick=tick, dur=dur)
            break
        except Fail:
            if audio[1] == "aac":
                raise
    if os.path.getsize(out) > 49 * MB and not BIG:
        raise Fail("Tayyor video 50 MB dan oshib ketdi, buning uchun API_ID va API_HASH kerak.")
    ff("-ss", min(1, dur / 3), "-i", out, "-frames:v", 1, "-vf", "scale='if(gt(iw,ih),320,-2)':'if(gt(iw,ih),-2,320)'", "-q:v", 5, thumb)
    return out, thumb if os.path.exists(thumb) else None, w, h, dur


def demo_clip(d):
    """Sinov videosi uchun 12 soniyalik oddiy fon: harakatni postsiz ko'rish uchun."""
    from PIL import Image
    top, bottom = (28, 74, 120), (226, 168, 110)
    im = Image.new("RGB", (1, 960))
    for y in range(960):
        im.putpixel((0, y), tuple(round(a + (b - a) * y / 959) for a, b in zip(top, bottom)))
    im.resize((540, 960)).save(f"{d}/fon.png")
    ff("-loop", 1, "-framerate", 24, "-t", 12, "-i", f"{d}/fon.png", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", f"{d}/in.mp4")
    return f"{d}/in.mp4"


def drop(chat, r):
    try:
        tg("deleteMessage", chat_id=chat, message_id=r["message_id"])
    except Exception:
        pass


def work(j, tick=lambda n: None):
    t0, kind, chat = time.time(), j.get("kind", "video"), j["chat"]
    if kind == "taqvim":
        j["meta"] = calendar(j)
        print(f"tayyor: taqvim, {len(j['meta']['rows'])} kun, {time.time() - t0:.0f}s", flush=True)
        return "taqvim"
    with tempfile.TemporaryDirectory() as d:
        src, mark = f"{d}/in", f"{d}/m"
        if kind in ("card", "daily"):
            if j.get("mark"):
                fetch(j["mark"]["file"], mark)
            logo = mark if j.get("mark") else None
            if kind == "card":
                draw_card(j["art"], logo, f"{d}/card.jpg")
            else:
                if j.get("clip"):
                    try:
                        fetch(j["clip"], src)
                        out, thumb, dur, _ = daily_video(j["art"], src, logo, j.get("sound"), d, tick)
                        r = send_video(chat, out, thumb, 720, 1280, dur)
                        print(f"tayyor: kunlik video, {os.path.getsize(out) / MB:.1f} MB, {time.time() - t0:.0f}s", flush=True)
                        drop(chat, r)
                        return "v:" + (r.get("video") or r["document"])["file_id"]
                    except Exception as e:  # video chiqmasa, o'sha videoning bitta kadri ustiga rasm chiziladi
                        print("kunlik video:", type(e).__name__, hide(e), flush=True)
                        if os.path.exists(f"{d}/still.png"):
                            os.replace(f"{d}/still.png", f"{d}/bg")
                            j["bg"] = None
                if j.get("bg"):
                    fetch(j["bg"], f"{d}/bg")
                draw_daily(j["art"], f"{d}/bg" if os.path.exists(f"{d}/bg") else None, logo, f"{d}/card.jpg")
            r = send_file(chat, "sendPhoto", "photo", f"{d}/card.jpg", "card.jpg", "image/jpeg")
            print(f"tayyor: {kind}, {time.time() - t0:.0f}s", flush=True)
            try:
                tg("deleteMessage", chat_id=chat, message_id=r["message_id"])
            except Exception:
                pass
            return r["photo"][-1]["file_id"]
        if kind == "demo":
            if j.get("mark"):
                fetch(j["mark"]["file"], mark)
            out, thumb, w, h, dur = render(demo_clip(d), mark, j.get("mark"), d, tick, j.get("sub"), strict=True)
            r = send_video(chat, out, thumb, w, h, dur)
            print(f"tayyor: sinov videosi, {time.time() - t0:.0f}s", flush=True)
            drop(chat, r)
            return (r.get("video") or r.get("animation") or r["document"])["file_id"]
        get_video(j["file"], j.get("bytes", 0), src)
        t1 = time.time()
        if j.get("mark"):
            fetch(j["mark"]["file"], mark)
        if kind == "clip":
            out, thumb, dur, meta = cut_piece(src, j, d, tick)
            r = send_video(chat, out, thumb, 720, 1280, dur)
            print(f"tayyor: bo'lak {meta}, {time.time() - t0:.0f}s", flush=True)
            drop(chat, r)
            j["meta"] = meta
            return (r.get("video") or r["document"])["file_id"]
        if kind == "audio":
            out, thumb, info, name, mime = render_song(src, mark, j, d)
            t2 = time.time()
            r = send_file(chat, "sendAudio", "audio", out, name, mime, thumb, **info)
        elif kind == "video_note":
            out, side, dur = render_note(src, mark, j["mark"], d, tick)
            t2 = time.time()
            r = send_file(chat, "sendVideoNote", "video_note", out, "note.mp4", "video/mp4", length=side, duration=round(dur))
        else:
            out, thumb, w, h, dur = render(src, mark, j.get("mark"), d, tick, j.get("sub"), j.get("q"))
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
            f = work(j, lambda n, s=s: s.update(pct=n))
            s = {"state": "done", "file": f, **({"meta": j["meta"]} if j.get("meta") else {})}
        except Fail as e:
            s = {"state": "fail", "err": hide(e)[:200]}
        except Exception as e:
            print("xato:", type(e).__name__, hide(e), flush=True)
            s = {"state": "fail", "err": "Video serverda xato: " + type(e).__name__}
        JOBS[j["id"]] = {**s, "at": time.time()}
        if j.get("cb"):
            tell(j, s)


RUN = {"on": False, "again": False}


def runner(url):
    """Botdagi navbatni yurgizadi: postlar bittalab, har biri alohida so'rovda chiqadi."""
    bad = 0
    for _ in range(300):
        RUN["again"] = False
        try:
            req = urllib.request.Request(url, b"{}", {"x-key": KEY, "content-type": "application/json", "user-agent": "post-video"})
            with urllib.request.urlopen(req, timeout=150) as r:
                a = json.load(r)
            bad = 0
        except Exception as e:
            print("navbat:", type(e).__name__, hide(e), flush=True)
            bad += 1
            a = {"more": bad < 3, "wait": 10}
        if not a.get("more"):
            with LOCK:
                if not RUN["again"]:
                    RUN["on"] = False
                    return
        time.sleep(min(90, max(0.5, float(a.get("wait") or 1))))
    RUN["on"] = False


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
        rows = [f"✅ Video server ishlayapti, {VERSION}-versiya", "✅ BOT_TOKEN bor" if TOKEN else "❌ BOT_TOKEN yo'q: Environment bo'limiga qo'shing",
                "✅ 200 MB gacha video" if BIG else "➖ 20 MB gacha video (200 MB uchun API_ID va API_HASH kerak)"]
        self.reply(200, '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Video server</title>'
                   '<body style="font:18px/1.8 system-ui;max-width:600px;margin:40px auto;padding:0 16px">' + "<br>".join(rows), "text/html")

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        if self.path not in ("/job", "/state", "/data", "/namoz", "/run") or not self.mine() or n > 20000:
            return self.reply(403, {"ok": False})
        j = json.loads(self.rfile.read(n))
        if self.path == "/data":
            try:
                return self.reply(200, outside(j))
            except Exception as e:
                return self.reply(502, {"err": type(e).__name__})
        if self.path == "/run":
            with LOCK:
                start, RUN["on"], RUN["again"] = not RUN["on"], True, True
            if start:
                threading.Thread(target=runner, args=(j["cb"],), daemon=True).start()
            return self.reply(200, {"ok": True})
        if self.path == "/namoz":
            return self.reply(200, namoz(j))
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
        self.reply(200, {**s, "new": new, "v": VERSION, "big": BIG, "max": MAX_MB})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    threading.Thread(target=loop, daemon=True).start()
    port = int(os.environ.get("PORT", "10000"))
    print("Video server ishga tushdi, port", port, "chegara:", MAX_MB, "MB", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Web).serve_forever()
