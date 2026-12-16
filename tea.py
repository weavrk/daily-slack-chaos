"""Finds reality TV gossip for the Hot Take section. Posts nothing.
Searches every show in reality-shows.csv twice (gossip, new seasons) plus its cast (kept up to date by shows.py).

  python3 tea.py stories       fresh gossip and new-season news, minus anything already posted
  python3 tea.py read <url>    the text of one article
"""
import datetime
import email.utils
import html
import random
import re
import sys
import time
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import shows
from drop import LOG, fetch

NICKNAMES = {
    "Salt Lake City": "RHOSLC", "New York City": "RHONY", "Potomac": "RHOP", "Beverly Hills": "RHOBH", "New Jersey": "RHONJ",
    "Atlanta": "RHOA", "Orange County": "RHOC", "Miami": "RHOM", "Rhode Island": "RHORI", "London": "RHOLDN",
}
# Titles that are also everyday phrases, so the network has to be mentioned too.
EVERYDAY = ["The Valley", "In the City", "Perfect Match", "Love Village", "Badly in Love", "Too Hot to Handle", "Sister Wives"]
CONTENT_FARMS = r"readers ?fusion|digital boom|el-balad|demokratis|newsbreak|bollywoodshaadis|meaww|howl\.link|soap dirt|culturecues"
FAILED = []  # searches that never got an answer
GOSSIP_FEEDS = {
    "Reality Blurb": "https://www.realityblurb.com/feed/",
    "Page Six Bravo": "https://pagesix.com/tag/bravo/feed/",
    "Page Six Housewives": "https://pagesix.com/tag/real-housewives/feed/",
}
DRAMA = ["slams", "feud", "shade", "claps back", "split", "backlash", "fans", "drama", "reunion", "dating", "calls out"]
NEW_SEASON = ["trailer", "premiere date", "new season", "casting", "joins cast"]
NEW_SEASON_TITLE = r"trailer|premiere|release date|start date|new season|season \d+ (cast|sets|returns)|casting|join(s|ing)? (the )?cast|comeback|spinoff"
COMMON = {"real", "housewives", "reality", "season", "love", "island", "house", "summer", "below", "deck", "bravo", "star", "stars", "after", "with", "from", "that", "this", "their", "about", "over", "says"}

# Work channel: never joke about these.
OFF_LIMITS = r"\b(obituar\w*|dead|death|dies|died|suicide|funeral|grief|mourn\w*|cancer|tumor|lumps?|hospital\w*|medical|surgery|overdose|rehab|relapse|miscarriage|assault\w*|abus\w*|rape\w*|sodomy|violence|arrest\w*|charged|charges|convicted|prison|jail|shooting|murder\w*|stalk\w*|police|custody|son|sons|daughters?|kids?|child|children|teen|baby|toddler|weight loss|ozempic|plastic surgery|racis\w*|slur)\b"
ADS = r"\b(amazon|deals?|shop|sale|under \$|gift guide|how to watch|live for free|stream)\b"


def clean(text):
    return " ".join(html.unescape(re.sub(r"<!\[CDATA\[|\]\]>|<[^>]+>", " ", html.unescape(text))).split())


def safe_fetch(url):
    try:
        return fetch(url)
    except Exception as e:
        print(f"(skipped {urllib.parse.urlparse(url).netloc}: {e})", file=sys.stderr)
        return ""


def items(source, xml):
    for block in re.findall(r"<item>(.*?)</item>", xml, re.S):
        def tag(name):
            m = re.search(rf"<{name}[^>]*>(.*?)</{name}>", block, re.S)
            return clean(m.group(1)) if m else ""
        try:
            when = email.utils.parsedate_to_datetime(tag("pubDate"))
        except (TypeError, ValueError):
            continue
        yield {"source": tag("source") or source, "title": tag("title"), "link": tag("link"), "when": when}


def google(query, days):
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": f"{query} when:{days}d", "hl": "en-US", "gl": "US", "ceid": "US:en"})
    for wait in (1, 20, 45, 90):  # Google blocks fast searching for a little while
        time.sleep(wait)
        try:
            return list(items("Google News", fetch(url)))
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503):
                break
        except OSError:
            pass
    FAILED.append(query)
    return []


def any_of(names):
    return "(" + " OR ".join(f'"{n}"' for n in names) + ")"


