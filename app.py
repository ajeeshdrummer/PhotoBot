import base64, json, os, re, tempfile, threading, time, urllib.parse, urllib.request, uuid
from flask import Flask, request

TG = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
GK = os.environ.get("GEMINI_API_KEY", "").strip()
MODEL = os.environ.get("VISION_MODEL", "gemini-3.5-flash-lite")
VOICE = os.environ.get("VOICE", "ml-IN-MidhunNeural")
TTS = os.environ.get("TTS_MODEL", "gemini-3.8-flash-lite-tts")
EVOICE = os.environ.get("EVOICE", "en-IN-NeerjaNeural")
TVOICE = os.environ.get("TVOICE", "ta-IN-PallaviNeural")
RATE = os.environ.get("SPEECH_RATE", "-8%")
API = "https://api.telegram.org/bot{}/{}"

LIMIT = int(os.environ.get("DAILY_PHOTO_LIMIT", "30"))
CONTACT = "https://wa.me/919633997151"
LANGS = {"en": "English", "ml": "Malayalam", "ta": "Tamil"}

PROMPT = (
    "You describe photographs for a blind person in Kerala, India. Be short and useful.\n"
    "Reply in exactly this shape and nothing else:\n"
    "DESCRIPTION:\n<three or four short sentences>\n"
    "TEXT:\n<the text in the photo that matters, word for word, or NONE>\n"
    "The description:\n"
    "- Start with what the thing is and the one detail that matters most.\n"
    "- Then only what helps the person act or understand: the state or condition, the key features, and any text that matters (prices, dates, names, amounts, addresses, warnings).\n"
    "- Leave out background clutter, the colours of things that do not matter, and long lists of small objects.\n"
    "- If people are there, say how many and what they seem to be doing. Never guess names, ages or relationships.\n"
    "- Say plainly if it is blurry, dark, cut off or too small. Never guess.\n"
    "The text block:\n"
    "- Give only the words that matter, exactly as they appear: prices, dates, expiry, names, numbers, addresses, warnings, headings.\n"
    "- Skip labels, fine print and repeated scraps that do not matter. If no text matters, write NONE.\n"
    "Write the description in {lang}. Plain spoken sentences, because it is read aloud. No lists, headings, markdown or emoji."
)
QPROMPT = (
    "You answer one question about a photograph for a blind person in Kerala, India.\n"
    "Reply with the answer only, in {lang}: one or two short spoken sentences.\n"
    "Use only what you can see in the photo. If the photo does not show it, say so plainly in one sentence.\n"
    "No lists, headings, markdown or emoji."
)
TEXTPROMPT = (
    "Read out the text in this photograph for a blind person. Reply with the text only, no commentary.\n"
    "Give only the words that matter: prices, dates, expiry, names, numbers, addresses, warnings, headings, the main body of a letter or notice.\n"
    "Skip labels, logos, fine print and repeated scraps. Keep the order it appears in. No markdown."
)
HELLO = (
    "Welcome. I describe photos in words and in a voice message.\n\n"
    "Send me a photo. I will reply with a short description, and read out any text that matters in it.\n\n"
    "Commands:\n"
    "/language - choose English, Malayalam or Tamil\n"
    "/help - how to use me\n\n"
    "After a photo you can ask me a question about it, like \"what is the price\" or \"what is the expiry date\"."
)
HELP = (
    "Send me a photo. I reply with a short description in the language you chose, and a voice message.\n\n"
    "If the photo has text that matters (a bill, a letter, a medicine strip, a screen), I read it out too.\n\n"
    "Tap \"Read text\" under a photo to hear the text again.\n\n"
    "After a photo you can send a question about it, by text or by voice.\n\n"
    "/language - English, Malayalam or Tamil. I remember your choice.\n\n"
    "You can send up to %d photos a day." % LIMIT
)
SORRY = "Sorry, I could not read this photo. Please send it again."
SORRY_Q = "Sorry, I could not answer that. Please send the photo again, then ask."
SORRY_V = "Sorry, I could not hear that. Please type your question as text."
NO_PHOTO = "Send me a photo first, then ask your question about it."
ASK_LANG = "Which language do you want? I will remember it."
LIMIT_MSG = (
    "You have used all %d photos for today. The limit keeps the bot free for everyone.\n\n"
    "Please come back tomorrow. /language and /help still work." % LIMIT
)
TEXT_HEAD = "Text in the photo:"

LOCK = threading.Lock()
USERS = {}

def state(chat):
    with LOCK:
        s = USERS.get(chat)
        if s is None:
            s = {"lang": "", "day": "", "count": 0, "photo": None}
            USERS[chat] = s
        return s

