"""Checks, posts and logs the daily drop. slack-daily-log.txt is the only history.
Nothing ever repeats, in any section, including sections added later.

  python3 drop.py next                          pick today's section
  python3 drop.py used <section>                list what was already posted
  python3 drop.py check <section> "<key>"       exit 1 if it was ever posted
  python3 drop.py gcs|gns                       find that account's newest unposted photo
  python3 drop.py post <section> "<key>" payload.json body.txt [--dry-run]

<key> is what must never repeat:
  word    the word
  media   the stories, separated by ";" e.g. "Spotify Wrapped Audio Twin; Golden Globe nominations"
  tea/odd the article link and the story, separated by ";"
  stars   today's date, e.g. 2026-12-17
  history the date it happened, e.g. 1989-12-17
  other   a unique ID (Instagram post ID, YouTube video ID, link...)
"post" refuses repeats, sends to Slack once, then appends body.txt to the log.
"""
import datetime
import html
import json
import os
import random
import re
import sys
import urllib.request
import zoneinfo

LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "slack-daily-log.txt")
# Share of posts per section, in percent. Must add up to 100.
MIX = {
    "stars": 20, "tea": 15, "media": 11, "history": 11, "word": 11, "odd": 11, "gcs": 8, "gns": 8, "beast": 5,
}
# Posts before this date don't count toward the mix. Set it to today when you change MIX.
MIX_START = datetime.date(2026, 12, 17)
# Sections made of stories. A story used in one can't run in the others.
STORIES = ("media", "tea", "odd")
# Instagram sections: account, and what a real caption on it looks like.
INSTAGRAM = {
    "gcs": ("girlscarryingshit", r"^.*carrying shit:.*$"),
    "gns": ("girlsnightstands", r"^good .* from .*$"),
}
ENTRY = re.compile(r"^--- \[[\d-]+\] \((\w+)\) ---\n(.*?)(?=^--- \[|\Z)", re.M | re.S)


def today():
    """Eastern time, because GitHub's clock is already on tomorrow in the evening."""
    return datetime.datetime.now(zoneinfo.ZoneInfo("America/New_York")).date()


def next_section(day, history):
    """MrBeast is a random surprise. Everything else goes to whichever section is furthest behind its share."""
    if random.Random(day.toordinal()).random() < MIX["beast"] / 100:
        return "beast"
    shares = {s: share for s, share in MIX.items() if s != "beast"}
    posts = [s for date, s in history if date >= MIX_START and s in shares][-100:]
    behind = {s: share / sum(shares.values()) * (len(posts) + 1) - posts.count(s) for s, share in shares.items()}
    if posts:
        behind.pop(posts[-1])  # never the same section twice in a row
    return max(behind, key=behind.get)


def history():
    with open(LOG) as f:
        found = re.findall(r"^--- \[([\d-]+)\] \((\w+)\) ---$", f.read(), re.M)
    return [(datetime.date.fromisoformat(d), s) for d, s in found]


def used(section):
    with open(LOG) as f:
        bodies = [body.strip() for s, body in ENTRY.findall(f.read()) if s == section]
    if section == "word":
        found = [re.search(r"Word of the Day:\s*([^*\n]+)", b) for b in bodies]
        return [m.group(1).strip() for m in found if m]
    if section in STORIES:
        return bodies
    return [b.split("|")[0].strip() for b in bodies]


def normalize(section, key):
    if section != "word":
        return key.strip()
    # "Locked in" == "locking in", "Job-hugging" == "job hugging"
    words = re.findall(r"[a-z0-9]+", key.lower().replace("'", "").replace("’", ""))
    stems = [re.sub(r"(ing|ed|es|s|e)$", "", w) if len(w) > 4 else w for w in words]
    return "".join(re.sub(r"([a-z])\1$", r"\1", s) for s in stems)  # rotting -> rot


def plain(text):
    return " ".join(re.findall(r"\w+", re.sub(r"['’]", "", text.lower())))


