"""Finds candidates for Unhinged Headline and This Day in History. Posts nothing.

  python3 finds.py headlines    weird news from the last few days
  python3 finds.py history      what happened on today's date, 1985 to 2020

Read an article with: python3 tea.py read <url>
"""
import datetime
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor

import tea
from drop import LOG, fetch, is_used, today

SEARCHES = [
    '"florida man"', '"florida woman"', 'intitle:"accidentally"', '"you can\'t make this up"',
    'intitle:bizarre', '"police say" (goat OR alligator OR emu OR monkey OR peacock OR pig OR llama)',
    '(mayor OR "city council" OR "town council") (bizarre OR prank OR mascot OR goat OR raccoon)',
    'intitle:"world record" (strangest OR weirdest OR unusual)',
]
NPR = "https://feeds.npr.org/1146/rss.xml"
# Arrests are fine here. Anyone hurt, anything sexual, and kids are not.
NOT_FUNNY = r"\b(dead|deadly|death\w*|dies|died|body|bodies|kill\w*|murder\w*|manslaughter|fatal\w*|maul\w*|stab\w*|shoot\w*|shot|gun\w*|rifle|bomb\w*|strike|terror\w*|missing|kidnap\w*|abduct\w*|assault\w*|abus\w*|attack\w*|rape\w*|sex\w*|molest\w*|porn\w*|nude|naked|child\w*|kids?|baby|babies|infant|toddler|teen\w*|boys?|girls?|daycare|school\w*|student\w*|suicid\w*|schizo\w*|mental\w*|overdose\w*|cancer|hospital\w*|injur\w*|hurt|victims?|racis\w*|hate|immigra\w*|deport\w*|ICE|Israel\w*|Gaza|Ukrain\w*|Trump|Biden|crash\w*|funeral|homeless|CSAM|explosive\w*|disappear\w*|IDF|grim|manhunt)\b"
GRIM = r"\b(dead|death\w*|dies|died|kill\w*|murder\w*|massacre\w*|shoot\w*|shot|bomb\w*|crash\w*|terror\w*|suicid\w*|rape\w*|assault\w*|abus\w*|hostage\w*|earthquake|hurricane|tornado\w*|execut\w*|victims?|injur\w*|genocide|war)\b"
PAGES = ["{}_in_the_United_States", "{}_in_American_television"]
MONTHS = "January February March April May June July August September October November December".split()


def headlines():
    recent = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=14)
    found = [s for s in tea.items("NPR", tea.safe_fetch(NPR)) if s["when"] > recent]
    with ThreadPoolExecutor(3) as pool:
        for batch in pool.map(lambda q: tea.google(q, 4), SEARCHES):
            found += batch[:40]
    with open(LOG) as f:
        log = f.read()
    seen = []
    for s in found:
        title = s["title"].rsplit(" - ", 1)[0]
        words = frozenset(re.findall(r"\w{4,}", title.lower()))
        if (
            s["link"] in log or title in log
            or re.search(NOT_FUNNY, title, re.I)
            or re.search(tea.ADS, title, re.I)
            or re.search(tea.CONTENT_FARMS, s["source"], re.I)
            or any(len(words & old) >= min(4, len(words), len(old)) for old in seen)
        ):
            continue
        seen.append(words)
        link = "" if "news.google.com" in s["link"] else f"\n  {s['link']}"
        print(f"- {title} [{s['source']}, {s['when']:%b %d}]{link}")
    if tea.FAILED:
        print(f"WARNING: {len(tea.FAILED)} searches failed, so this list is short.")


def unwiki(line):
    line = re.sub(r"<ref[^>/]*/>|<ref.*?(</ref>|$)", "", line)
    for _ in range(3):
        line = re.sub(r"\{\{[^{}]*\}\}", "", line)
    line = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", line)
    return tea.clean(re.sub(r"'{2,}", "", line)).lstrip("*| ").strip()


def from_page(title, day):
    """Lines about this date on a "2009 in ..." page: either "* December 18 – ..." or a table row."""
    page = tea.safe_fetch(f"https://en.wikipedia.org/w/index.php?title={title}&action=raw")
    page = re.split(r"\n==+[^=\n]*(?:Births|Deaths)", page)[0]
    date = rf"{MONTHS[day.month - 1]} {day.day}"
    out = []
    for m in re.finditer(rf"^\*+ ?(?:\[\[)?{date}(?:\]\])?\s*(?:–|&ndash;|-|:)?\s*(.*(?:\n\*\*.*)*)", page, re.M):
        out += [unwiki(l) for l in m.group(1).split("\n")]
    for m in re.finditer(rf"^\|[^\n]*\b{date}\b\s*\n((?:\|(?!-)[^\n]*\n?){{1,2}})", page, re.M):
        out.append(unwiki(m.group(1).replace("\n", " ")))
    return [l for l in out if len(l) > 25 and not re.search(r"\(b\. |\| ?[KW][A-Z]{2,3}\b", l)]


def history():
    day = today()
    found = {}
    feed = tea.safe_fetch(f"https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/all/{day:%m/%d}")
    if feed:
        data = json.loads(feed)
        for e in data.get("selected", []) + data.get("events", []):
            found.setdefault(e["year"], []).append(tea.clean(e["text"]))
    jobs = [(year, p.format(year)) for year in range(1985, 2021) for p in PAGES]
    with ThreadPoolExecutor(4) as pool:
        for (year, _), lines in zip(jobs, pool.map(lambda j: from_page(j[1], day), jobs)):
            found.setdefault(year, []).extend(lines)
    print(f"{day:%B} {day.day} (key is the full date, e.g. 2009-{day:%m-%d}). Leads only: confirm the date before posting.")
    for year in sorted(found):
        if not 1985 <= year <= 2020 or is_used("history", f"{year}-{day:%m-%d}"):
            continue
        for line in dict.fromkeys(found[year]):
            if not re.search(GRIM, line, re.I):
                print(f"- {year}: {line[:260]}")


if __name__ == "__main__":
    if sys.argv[1:] == ["headlines"]:
        headlines()
    elif sys.argv[1:] == ["history"]:
        history()
    else:
        sys.exit(__doc__)
