import base64, json, os, re, tempfile, threading, time, urllib.parse, urllib.request, uuid
from flask import Flask, request

TG = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
GK = os.environ.get("GEMINI_API_KEY", "").strip()
MODEL = os.environ.get("VISION_MODEL", "gemini-3.5-flash-lite")
VOICE = os.environ.get("VOICE", "ml-IN-MidhunNeural")
TTS = os.environ.get("TTS_MODEL", "gemini-3.8-flash-lite-tts")
EVOICE = os.environ.get("EVOICE", "en-IN-NeerjaNeural")
RATE = os.environ.get("SPEECH_RATE", "-8%")
API = "https://api.telegram.org/bot{}/{}"

PROMPT = (
    "You describe photographs for a blind person who speaks Malayalam, in Kerala, India.\n"
    "Reply with exactly two blocks and nothing else:\n"
    "ENGLISH:\n<description>\n\nMALAYALAM:\n<same description in Malayalam script>\n"
    "How to describe, in both blocks:\n"
    "- Open with the one most important thing, in one short sentence.\n"
    "- Then say what else is there and where: left, right, top, bottom, middle, near, far, in front, behind, next to.\n"
    "- Give colours, and how many of the important things there are.\n"
    "- Read out every piece of visible text: signs, shop names, labels, prices, bus numbers, dates, names, amounts. Quote it exactly.\n"
    "- If there are people, say how many and what they seem to be doing. Never guess names, ages or relationships.\n"
    "- If something is blurry, dark, cut off or too small, say so plainly. Never fill a gap with a guess.\n"
    "- Four to eight short sentences in each block.\n"
    "English is simple everyday English. Malayalam is plain spoken Malayalam, because it is read aloud.\n"
    "No lists, headings, markdown or emoji."
)
ASK = "ഈ ഫോട്ടോയിൽ എന്താണുള്ളത്? ENGLISH, MALAYALAM എന്ന രണ്ട് ഭാഗങ്ങളായി വിവരിക്കുക."
HELLO = (
    "നമസ്കാരം. ഞാൻ ഒരു ഫോട്ടോ വായിക്കുന്ന ബോട്ട് ആണ്.\n\n"
    "ഒരു ഫോട്ടോ അയക്കൂ. ഞാൻ രണ്ട് മറുപടി തരും:\n"
    "1. ഫോട്ടോയിൽ എന്തുണ്ടെന്ന് എഴുത്തിൽ\n"
    "2. അതേ കാര്യം മലയാളം ശബ്ദസന്ദേശമായി"
)
SORRY = "ക്ഷമിക്കണം, ഈ ഫോട്ടോ വായിക്കാൻ കഴിഞ്ഞില്ല. വീണ്ടും ഒന്ന് അയച്ചു നോക്കൂ."

ASK_LANG = "ഏത് ഭാഷയിൽ വേണം?"

def call(method, params=None, timeout=60):
    data = urllib.parse.urlencode(params or {}).encode()
    req = urllib.request.Request(API.format(TG, method), data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = json.loads(r.read().decode())
    if not out.get("ok"):
        raise RuntimeError(out.get("description"))
    return out

def say(chat, text, reply=None):
    p = {"chat_id": chat, "text": text}
    if reply:
        p["reply_to_message_id"] = reply
    try:
        return call("sendMessage", p)
    except Exception as e:
        print("say failed", repr(e))

def typing(chat):
    try:
        call("sendChatAction", {"chat_id": chat, "action": "typing"}, timeout=20)
    except Exception as e:
        print("typing failed", repr(e))

def get_file(file_id):
    path = call("getFile", {"file_id": file_id})["result"]["file_path"]
    url = "https://api.telegram.org/file/bot%s/%s" % (TG, path)
    data = b""
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=120) as r:
                buf = b""
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    buf += chunk
            if buf:
                data = buf
                break
        except Exception as e:
            print("download attempt", attempt, repr(e))
        time.sleep(1 + attempt)
    if not data:
        raise RuntimeError("could not download the photo")
    low = path.lower()
    mime = "image/png" if low.endswith(".png") else "image/webp" if low.endswith(".webp") else "image/jpeg"
    return data, mime

def describe(data, mime):
    from google import genai
    client = genai.Client(api_key=GK)
    it = client.interactions.create(
        model=MODEL,
        system_instruction=PROMPT,
        input=[
            {"type": "text", "text": ASK},
            {"type": "image", "data": base64.b64encode(data).decode(), "mime_type": mime},
        ],
        store=False,
    )
    text = (it.output_text or "").strip()
    if not text:
        raise RuntimeError("empty")
    m = re.search(r"ENGLISH:\s*(.*?)\s*MALAYALAM:\s*(.*)", text, re.S | re.I)
    en, ml = (m.group(1).strip(), m.group(2).strip()) if m else (text, text)
    return (en or ml), (ml or en)

def _in_thread(fn):
    box = {}

    def run():
        try:
            box["ok"] = fn()
        except BaseException as e:
            box["err"] = e

    t = threading.Thread(target=run)
    t.start()
    t.join()
    if "err" in box:
        raise box["err"]
    return box.get("ok")