def is_used(section, key):
    if section in STORIES:
        # A story is used if its name or link appears anywhere in any past story post.
        return any(f" {plain(key)} " in f" {plain(b)} " for s in STORIES for b in used(s))
    return normalize(section, key) in {normalize(section, k) for k in used(section)}


def stories(key):
    return [s.strip() for s in key.split(";") if s.strip()]


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read().decode(errors="ignore")


def find_photo(section):
    """Newest post on the account that isn't in the log, straight from Instagram."""
    account, caption_pattern = INSTAGRAM[section]
    page = fetch(f"https://www.instagram.com/{account}/embed/")
    ids = dict.fromkeys(re.findall(r"(?:shortcode\W{1,8}|/(?:p|reel)\\*/)([A-Za-z0-9_-]{11})", page))
    for post_id in ids:
        if is_used(section, post_id):
            continue
        page = fetch(f"https://www.instagram.com/p/{post_id}/embed/captioned/")
        tag = re.search(r'<img[^>]*class="EmbeddedMediaImage"[^>]*>', page)
        image = re.search(r'src="([^"]+)"', tag.group(0)) if tag else None
        block = re.search(r'<div class="Caption">(.*?)<div class="CaptionComments"', page, re.S)
        text = html.unescape(re.sub(r"<[^>]+>", "\n", block.group(1))) if block else ""
        # Extra carousel slides have no caption, so this also skips those.
        caption = re.search(caption_pattern, text, re.M | re.I)
        if image and caption:
            return {
                "post_id": post_id,
                "image_url": html.unescape(image.group(1)),
                "caption": caption.group(0).strip(),
            }
    return None


def post(section, key, payload_path, body_path, dry_run):
    with open(payload_path) as f:
        payload = json.load(f)
    with open(body_path) as f:
        body = f.read().strip()
    keys = stories(key) if section in STORIES else [key.strip()]
    if not keys or any(len(plain(k)) < 2 for k in keys):
        sys.exit("A real key is required so this can't repeat later. Nothing sent.")
    for k in keys:
        if is_used(section, k):
            sys.exit(f"REPEAT: {k} was already posted. Nothing sent. Pick another.")
    if section == "history" and not re.fullmatch(rf"(19|20)\d\d-{today():%m-%d}", key):
        sys.exit(f"The key must be a past year plus today's date, like 2009-{today():%m-%d}. Nothing sent.")
    # The log entry must carry the key, or the next run can't see it.
    if section in ("tea", "odd") and (len(keys) < 2 or not keys[0].startswith("http")):
        sys.exit('The key must be "<link>; <story>". Nothing sent.')
    if section in STORIES:
        body = f"{body}\nStories: {'; '.join(keys)}"
    else:
        logged = f"Word of the Day: {key}" if section == "word" else f"{key} |"
        if not body.startswith(logged):
            sys.exit(f'body.txt must start with "{logged}". Nothing sent.')
    if section == "word" and f"Word of the Day: {key}*" not in payload.get("text", ""):
        sys.exit("The word in payload.json does not match the key. Nothing sent.")
    if dry_run:
        print("DRY RUN: checks passed, nothing sent or logged.")
        return
    req = urllib.request.Request(
        os.environ["SLACK_WEBHOOK_URL"],
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        print(f"Slack HTTP status: {r.status}")
    with open(LOG, "a") as f:
        f.write(f"--- [{today().isoformat()}] ({section}) ---\n{body}\n\n")
    print("Logged.")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--dry-run"]
    if args == ["next"]:
        print(next_section(today(), history()))
    elif len(args) == 2 and args[0] == "used":
        print("\n".join(used(args[1])))
    elif len(args) == 1 and args[0] in INSTAGRAM:
        found = find_photo(args[0])
        if not found:
            sys.exit("No unposted photo found.")
        print(json.dumps(found, indent=2, ensure_ascii=False))
    elif len(args) == 3 and args[0] == "check":
        if is_used(args[1], args[2]):
            sys.exit(f"USED: {args[2]}")
        print(f"OK: {args[2]}")
    elif len(args) == 5 and args[0] == "post":
        post(*args[1:], dry_run="--dry-run" in sys.argv)
    else:
        sys.exit(__doc__)
