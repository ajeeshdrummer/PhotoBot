"""
Photo -> Malayalam description + Malayalam voice note.

A small Telegram bot. Send it a photo; it answers with a short Malayalam
description written for someone who cannot see the photo, and then with a
Malayalam voice note that reads the same description aloud.

It runs in two ways:

  1. On Vercel (or any web host) as a webhook.
     Vercel starts this file and calls app() for every HTTPS request.
     Telegram sends each new message to the webhook URL.

  2. On a computer, with long polling.
         python app.py poll
     The program itself asks Telegram for new messages, so no URL is needed.

Other commands:
     python app.py check            show whether the two keys are set
     python app.py webhook URL      tell Telegram where to send messages
     python app.py deletewebhook    stop using a webhook

Settings come from environment variables (Vercel: Settings -> Environment
Variables) or from the two lines below.
"""

import base64
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from flask import Flask, request

# ---------------------------------------------------------------------------
# 1. YOUR TWO KEYS
#    On Vercel, leave these empty and set them as Environment Variables.
#    On a computer, you may paste them here instead.
# ---------------------------------------------------------------------------

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

# Optional: only answer this one Telegram account. Get your number from
# @userinfobot in Telegram. Empty means anyone who finds the bot can use it.
ALLOWED_USER_ID = os.environ.get("ALLOWED_USER_ID", "").strip()

# ---------------------------------------------------------------------------
# 2. SETTINGS you can change safely
# ---------------------------------------------------------------------------

# Vision model. Current free-tier Gemini model as of December 2026.
VISION_MODEL = os.environ.get("VISION_MODEL", "gemini-4-hydrogen")

# Malayalam voices: "ml-IN-MidhunNeural" (male), "ml-IN-SobhanaNeural" (female).
VOICE = os.environ.get("VOICE", "ml-IN-MidhunNeural")

# Speaking speed. "-10%" is slower and easier to follow than the default.
SPEECH_RATE = os.environ.get("SPEECH_RATE", "-8%")

MAX_SPEECH_CHARS = 1200

# ---------------------------------------------------------------------------
# 3. The description prompt: written for a person who cannot see the photo
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """You describe photographs for a blind person who speaks Malayalam and lives in Kerala, India.

Reply only in Malayalam, in Malayalam script. Never reply in English.

How to describe:
- Open with the one most important thing in the photo, in one short sentence.
- Then say what else is there, and where each thing is: left, right, top, bottom, middle, near, far, in front, behind, next to.
- Give colours, and how many of the important things there are.
- Read out every piece of text you can see: signboards, shop names, labels, price tags, bus numbers, dates, names, amounts. Put the text in quotes exactly as it appears.
- If there are people, say how many and what they seem to be doing. Never guess names, ages or relationships.
- If something is unclear, blurry, dark, cut off or too small to read, say that plainly in the same Malayalam sentence. Never fill a gap with a guess.
- Use short sentences and everyday words. Four to eight sentences in total.
- Write plain spoken Malayalam, the way you would say it aloud, because this text is also read out by a voice.
- No lists, no headings, no markdown, no emoji, no English words where a Malayalam word exists."""

USER_PROMPT = "ഈ ഫോട്ടോയിൽ എന്താണുള്ളത്? മുകളിലെ നിർദ്ദേശങ്ങൾ അനുസരിച്ച് വിവരിക്കുക."

WELCOME_TEXT = (
    "നമസ്കാരം. ഞാൻ ഒരു ഫോട്ടോ വായിക്കുന്ന ബോട്ട് ആണ്.\n\n"
    "ഒരു ഫോട്ടോ അയക്കൂ. ഞാൻ രണ്ട് മറുപടി തരും:\n"
    "1. ഫോട്ടോയിൽ എന്തുണ്ടെന്ന് എഴുത്തിൽ\n"
    "2. അതേ കാര്യം മലയാളം ശബ്ദസന്ദേശമായി\n\n"
    "ഫോട്ടോ അയക്കാൻ: ചാറ്റിന്റെ താഴെയുള്ള 📎 അടയാളം അമർത്തി Camera അല്ലെങ്കിൽ Gallery തിരഞ്ഞെടുക്കുക."
)

NO_PHOTO_TEXT = (
    "ഇത് ഒരു ഫോട്ടോ അല്ല. ദയവായി ഒരു ഫോട്ടോ അയക്കൂ.\n"
    "ചാറ്റിന്റെ താഴെയുള്ള 📎 അടയാളം അമർത്തി Camera അല്ലെങ്കിൽ Gallery തിരഞ്ഞെടുക്കുക."
)

