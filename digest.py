import json
import os
import re
import smtplib
from datetime import datetime
from email.message import EmailMessage

import feedparser
import requests

SEEN_FILE = "seen.json"


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def clean(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text or "")).strip()


def fetch_candidates(cfg, seen):
    keywords = [k.lower() for k in cfg.get("keywords", [])]
    items = []
    for feed in cfg["feeds"]:
        parsed = feedparser.parse(feed["url"])
        for e in parsed.entries[:20]:
            uid = e.get("id") or e.get("link")
            if not uid or uid in seen:
                continue
            title, summary = clean(e.get("title")), clean(e.get("summary"))[:400]
            if keywords and not any(k in f"{title} {summary}".lower() for k in keywords):
                continue
            items.append({"uid": uid, "source": feed["name"], "title": title,
                          "summary": summary, "link": e.get("link", "")})
    return items[: cfg.get("max_items", 10)]


def summarize(items, cfg):
    if not os.getenv("ANTHROPIC_API_KEY"):
        return None
    import anthropic

    listing = "\n".join(
        f"{i + 1}. [{x['source']}] {x['title']} - {x['summary']} ({x['link']})"
        for i, x in enumerate(items)
    )
    prompt = (
        f"Write a short daily learning digest for someone studying: {', '.join(cfg.get('topics', []))}. "
        "For each item give a one-line takeaway on why it is worth their time, then its link. "
        "Plain text only, no markdown.\n\n" + listing
    )
    msg = anthropic.Anthropic().messages.create(
        model=os.getenv("CLAUDE_MODEL", "claude-haiku-5-5"),
        max_tokens=1200,
        messages=[{"role": "user", "content": prompt}],
    )
    return msg.content[0].text


def plain(items):
    return "\n\n".join(f"- {x['title']} ({x['source']})\n{x['link']}" for x in items)


def send_telegram(text):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return False
    for i in range(0, len(text), 4000):
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": text[i : i + 4000], "disable_web_page_preview": True},
            timeout=30,
        )
        r.raise_for_status()
    return True


def send_email(subject, text):
    user, pw, to = os.getenv("SMTP_USER"), os.getenv("SMTP_PASS"), os.getenv("EMAIL_TO")
    if not (user and pw and to):
        return False
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    msg.set_content(text)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
        s.login(user, pw)
        s.send_message(msg)
    return True


def main():
    cfg = load_json("sources.json", {})
    seen = set(load_json(SEEN_FILE, []))
    items = fetch_candidates(cfg, seen)
    if not items:
        print("Nothing new today.")
        return
    subject = f"Learning digest - {datetime.now():%d %b %Y}"
    body = f"{subject}\n\n{summarize(items, cfg) or plain(items)}"
    sent = send_telegram(body) | send_email(subject, body)
    if not sent:
        raise SystemExit("No delivery channel configured. Set Telegram or email secrets.")
    seen.update(x["uid"] for x in items)
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen)[-2000:], f)
    print(f"Sent {len(items)} items.")


if __name__ == "__main__":
    main()