def speak(text, workdir, lang="ml"):
    text = re.sub(r"[*_#`~>|\[\]]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()[:1200]
    try:
        from google import genai

        client = genai.Client(api_key=GK, http_options={"api_version": "v1beta"})
        it = client.interactions.create(
            model=TTS,
            input=[{"type": "user_input", "content": [{"type": "text", "text": text}]}],
            response_format={"type": "audio"},
            generation_config={"speech_config": [{"voice": "Kore"}]},
        )
        data = base64.b64decode(it.output_audio.data)
        if len(data) > 4000:
            p = os.path.join(workdir, "g.wav")
            with open(p, "wb") as f:
                f.write(data)
            return p, "wav"
    except Exception as e:
        print("gemini tts failed", repr(e))
    p = os.path.join(workdir, "e.mp3")
    try:
        import asyncio, edge_tts

        voice = EVOICE if lang == "en" else VOICE

        async def go():
            await edge_tts.Communicate(text, voice, rate=RATE).save(p)

        _in_thread(lambda: asyncio.run(go()))
        if os.path.getsize(p) > 2000:
            return p, "mp3"
    except Exception as e:
        print("edge-tts failed", repr(e))
    from gtts import gTTS
    gTTS(text=text, lang=("en" if lang == "en" else "ml")).save(p)
    return p, "mp3"

def upload(chat, audio, method, field, fname, mime, reply=None):
    b = "----bot" + uuid.uuid4().hex
    body = bytearray()
    fields = {"chat_id": chat}
    if reply:
        fields["reply_to_message_id"] = reply
    for k, v in fields.items():
        body += ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (b, k, v)).encode()
    body += ('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\nContent-Type: %s\r\n\r\n' % (b, field, fname, mime)).encode()
    body += audio + ("\r\n--%s--\r\n" % b).encode()
    req = urllib.request.Request(API.format(TG, method), data=bytes(body),
                                 headers={"Content-Type": "multipart/form-data; boundary=" + b})
    with urllib.request.urlopen(req, timeout=120) as r:
        out = json.loads(r.read().decode())
    if not out.get("ok"):
        raise RuntimeError(out.get("description"))

def send_voice(chat, path, kind, reply=None):
    with open(path, "rb") as f:
        audio = f.read()
    if kind == "wav":
        try:
            upload(chat, audio, "sendVoice", "voice", "r.wav", "audio/wav", reply)
            return
        except Exception as e:
            print("sendVoice wav failed", repr(e))
        upload(chat, audio, "sendAudio", "audio", "r.wav", "audio/wav", reply)
        return
    upload(chat, audio, "sendVoice", "voice", "r.mp3", "audio/mpeg", reply)

def pick_photo(msg):
    photos = msg.get("photo") or []
    doc = msg.get("document") or {}
    if photos:
        return photos[-1].get("file_id")
    if (doc.get("mime_type") or "").startswith("image/"):
        return doc.get("file_id")
    return None

def handle(upd):
    msg = upd.get("message") or {}
    chat = (msg.get("chat") or {}).get("id")
    if not chat:
        return
    mid = msg.get("message_id")
    txt = (msg.get("text") or "").strip()
    if txt.startswith("/start"):
        return say(chat, HELLO)
    if not pick_photo(msg):
        return
    try:
        call("sendMessage", {
            "chat_id": chat,
            "text": ASK_LANG,
            "reply_to_message_id": mid,
            "reply_markup": json.dumps({"inline_keyboard": [[
                {"text": "English", "callback_data": "en"},
                {"text": "മലയാളം", "callback_data": "ml"},
            ]]})
        })
    except Exception as e:
        print("ask failed", repr(e))

def handle_callback(cq):
    data = cq.get("data") or ""
    lang = "ml" if data.startswith("ml") else "en"
    try:
        call("answerCallbackQuery", {"callback_query_id": cq.get("id")})
    except Exception as e:
        print("answer failed", repr(e))
    msg = cq.get("message") or {}
    chat = (msg.get("chat") or {}).get("id")
    orig = msg.get("reply_to_message") or {}
    fid = pick_photo(orig)
    if not chat or not fid:
        return
    mid = orig.get("message_id")
    typing(chat)
    try:
        raw, mime = get_file(fid)
        en, ml = describe(raw, mime)
    except Exception as e:
        print("describe failed", repr(e))
        return say(chat, SORRY, reply=mid)
    text = en if lang == "en" else ml
    say(chat, text, reply=mid)
    typing(chat)
    with tempfile.TemporaryDirectory() as d:
        try:
            path, kind = speak(text, d, lang)
            send_voice(chat, path, kind, reply=mid)
        except Exception as e:
            print("voice failed", repr(e))

app = Flask(__name__)

@app.get("/")
def home():
    if not TG or not GK:
        return "Keys missing.", 500
    return "Photo bot is running."

@app.post("/")
def hook():
    upd = request.get_json(force=True, silent=True) or {}
    try:
        if upd.get("callback_query"):
            handle_callback(upd["callback_query"])
        else:
            handle(upd)
    except Exception as e:
        print("crashed", repr(e))
    return "ok"