PRIVATE_BOT_TEXT = "ഈ ബോട്ട് സ്വകാര്യമാണ്. നിങ്ങൾക്ക് ഇത് ഉപയോഗിക്കാൻ അനുവാദമില്ല."

# ---------------------------------------------------------------------------
# 4. Telegram helpers (plain HTTPS, nothing extra to install)
# ---------------------------------------------------------------------------

TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"


class TelegramError(RuntimeError):
    pass


def tg_call(method, params=None, timeout=60):
    """Call one Telegram Bot API method with a form body and return its JSON."""
    if not TELEGRAM_BOT_TOKEN:
        raise TelegramError("TELEGRAM_BOT_TOKEN is not set")
    url = TELEGRAM_API.format(token=TELEGRAM_BOT_TOKEN, method=method)
    data = urllib.parse.urlencode(params or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if not payload.get("ok"):
        raise TelegramError("Telegram %s failed: %s" % (method, payload.get("description")))
    return payload


def tg_upload(method, fields, file_field, filename, file_bytes, mime, timeout=120):
    """Call a Telegram method that uploads one file (multipart/form-data)."""
    if not TELEGRAM_BOT_TOKEN:
        raise TelegramError("TELEGRAM_BOT_TOKEN is not set")
    boundary = "----photoBot" + uuid.uuid4().hex
    body = bytearray()
    for name, value in fields.items():
        body += (
            "--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
            % (boundary, name, value)
        ).encode("utf-8")
    body += (
        "--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
        "Content-Type: %s\r\n\r\n" % (boundary, file_field, filename, mime)
    ).encode("utf-8")
    body += file_bytes
    body += ("\r\n--%s--\r\n" % boundary).encode("utf-8")

    url = TELEGRAM_API.format(token=TELEGRAM_BOT_TOKEN, method=method)
    req = urllib.request.Request(
        url,
        data=bytes(body),
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if not payload.get("ok"):
        raise TelegramError("Telegram %s failed: %s" % (method, payload.get("description")))
    return payload


def send_message(chat_id, text, reply_to=None):
    params = {"chat_id": chat_id, "text": text}
    if reply_to:
        params["reply_to_message_id"] = reply_to
    return tg_call("sendMessage", params)


def send_typing(chat_id, action="typing"):
    try:
        tg_call("sendChatAction", {"chat_id": chat_id, "action": action}, timeout=20)
    except Exception as exc:  # a failed "typing" hint must never stop the reply
        print("sendChatAction failed:", exc)


def send_voice_note(chat_id, mp3_path, reply_to=None):
    with open(mp3_path, "rb") as handle:
        audio = handle.read()
    fields = {"chat_id": chat_id}
    if reply_to:
        fields["reply_to_message_id"] = reply_to
    return tg_upload("sendVoice", fields, "voice", "reply.mp3", audio, "audio/mpeg")


def download_telegram_file(file_id):
    """Download a photo Telegram is holding, and return (bytes, mime type)."""
    info = tg_call("getFile", {"file_id": file_id})
    file_path = info["result"]["file_path"]
    url = "https://api.telegram.org/file/bot%s/%s" % (TELEGRAM_BOT_TOKEN, file_path)
    with urllib.request.urlopen(url, timeout=120) as resp:
        data = resp.read()
    lowered = file_path.lower()
    if lowered.endswith(".png"):
        mime = "image/png"
    elif lowered.endswith(".webp"):
        mime = "image/webp"
    elif lowered.endswith(".gif"):
        mime = "image/gif"
    else:
        mime = "image/jpeg"
    return data, mime


# ---------------------------------------------------------------------------
# 5. The photo description (Gemini)
# ---------------------------------------------------------------------------


def describe_photo(image_bytes, mime_type):
    """Ask the vision model for a Malayalam description of one photo."""
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not set")

    from google import genai

    client = genai.Client(api_key=GEMINI_API_KEY)
    interaction = client.interactions.create(
        model=VISION_MODEL,
        system_instruction=SYSTEM_PROMPT,
        input=[
            {"type": "text", "text": USER_PROMPT},
            {
                "type": "image",
                "data": base64.b64encode(image_bytes).decode("ascii"),
                "mime_type": mime_type,
            },
        ],
        store=False,
    )
    text = (interaction.output_text or "").strip()
    if not text:
        raise RuntimeError("the model returned no text")
    return text


# ---------------------------------------------------------------------------
# 6. The Malayalam voice note
# ---------------------------------------------------------------------------


def clean_for_speech(text):
    """Make the description safe and pleasant to read aloud."""
    text = re.sub(r"[*_#`~>|\[\]]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > MAX_SPEECH_CHARS:
        text = text[:MAX_SPEECH_CHARS].rsplit(" ", 1)[0] + "."
    return text


def make_voice_note(text, out_path):
    """Write an MP3 of the text spoken in Malayalam. Returns which engine worked."""
    spoken = clean_for_speech(text)

    # First choice: Microsoft Edge's Malayalam neural voice. Free, no key,
    # natural sounding. It needs a websocket, so it can be blocked on some
    # networks.
    try:
        import asyncio

        import edge_tts

        async def _speak():
            await edge_tts.Communicate(spoken, VOICE, rate=SPEECH_RATE).save(out_path)

        asyncio.run(_speak())
        if os.path.getsize(out_path) > 2000:
            return "edge-tts"
    except Exception as exc:
        print("edge-tts failed, falling back to gTTS:", repr(exc))

    # Fallback: Google Translate's Malayalam voice. Plainer, but a simple
    # HTTPS request that works almost everywhere.
    from gtts import gTTS

    gTTS(text=spoken, lang="ml").save(out_path)
    if os.path.getsize(out_path) < 2000:
        raise RuntimeError("the voice file came out empty")
    return "gTTS"


# ---------------------------------------------------------------------------
# 7. One incoming message
# ---------------------------------------------------------------------------


def pick_photo(message):
    """Return (file_id, mime type) for the photo in a message, or (None, None)."""
    photos = message.get("photo") or []
    if photos:
        largest = photos[-1]  # Telegram lists sizes from smallest to largest
        return largest.get("file_id"), "image/jpeg"
    document = message.get("document") or {}
    mime = (document.get("mime_type") or "").lower()
    if mime.startswith("image/"):
        return document.get("file_id"), mime
    return None, None


def short_error(exc):
    """A short technical line, for the person who will search for the message."""
    text = str(exc).replace("\n", " ").strip()
    return text[:200]


def handle_update(update):
    """Do the whole job for one update from Telegram."""
    message = update.get("message") or update.get("edited_message") or {}
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if not chat_id:
        return

    sender = str((message.get("from") or {}).get("id") or "")
    if ALLOWED_USER_ID and sender != ALLOWED_USER_ID:
        send_message(chat_id, PRIVATE_BOT_TEXT)
        return

    text = (message.get("text") or "").strip()
    if text.startswith("/start") or text.startswith("/help"):
        send_message(chat_id, WELCOME_TEXT)
        return

    file_id, mime = pick_photo(message)
    if not file_id:
        send_message(chat_id, NO_PHOTO_TEXT, reply_to=message.get("message_id"))
        return

    send_typing(chat_id, "typing")

    try:
        image_bytes, mime = download_telegram_file(file_id)
    except Exception as exc:
        print("download failed:", repr(exc))
        send_message(
            chat_id,
            "ഫോട്ടോ ഡൗൺലോഡ് ചെയ്യാൻ കഴിഞ്ഞില്ല. വീണ്ടും അയക്കൂ.\n\n(%s)" % short_error(exc),
        )
        return

    send_typing(chat_id, "typing")

    try:
        description = describe_photo(image_bytes, mime)
    except Exception as exc:
        print("describe failed:", repr(exc))
        send_message(
            chat_id,
            "ക്ഷമിക്കണം, ഈ ഫോട്ടോ വായിക്കാൻ കഴിഞ്ഞില്ല. "
            "അൽപ്പസമയം കഴിഞ്ഞ് വീണ്ടും അയക്കൂ.\n\n(%s)" % short_error(exc),
        )
        return

    send_message(chat_id, description, reply_to=message.get("message_id"))
    send_typing(chat_id, "record_voice")

    with tempfile.TemporaryDirectory() as workdir:
        mp3_path = os.path.join(workdir, "reply.mp3")
        try:
            engine = make_voice_note(description, mp3_path)
            print("voice made with", engine)
        except Exception as exc:
            print("voice failed:", repr(exc))
            send_message(
                chat_id,
                "ശബ്ദസന്ദേശം ഉണ്ടാക്കാൻ കഴിഞ്ഞില്ല. മുകളിലെ എഴുത്ത് വായിക്കൂ.\n\n(%s)"
                % short_error(exc),
            )
            return

        try:
            send_voice_note(chat_id, mp3_path, reply_to=message.get("message_id"))
        except Exception as exc:
            print("sendVoice failed:", repr(exc))
            send_message(
                chat_id,
                "ശബ്ദസന്ദേശം അയക്കാൻ കഴിഞ്ഞില്ല. മുകളിലെ എഴുത്ത് വായിക്കൂ.\n\n(%s)"
                % short_error(exc),
            )


# ---------------------------------------------------------------------------
# 8. Webhook mode: this is what Vercel runs
# ---------------------------------------------------------------------------

app = Flask(__name__)


@app.get("/")
def home():
    if not TELEGRAM_BOT_TOKEN or not GEMINI_API_KEY:
        return "Keys missing. Set TELEGRAM_BOT_TOKEN and GEMINI_API_KEY.", 500
    return "Photo bot is running."


@app.post("/")
def telegram_webhook():
    update = request.get_json(force=True, silent=True) or {}
    try:
        handle_update(update)
    except Exception as exc:  # never answer Telegram with an error
        print("handler crashed:", repr(exc))
    return "ok"


# ---------------------------------------------------------------------------
# 9. Long polling mode: for running it on a computer
# ---------------------------------------------------------------------------


def run_polling():
    print("Checking keys...")
    if not TELEGRAM_BOT_TOKEN:
        print("  TELEGRAM_BOT_TOKEN is empty. Set it in the file or the environment.")
    if not GEMINI_API_KEY:
        print("  GEMINI_API_KEY is empty. Set it in the file or the environment.")
    if not TELEGRAM_BOT_TOKEN or not GEMINI_API_KEY:
        sys.exit(1)

    tg_call("deleteWebhook", {"drop_pending_updates": False})
    me = tg_call("getMe")["result"]
    print("Bot is running as @%s" % me.get("username"))
    print("Open Telegram, find @%s, send a photo. Press Ctrl+C here to stop." % me.get("username"))

    offset = None
    while True:
        params = {"timeout": 50, "allowed_updates": json.dumps(["message"])}
        if offset is not None:
            params["offset"] = offset
        try:
            payload = tg_call("getUpdates", params, timeout=70)
        except Exception as exc:
            print("getUpdates failed:", repr(exc))
            time.sleep(5)
            continue
        for update in payload.get("result", []):
            offset = update.get("update_id", 0) + 1
            try:
                handle_update(update)
            except Exception as exc:
                print("handler crashed:", repr(exc))


# ---------------------------------------------------------------------------
# 10. Small command line helpers
# ---------------------------------------------------------------------------


def check_config():
    print("TELEGRAM_BOT_TOKEN:", "set" if TELEGRAM_BOT_TOKEN else "MISSING")
    print("GEMINI_API_KEY:    ", "set" if GEMINI_API_KEY else "MISSING")
    print("VISION_MODEL:      ", VISION_MODEL)
    print("VOICE:             ", VOICE)
    print("ALLOWED_USER_ID:   ", ALLOWED_USER_ID or "(anyone can use the bot)")
    if TELEGRAM_BOT_TOKEN:
        try:
            me = tg_call("getMe")["result"]
            print("Telegram says this token belongs to @%s" % me.get("username"))
        except Exception as exc:
            print("Telegram rejected the token:", short_error(exc))


def set_webhook(url):
    if not url.startswith("https://"):
        print("The webhook URL must start with https://")
        sys.exit(1)
    result = tg_call("setWebhook", {"url": url, "allowed_updates": json.dumps(["message"])})
    print("Telegram accepted the webhook:", result.get("description"))
    print("Now open the bot in Telegram and send a photo.")


def delete_webhook():
    print(tg_call("deleteWebhook", {"drop_pending_updates": False}).get("description"))


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "poll":
        run_polling()
    elif command == "webhook" and len(sys.argv) > 2:
        set_webhook(sys.argv[2])
    elif command == "deletewebhook":
        delete_webhook()
    elif command == "check":
        check_config()
    else:
        print(__doc__)
        print("Commands: poll | webhook <https url> | deletewebhook | check")


if __name__ == "__main__":
    main()
