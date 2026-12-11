import base64, json, os, re, tempfile, threading, time, urllib.parse, urllib.request, uuid
from flask import Flask, request

TG = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
GK = os.environ.get("GEMINI_API_KEY", "").strip()
MODEL = os.environ.get("VISION_MODEL", "gemini-3.5-flash-lite")
VOICE = os.environ.get("VOICE", "ml-IN-MidhunNeural")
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

def speak(text, out):
    text = re.sub(r"[*_#`~>|\[\]]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()[:1200]
    try:
        import asyncio, edge_tts

        async def go():
            await edge_tts.Communicate(text, VOICE, rate=RATE).save(out)

        _in_thread(lambda: asyncio.run(go()))
        if os.path.getsize(out) > 2000:
            return
    except Exception as e:
        print("edge-tts failed", repr(e))
    from gtts import gTTS
    gTTS(text=text, lang="ml").save(out)

def send_voice(chat, path, reply=None):
    with open(path, "rb") as f:
        audio = f.read()
    b = "----bot" + uuid.uuid4().hex
    body = bytearray()
    fields = {"chat_id": chat}
    if reply:
        fields["reply_to_message_id"] = reply
    for k, v in fields.items():
        body += ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (b, k, v)).encode()
    body += ('--%s\r\nContent-Disposition: form-data; name="voice"; filename="r.mp3"\r\nContent-Type: audio/mpeg\r\n\r\n' % b).encode()
    body += audio + ("\r\n--%s--\r\n" % b).encode()
    req = urllib.request.Request(API.format(TG, "sendVoice"), data=bytes(body),
                                 headers={"Content-Type": "multipart/form-data; boundary=" + b})
    with urllib.request.urlopen(req, timeout=120) as r:
        out = json.loads(r.read().decode())
    if not out.get("ok"):
        raise RuntimeError(out.get("description"))

def handle(upd):
    msg = upd.get("message") or {}
    chat = (msg.get("chat") or {}).get("id")
    if not chat:
        return
    mid = msg.get("message_id")
    txt = (msg.get("text") or "").strip()
    if txt.startswith("/start"):
        return say(chat, HELLO)
    photos = msg.get("photo") or []
    doc = msg.get("document") or {}
    if photos:
        fid = photos[-1].get("file_id")
    elif (doc.get("mime_type") or "").startswith("image/"):
        fid = doc.get("file_id")
    else:
        return
    typing(chat)
    try:
        data, mime = get_file(fid)
        en, ml = describe(data, mime)
    except Exception as e:
        print("describe failed", repr(e))
        return say(chat, SORRY, reply=mid)
    say(chat, en, reply=mid)
    typing(chat)
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "r.mp3")
        try:
            speak(ml, p)
            send_voice(chat, p, reply=mid)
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
    try:
        handle(request.get_json(force=True, silent=True) or {})
    except Exception as e:
        print("crashed", repr(e))
    return "ok"
