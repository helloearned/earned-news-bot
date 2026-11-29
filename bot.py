"""EarnEd News Bot – kopiuje nowe posty z Watcher.Guru, tłumaczy na polski
i publikuje na kanale @EarnEdNews. Uruchamiany co ~5 min przez GitHub Actions."""

import json
import os
import re
import sys
from pathlib import Path

import requests
from bs4 import BeautifulSoup

SOURCE_URL = "https://t.me/s/WatcherGuru"
CHANNEL = os.environ.get("TG_CHANNEL", "@EarnEdNews")
BOT_TOKEN = os.environ["TG_BOT_TOKEN"]
DEEPL_KEY = os.environ.get("DEEPL_API_KEY", "").strip()  # opcjonalny
STATE_FILE = Path(__file__).with_name("state.json")
MAX_POSTS_PER_RUN = 5

# Prefiksy Watcher.Guru -> polskie odpowiedniki
PREFIXES = {
    "JUST IN": "PILNE:",
    "BREAKING": "PIERWSZE WIADOMOŚCI:",
    "FUN FACT": "CIEKAWOSTKA:",
    "NEW": "ŚWIEŻA INFORMACJA:",
    "UPDATE": "AKTUALIZACJA:",
}
PREFIX_RE = re.compile(r"^\s*(" + "|".join(PREFIXES) + r")\s*:\s*", re.IGNORECASE)


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"last_id": None}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n")


def fetch_posts():
    html = requests.get(SOURCE_URL, timeout=30, headers={"User-Agent": "Mozilla/5.0"}).text
    soup = BeautifulSoup(html, "html.parser")
    posts = []
    for msg in soup.select(".tgme_widget_message[data-post]"):
        post_id = int(msg["data-post"].split("/")[-1])
        text_el = msg.select_one(".tgme_widget_message_text")
        if not text_el:
            continue  # samo zdjęcie/wideo bez tekstu
        for br in text_el.find_all("br"):
            br.replace_with("\n")
        posts.append((post_id, text_el.get_text()))
    return sorted(posts)


def clean(text):
    lines = []
    for line in text.splitlines():
        if "watcherguru.com" in line.lower() or line.strip() == "@WatcherGuru":
            continue
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


def _first_str(x):
    if isinstance(x, str):
        return x
    if isinstance(x, list):
        for y in x:
            r = _first_str(y)
            if r:
                return r
    return ""


UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}


def _g1(text):
    r = requests.get("https://translate.googleapis.com/translate_a/single",
                     params={"client": "gtx", "sl": "en", "tl": "pl", "dt": "t", "q": text}, headers=UA, timeout=30)
    r.raise_for_status()
    return "".join(part[0] for part in r.json()[0] if part[0])


def _g2(text):
    r = requests.get("https://clients5.google.com/translate_a/t",
                     params={"client": "dict-chrome-ex", "sl": "en", "tl": "pl", "q": text}, headers=UA, timeout=30)
    r.raise_for_status()
    return _first_str(r.json())


def _g3(text):
    r = requests.get("https://translate.google.com/translate_a/single",
                     params={"client": "gtx", "sl": "en", "tl": "pl", "dt": "t", "q": text}, headers=UA, timeout=30)
    r.raise_for_status()
    return "".join(part[0] for part in r.json()[0] if part[0])


def _mymemory(text):
    r = requests.get("https://api.mymemory.translated.net/get",
                     params={"langpair": "en|pl", "de": "hello.earned@gmail.com", "q": text}, timeout=30)
    r.raise_for_status()
    j = r.json()
    if j.get("responseStatus") != 200:
        raise RuntimeError("mymemory %s" % j.get("responseStatus"))
    return j["responseData"]["translatedText"]


def _deepl(text):
    r = requests.post(
        "https://api-free.deepl.com/v2/translate",
        headers={"Authorization": f"DeepL-Auth-Key {DEEPL_KEY}"},
        data={"text": text, "target_lang": "PL", "preserve_formatting": "1"},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["translations"][0]["text"]


def translate(text):
    tries = ([_deepl] if DEEPL_KEY else []) + [_g1, _g2, _g3, _mymemory]
    errors = []
    for f in tries:
        try:
            out = (f(text) or "").strip()
            if out:
                return out
        except Exception as e:  # spróbuj kolejnego tłumacza
            errors.append(f"{f.__name__}: {e}")
    raise RuntimeError("Tłumaczenie nie powiodło się: " + " | ".join(errors))


def build_post(raw):
    text = clean(raw)
    if not text:
        return None
    label = ""
    m = PREFIX_RE.match(text)
    if m:
        label = PREFIXES[m.group(1).upper()] + " "
        text = text[m.end():]
    body = translate(text)
    return f"{label}{body}\n\n@EarnEdNews"


def publish(text):
    r = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        data={"chat_id": CHANNEL, "text": text, "disable_web_page_preview": "true"},
        timeout=30,
    )
    if not r.ok:
        print("Telegram error:", r.status_code, r.text, file=sys.stderr)
    r.raise_for_status()


def main():
    state = load_state()
    posts = fetch_posts()
    if not posts:
        print("Brak postów (strona źródłowa nie odpowiedziała?)")
        return

    if state["last_id"] is None:
        # Pierwsze uruchomienie: nie wrzucamy zaległości, tylko zapamiętujemy punkt startu
        state["last_id"] = posts[-1][0]
        save_state(state)
        print("Start od posta", state["last_id"])
        return

    new = [p for p in posts if p[0] > state["last_id"]][-MAX_POSTS_PER_RUN:]
    for post_id, raw in new:
        post = build_post(raw)
        if post:
            publish(post)
            print("Opublikowano", post_id)
        state["last_id"] = post_id
        save_state(state)
    if not new:
        print("Brak nowych postów")


if __name__ == "__main__":
    main()
