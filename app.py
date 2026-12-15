import base64, json, os, re, tempfile, threading, time, urllib.parse, urllib.request, uuid
from flask import Flask, request

TG = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
GK = os.environ.get("GEMINI_API_KEY", "").strip()
MODEL = os.environ.get("VISION_MODEL", "gemini-3.5-flash-lite")
VOICE = os.environ.get("VOICE", "ml-IN-MidhunNeural")
TTS = os.environ.get("TTS_MODEL", "gemini-3.8-flash-lite-tts")
EVOICE = os.environ.get("EVOICE", "en-IN-NeerjaNeural")
TVOICE = os.environ.get("TVOICE", "ta-IN-PallaviNeural")
HVOICE = os.environ.get("HVOICE", "hi-IN-MadhurNeural")
KVOICE = os.environ.get("KVOICE", "kn-IN-GaganNeural")
TEVOICE = os.environ.get("TEVOICE", "te-IN-MohanNeural")
RATE = os.environ.get("SPEECH_RATE", "-8%")
API = "https://api.telegram.org/bot{}/{}"
VERSION = "v2.1 lang-detect"

LIMIT = int(os.environ.get("DAILY_PHOTO_LIMIT", "30"))
CONTACT = "https://wa.me/919633997151"

LANGS = {
    "en": "English",
    "ml": "Malayalam",
    "ta": "Tamil",
    "hi": "Hindi",
    "kn": "Kannada",
    "te": "Telugu",
}
NATIVE = {
    "en": "English",
    "ml": "മലയാളം",
    "ta": "தமிழ்",
    "hi": "हिन्दी",
    "kn": "ಕನ್ನಡ",
    "te": "తెలుగు",
}
VOICES = {
    "en": EVOICE,
    "ml": VOICE,
    "ta": TVOICE,
    "hi": HVOICE,
    "kn": KVOICE,
    "te": TEVOICE,
}
DEFAULT_LANG = os.environ.get("DEFAULT_LANG", "ml")
ALIASES = {
    "malayalam": "ml", "malayali": "ml", "malaylam": "ml", "manglish": "ml", "kerala": "ml",
    "english": "en", "tamil": "ta", "hindi": "hi", "kannada": "kn", "telugu": "te",
    "മലയാളം": "ml", "தமிழ்": "ta", "हिन्दी": "hi", "ಕನ್ನಡ": "kn", "తెలుగు": "te", "english / latin": "en",
}

PROMPT = (
    "You read photographs for a blind person in Kerala, India. Be short and useful.\n"
    "Reply in exactly this shape and nothing else:\n"
    "LANGUAGE:\n<the main language of the readable text in the photo, as a plain English name. Write NONE if the photo has no readable text>\n"
    "DESCRIPTION:\n<two or three short sentences>\n"
    "TEXT:\n<the text in the photo that matters, word for word, or NONE>\n"
    "The description:\n"
    "- Start with what the thing is and the one detail that matters most.\n"
    "- Then only what helps the person act or understand: the state or condition, the key features, and any text that matters (prices, dates, names, amounts, addresses, warnings).\n"
    "- Leave out background clutter, the colours of things that do not matter, and long lists of small objects.\n"
    "- If people are there, say how many and what they seem to be doing. Never guess names, ages or relationships.\n"
    "- Say plainly if it is blurry, dark, cut off or too small. Never guess.\n"
    "- Write it in the same language as the text you found in the photo. If the photo has no readable text, write it in {lang}.\n"
    "The text block:\n"
    "- Give only the words that matter, exactly as they appear: prices, dates, expiry, names, numbers, addresses, warnings, headings.\n"
    "- Skip labels, fine print and repeated scraps that do not matter. If no text matters, write NONE.\n"
    "- Keep the words in their own script, exactly as printed. Never translate them.\n"
    "Plain spoken sentences, because it is read aloud. No lists, headings, markdown or emoji."
)
QPROMPT = (
    "You answer one question about a photograph for a blind person in Kerala, India.\n"
    "Reply with the answer only, in {lang}: one or two short spoken sentences.\n"
    "Use only what you can see in the photo. If the photo does not show it, say so plainly in one sentence.\n"
    "No lists, headings, markdown or emoji."
)
TPROMPT = (
    "Translate the text below into {lang}.\n"
    "Reply with the translation only: no notes, no explanation, no markdown, no quotation marks around the whole answer.\n"
    "Keep names, numbers, prices, dates and addresses exactly as they are.\n"
    "Write it as plain sentences that can be read aloud."
)
HELLO = (
    "Welcome. I describe photos in words and in a voice message.\n\n"
    "Send me a photo. I will read the language in it by myself, reply with a short description, "
    "tell you which language I found, and read out any text that matters.\n\n"
    "Under every reply there are language buttons. Tap one to get that text translated, in writing and in a voice message.\n\n"
    "Commands:\n"
    "/language - the language I use for a photo that has no text\n"
    "/help - how to use me\n\n"
    "After a photo you can ask me a question about it, like \"what is the price\" or \"what is the expiry date\"."
)
HELP = (
    "Send me a photo. I reply with a short description, the language I found in the photo, and any text that matters in it.\n\n"
    "Then tap English, Malayalam, Tamil, Hindi, Kannada or Telugu under the reply. "
    "I translate that text into the language you tapped and send it back, in writing and as a voice message. "
    "You never have to send the photo again.\n\n"
    "After a photo you can send a question about it, by text or by voice.\n\n"
    "/language - the language I use when a photo has no text. I remember your choice.\n\n"
    "You can send up to %d photos a day." % LIMIT
)
SORRY = "Sorry, I could not read this photo. Please send it again."
SORRY_Q = "Sorry, I could not answer that. Please send the photo again, then ask."
SORRY_V = "Sorry, I could not hear that. Please type your question as text."
SORRY_T = "Sorry, I could not translate that. Please tap the language again."
EXPIRED = "That photo is too old for me to translate. Please send it again."
NO_PHOTO = "Send me a photo first, then ask your question about it."
ASK_LANG = "Which language should I use when a photo has no text? I will remember it."
LIMIT_MSG = (
    "You have used all %d photos for today. The limit keeps the bot free for everyone.\n\n"
    "Please come back tomorrow. /language and /help still work." % LIMIT
)