def get_lang(chat):
    return state(chat).get("lang") or ""

def set_lang(chat, lang):
    state(chat)["lang"] = lang if lang in LANGS else "en"

def under_limit(chat):
    s = state(chat)
    d = time.strftime("%Y-%m-%d")
    if s.get("day") != d:
        s["day"] = d
        s["count"] = 0
    return s["count"] < LIMIT

def count_photo(chat):
    s = state(chat)
    d = time.strftime("%Y-%m-%d")
    if s.get("day") != d:
        s["day"] = d
        s["count"] = 0
    s["count"] += 1

def remember(chat, data, mime):
    s = state(chat)
    s["photo"] = {"data": data, "mime": mime, "at": time.time()}

def last_photo(chat):
    s = state(chat)
    p = s.get("photo")
    if not p:
        return None
    if time.time() - p.get("at", 0) > 6 * 3600:
        s["photo"] = None
        return None
    return p

def wb_row():
    return [{"text": "Chat on WhatsApp", "url": CONTACT}]

def markup(rows):
    return json.dumps({"inline_keyboard": rows})

def call(method, params=None, timeout=60):
    data = urllib.parse.urlencode(params or {}).encode()
    req = urllib.request.Request(API.format(TG, method), data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = json.loads(r.read().decode())
    if not out.get("ok"):
        raise RuntimeError(out.get("description"))
    return out

def say(chat, text, reply=None, markup=None):
    p = {"chat_id": chat, "text": text}
    if reply:
        p["reply_to_message_id"] = reply
    if markup:
        p["reply_markup"] = markup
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
    if low.endswith((".oga", ".ogg", ".opus")):
        mime = "audio/ogg"
    elif low.endswith(".mp3"):
        mime = "audio/mpeg"
    elif low.endswith(".m4a"):
        mime = "audio/mp4"
    elif low.endswith(".wav"):
        mime = "audio/wav"
    elif low.endswith(".png"):
        mime = "image/png"
    elif low.endswith(".webp"):
        mime = "image/webp"
    else:
        mime = "image/jpeg"
    return data, mime

def vision(data, mime, system, ask):
    from google import genai
    client = genai.Client(api_key=GK)
    it = client.interactions.create(
        model=MODEL,
        system_instruction=system,
        input=[
            {"type": "text", "text": ask},
            {"type": "image", "data": base64.b64encode(data).decode(), "mime_type": mime},
        ],
        store=False,
    )
    text = (it.output_text or "").strip()
    if not text:
        raise RuntimeError("empty")
    return text

def describe(data, mime, lang):
    text = vision(data, mime, PROMPT.replace("{lang}", LANGS.get(lang, "English")), "Describe this photo.")
    m = re.search(r"DESCRIPTION:\s*(.*?)\s*TEXT:\s*(.*)", text, re.S | re.I)
    if m:
        desc, more = m.group(1).strip(), m.group(2).strip()
    else:
        desc, more = text, ""
    if more.strip().upper().startswith("NONE"):
        more = ""
    if not desc:
        raise RuntimeError("empty")
    return desc, more

def answer(data, mime, question, lang):
    return vision(data, mime, QPROMPT.replace("{lang}", LANGS.get(lang, "English")), question)

def read_text(data, mime):
    return vision(data, mime, TEXTPROMPT, "Read out the text that matters.")

def answer_audio(data, mime, audio, amime, lang):
    from google import genai
    client = genai.Client(api_key=GK)
    it = client.interactions.create(
        model=MODEL,
        system_instruction=QPROMPT.replace("{lang}", LANGS.get(lang, "English"))
        + "\nThe question arrives as a voice recording. Answer it in writing.",
        input=[
            {"type": "text", "text": "Answer the question in this recording about the photo."},
            {"type": "image", "data": base64.b64encode(data).decode(), "mime_type": mime},
            {"type": "audio", "data": base64.b64encode(audio).decode(), "mime_type": amime},
        ],
        store=False,
    )
    text = (it.output_text or "").strip()
    if not text:
        raise RuntimeError("empty")
    return text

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

        voice = {"en": EVOICE, "ta": TVOICE}.get(lang, VOICE)

        async def go():
            await edge_tts.Communicate(text, voice, rate=RATE).save(p)

        _in_thread(lambda: asyncio.run(go()))
        if os.path.getsize(p) > 2000:
            return p, "mp3"
    except Exception as e:
        print("edge-tts failed", repr(e))
    from gtts import gTTS
    gTTS(text=text, lang=(lang if lang in ("en", "ta") else "ml")).save(p)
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

def lang_rows():
    return [[
        {"text": "English", "callback_data": "lang:en"},
        {"text": "മലയാളം", "callback_data": "lang:ml"},
        {"text": "தமிழ்", "callback_data": "lang:ta"},
    ], wb_row()]

def ask_lang(chat, reply=None):
    say(chat, ASK_LANG, reply=reply, markup=markup(lang_rows()))

def speak_and_send(chat, text, lang, reply=None):
    typing(chat)
    with tempfile.TemporaryDirectory() as d:
        try:
            path, kind = speak(text, d, lang)
            send_voice(chat, path, kind, reply=reply)
        except Exception as e:
            print("voice failed", repr(e))

def read_out(chat, text, lang):
    say(chat, TEXT_HEAD + "\n" + text, markup=markup([wb_row()]))
    speak_and_send(chat, text, lang)

def do_photo(chat, msg):
    mid = msg.get("message_id")
    lang = get_lang(chat)
    if not lang:
        return ask_lang(chat, mid)
    if not under_limit(chat):
        return say(chat, LIMIT_MSG, reply=mid, markup=markup([wb_row()]))
    typing(chat)
    try:
        raw, mime = get_file(pick_photo(msg))
    except Exception as e:
        print("download failed", repr(e))
        return say(chat, SORRY, reply=mid, markup=markup([wb_row()]))
    remember(chat, raw, mime)
    count_photo(chat)
    try:
        desc, more = describe(raw, mime, lang)
    except Exception as e:
        print("describe failed", repr(e))
        return say(chat, SORRY, reply=mid, markup=markup([wb_row()]))
    rows = [[{"text": "Read text", "callback_data": "txt"}], wb_row()]
    say(chat, desc, reply=mid, markup=markup(rows))
    speak_and_send(chat, desc, lang, reply=mid)
    if len(more) >= 40:
        read_out(chat, more, lang)

def ask_about_photo(chat, msg, txt):
    mid = msg.get("message_id")
    p = last_photo(chat)
    if not p:
        return say(chat, NO_PHOTO, reply=mid, markup=markup([wb_row()]))
    lang = get_lang(chat) or "en"
    typing(chat)
    try:
        if txt:
            a = answer(p["data"], p["mime"], txt, lang)
        else:
            v = msg.get("voice") or msg.get("audio") or {}
            raw, amime = get_file(v.get("file_id"))
            a = answer_audio(p["data"], p["mime"], raw, amime, lang)
    except Exception as e:
        print("answer failed", repr(e))
        return say(chat, SORRY_Q if txt else SORRY_V, reply=mid, markup=markup([wb_row()]))
    say(chat, a, reply=mid, markup=markup([wb_row()]))
    speak_and_send(chat, a, lang, reply=mid)

def handle(upd):
    msg = upd.get("message") or {}
    chat = (msg.get("chat") or {}).get("id")
    if not chat:
        return
    mid = msg.get("message_id")
    txt = (msg.get("text") or "").strip()
    low = txt.lower()
    if low.startswith("/start"):
        return say(chat, HELLO, markup=markup([wb_row()]))
    if low.startswith("/help"):
        return say(chat, HELP, markup=markup([wb_row()]))
    if low.startswith("/language") or low.startswith("/lang"):
        return ask_lang(chat, mid)
    if pick_photo(msg):
        return do_photo(chat, msg)
    if txt and not txt.startswith("/"):
        return ask_about_photo(chat, msg, txt)
    if msg.get("voice") or msg.get("audio"):
        return ask_about_photo(chat, msg, "")

def handle_callback(cq):
    data = cq.get("data") or ""
    try:
        call("answerCallbackQuery", {"callback_query_id": cq.get("id")})
    except Exception as e:
        print("answer failed", repr(e))
    msg = cq.get("message") or {}
    chat = (msg.get("chat") or {}).get("id")
    if not chat:
        return
    if data.startswith("lang:"):
        set_lang(chat, data.split(":", 1)[1])
        name = LANGS.get(get_lang(chat), "English")
        return say(chat, "Language set to %s. Send me a photo." % name, markup=markup([wb_row()]))
    if data == "lang":
        return ask_lang(chat)
    if data == "txt":
        p = last_photo(chat)
        if not p:
            return say(chat, "Please send the photo again, then tap Read text.", markup=markup([wb_row()]))
        typing(chat)
        try:
            t = read_text(p["data"], p["mime"])
        except Exception as e:
            print("read text failed", repr(e))
            return say(chat, SORRY, markup=markup([wb_row()]))
        read_out(chat, t, get_lang(chat) or "en")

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