def names_for(row):
    """Every way a headline might refer to the show."""
    title = re.sub(r"^The (?=Real|Secret)", "", row["show"])
    names = [title] + [nick for city, nick in NICKNAMES.items() if row["show"].endswith("Housewives of " + city)]
    # Headlines often drop the accent, colon or comma.
    return list(dict.fromkeys(names + [re.sub(r"[:,]", "", title.replace("é", "e"))]))


def people(row, *columns):
    return [n for c in columns for n in row[c].split("; ") if n]


def search_show(row):
    """(gossip, new season news) for one show."""
    names = names_for(row)
    show = any_of(names) + (f' "{row["network"]}"' if row["show"] in EVERYDAY else "")
    past = people(row, "past_cast")
    cast = people(row, "current_cast", "extra_people") + random.sample(past, min(6, len(past)))
    mentions = re.compile(r"\b(" + "|".join(map(re.escape, names + cast)) + r")\b", re.I)
    gossip = google(f"{show} {any_of(DRAMA)}", 3)
    for i in range(0, len(cast), 8):
        # The article must mention the show too, or we get strangers with the same name.
        gossip += google(f"{any_of(cast[i:i + 8])} {show}", 3)
    new = [s for s in google(f"{show} {any_of(NEW_SEASON)}", 7) if re.search(NEW_SEASON_TITLE, s["title"], re.I)]
    return tuple([s for s in found if mentions.search(s["title"])] for found in (gossip, new))


def stories():
    with open(LOG) as f:
        log = f.read()
    now = datetime.datetime.now(datetime.timezone.utc)
    today = datetime.date.today()
    rows = [r for r in shows.load() if r["search"] != "no"]
    seen = []

    def show_fresh(found, limit):
        shown = 0
        for s in sorted(found, key=lambda s: s["when"], reverse=True):
            headline = s["title"].rsplit(" - ", 1)[0]
            words = frozenset(re.findall(r"\w{4,}", headline.lower())) - COMMON
            if (
                (now - s["when"]).days > 7
                or s["link"] in log
                or re.search(OFF_LIMITS, headline, re.I)
                or re.search(ADS, headline, re.I)
                or re.search(CONTENT_FARMS, s["source"], re.I)
                or any(len(words & old) >= min(4, len(words), len(old)) for old in seen)  # same story, another outlet
            ):
                continue
            seen.append(words)
            # Google News links don't lead to readable articles, so only the headline is useful.
            link = "" if "news.google.com" in s["link"] else f"\n  {s['link']}"
            print(f"- {headline} [{s['source']}, {s['when']:%b %d}]{link}")
            shown += 1
            if shown == limit:
                break
        return shown

    print("== STARTING SOON")
    for r in sorted(rows, key=lambda r: r["premiere"]):
        if r["premiere"] and 0 <= (datetime.date.fromisoformat(r["premiere"]) - today).days <= 45:
            print(f"- {r['show']}: {r['premiere']} on {r['network']}")

    print("\n== GOSSIP SITES (mostly Bravo)")
    show_fresh([s for source, url in GOSSIP_FEEDS.items() for s in items(source, safe_fetch(url))], 25)

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(search_show, rows))
    quiet = []
    for row, (gossip, new) in zip(rows, results):
        print(f"\n== {row['show']} ({row['network']}, {row['status'] or 'no dates'})")
        if not show_fresh(gossip, 4) + show_fresh(new, 2):
            quiet.append(row["show"])
    print(f"\nSearched {len(rows)} shows. Nothing new for: {', '.join(quiet) or 'none'}")
    if FAILED:
        print(f"WARNING: {len(FAILED)} searches failed, so some shows may be missing news.")


def read(url):
    page = re.sub(r"<(script|style|noscript)\b.*?</\1>", "", fetch(url), flags=re.S)
    text = [clean(p) for p in re.findall(r"<p\b[^>]*>(.*?)</p>", page, re.S)]
    print("\n".join(p for p in text if len(p) > 40)[:6000])


if __name__ == "__main__":
    if sys.argv[1:] == ["stories"]:
        stories()
    elif len(sys.argv) == 3 and sys.argv[1] == "read":
        read(sys.argv[2])
    else:
        sys.exit(__doc__)