LOCK = threading.Lock()
USERS = {}
TOKENS = {}
CACHE_FILE = os.environ.get("CACHE_FILE", "/tmp/photobot_cache.json")
TTL = 12 * 3600
MAXTOK = 300


def state(chat):
    with LOCK:
        s = USERS.get(chat)
        if s is None:
            s = {"lang": "", "day": "", "count": 0, "photo": None, "last": ""}
            USERS[chat] = s
        return s


def get_lang(chat):
    return state(chat).get("lang") or DEFAULT_LANG


def set_lang(chat, lang):
    state(chat)["lang"] = lang if lang in LANGS else DEFAULT_LANG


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


def load_cache():
    """Restore the translated-text store after a cold start on the same instance."""
    try:
        with open(CACHE_FILE) as f:
            data = json.load(f)
    except Exception:
        return
    now = time.time()
    with LOCK:
        for k, v in (data.get("tokens") or {}).items():
            if isinstance(v, dict) and now - v.get("at", 0) < TTL:
                TOKENS[k] = v
        for c, s in (data.get("users") or {}).items():
            try:
                USERS[int(c)] = {
                    "lang": s.get("lang", ""),
                    "day": s.get("day", ""),
                    "count": int(s.get("count", 0)),
                    "last": s.get("last", ""),
                    "photo": None,
                }
            except Exception:
                pass


def save_cache():
    now = time.time()
    with LOCK:
        live = [(k, v) for k, v in TOKENS.items() if now - v.get("at", 0) < TTL]
        live = live[-MAXTOK:]
        data = {
            "tokens": dict(live),
            "users": {
                str(c): {
                    "lang": s.get("lang", ""),
                    "day": s.get("day", ""),
                    "count": s.get("count", 0),
                    "last": s.get("last", ""),
                }
                for c, s in USERS.items()
            },
        }
    try:
        with open(CACHE_FILE, "w") as f:
            json.dump(data, f)
    except Exception as e:
        print("cache save failed", repr(e))


def new_token(chat, desc, text, code):
    tok = uuid.uuid4().hex[:10]
    now = time.time()
    with LOCK:
        TOKENS[tok] = {"desc": desc, "text": text, "lang": code, "at": now}
        if len(TOKENS) > MAXTOK:
            for k in sorted(TOKENS, key=lambda x: TOKENS[x].get("at", 0))[: len(TOKENS) - MAXTOK]:
                TOKENS.pop(k, None)
    state(chat)["last"] = tok
    save_cache()
    return tok


def get_token(tok):
    v = TOKENS.get(tok)
    if not v or time.time() - v.get("at", 0) > TTL:
        return None
    return v


def lang_code(name):
    n = (name or "").strip().strip(".").lower()
    if not n or n.startswith("none") or n in ("unknown", "n/a", "-"):
        return ""
    if n in ALIASES:
        return ALIASES[n]
    for code, nm in LANGS.items():
        if nm.lower() in n:
            return code
    for code, nm in NATIVE.items():
        if nm.lower() in n:
            return code
    return ""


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


def gen(system, ask):
    from google import genai
    client = genai.Client(api_key=GK)
    try:
        it = client.interactions.create(
            model=MODEL,
            system_instruction=system,
            input=[{"type": "text", "text": ask}],
            store=False,
        )
    except Exception as e:
        print("text call shape 1 failed, retrying", repr(e))
        it = client.interactions.create(
            model=MODEL,
            system_instruction=system,
            input=[{"type": "user_input", "content": [{"type": "text", "text": ask}]}],
            store=False,
        )
    text = (it.output_text or "").strip()
    if not text:
        raise RuntimeError("empty")
    return text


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


def describe(data, mime, fallback):
    text = vision(
        data, mime, PROMPT.replace("{lang}", LANGS.get(fallback, LANGS[DEFAULT_LANG])), "Read this photo."
    )
    m = re.search(
        r"LANGUAGE:\s*(.*?)\s*DESCRIPTION:\s*(.*?)\s*TEXT:\s*(.*)", text, re.S | re.I
    )
    if m:
        said, desc, more = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
    else:
        said, desc, more = "", text, ""
    if more.strip().upper().startswith("NONE"):
        more = ""
    if not desc:
        raise RuntimeError("empty")
    code = lang_code(said) or fallback
    if not more:
        code = fallback
    return desc, more, code


def translate(body, code):
    return gen(TPROMPT.replace("{lang}", LANGS.get(code, "English")), body)


def answer(data, mime, question, lang):
    return vision(data, mime, QPROMPT.replace("{lang}", LANGS.get(lang, "English")), question)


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

        voice = VOICES.get(lang, VOICE)

        async def go():
            await edge_tts.Communicate(text, voice, rate=RATE).save(p)

        _in_thread(lambda: asyncio.run(go()))
        if os.path.getsize(p) > 2000:
            return p, "mp3"
    except Exception as e:
        print("edge-tts failed", repr(e))
    from gtts import gTTS
    gTTS(text=text, lang=(lang if lang in LANGS else DEFAULT_LANG)).save(p)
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


def lang_rows(token):
    rows = []
    codes = list(LANGS.keys())
    for i in range(0, len(codes), 2):
        rows.append([
            {"text": NATIVE[c], "callback_data": "t:%s:%s" % (c, token)}
            for c in codes[i:i + 2]
        ])
    rows.append(wb_row())
    return rows


def pick_rows():
    rows = []
    codes = list(LANGS.keys())
    for i in range(0, len(codes), 2):
        rows.append([
            {"text": NATIVE[c], "callback_data": "lang:%s" % c}
            for c in codes[i:i + 2]
        ])
    rows.append(wb_row())
    return rows


def ask_lang(chat, reply=None):
    say(chat, ASK_LANG, reply=reply, markup=markup(pick_rows()))


def speak_and_send(chat, text, lang, reply=None):
    typing(chat)
    with tempfile.TemporaryDirectory() as d:
        try:
            path, kind = speak(text, d, lang)
            send_voice(chat, path, kind, reply=reply)
        except Exception as e:
            print("voice failed", repr(e))


def reply_body(desc, text, code):
    if text:
        return "%s\n\nLanguage: %s / %s\n\nText in the photo:\n%s" % (
            desc, LANGS[code], NATIVE[code], text
        )
    return "%s\n\nNo text found. Tap a language to translate the description." % desc


def do_photo(chat, msg):
    mid = msg.get("message_id")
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
        desc, more, code = describe(raw, mime, get_lang(chat))
    except Exception as e:
        print("describe failed", repr(e))
        return say(chat, SORRY, reply=mid, markup=markup([wb_row()]))
    tok = new_token(chat, desc, more, code)
    say(chat, reply_body(desc, more, code), reply=mid, markup=markup(lang_rows(tok)))
    speak_and_send(chat, (desc + ". " + more) if more else desc, code, reply=mid)


def ask_about_photo(chat, msg, txt):
    mid = msg.get("message_id")
    p = last_photo(chat)
    if not p:
        return say(chat, NO_PHOTO, reply=mid, markup=markup([wb_row()]))
    lang = get_lang(chat)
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


def do_translate(chat, code, tok):
    entry = get_token(tok)
    if not entry:
        return say(chat, EXPIRED, markup=markup([wb_row()]))
    body = (entry.get("text") or entry.get("desc") or "").strip()
    if not body:
        return say(chat, EXPIRED, markup=markup([wb_row()]))
    if code == entry.get("lang"):
        out = body
    else:
        typing(chat)
        try:
            out = translate(body, code)
        except Exception as e:
            print("translate failed", repr(e))
            return say(chat, SORRY_T, markup=markup(lang_rows(tok)))
    say(chat, "%s:\n%s" % (NATIVE.get(code, LANGS[code]), out), markup=markup(lang_rows(tok)))
    speak_and_send(chat, out, code)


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
    if data.startswith("t:"):
        bits = data.split(":")
        if len(bits) != 3:
            return
        return do_translate(chat, bits[1], bits[2])
    if data.startswith("lang:"):
        set_lang(chat, data.split(":", 1)[1])
        save_cache()
        name = LANGS.get(state(chat).get("lang") or DEFAULT_LANG, "English")
        return say(chat, "Language set to %s. Send me a photo." % name, markup=markup([wb_row()]))
    if data == "lang":
        return ask_lang(chat)


load_cache()
app = Flask(__name__)


@app.get("/")
def home():
    if not TG or not GK:
        return "Keys missing.", 500
    return "Photo bot is running. " + VERSION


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
