#!/usr/bin/env python3
"""Pull the editions of "Portuguese Real Estate in 7 Minutes" from the Substack
feed and write them into the site.

What it does, every run:
1. Reads the public RSS feed of the Substack publication.
2. Merges every edition it finds into data/editions.json. Editions are never
   removed, so the archive keeps growing after they drop out of the feed.
3. Rewrites the blocks between the NEWSLETTER markers in index.html and
   newsletter.html, and the newsletter dates in sitemap.xml.

Files change only when an edition is new or different. Standard library only.

    python3 scripts/update_newsletter.py                  # live feed
    python3 scripts/update_newsletter.py --feed-file x.xml  # local copy, for tests
"""

import argparse
import email.utils
import html
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

FEED_URL = "https://pedrocacadorfaria.substack.com/feed"
SUBSCRIBE_URL = "https://pedrocacadorfaria.substack.com/subscribe"
NAME = "Portuguese Real Estate in 7 Minutes"
SITE = "https://faria.pro"
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "editions.json"
INDEX = ROOT / "index.html"
ARCHIVE = ROOT / "newsletter.html"
SITEMAP = ROOT / "sitemap.xml"
HOME_COUNT = 3
NS = {"content": "http://purl.org/rss/1.0/modules/content/"}

# Words kept capitalised when an old all-capitals headline is put in sentence case.
PROPER = {
    "government", "parliament", "portugal", "portuguese", "lisbon", "lisbon's", "porto",
    "algarve", "madeira", "azores", "cascais", "sintra", "comporta", "brussels",
    "european", "euribor", "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
}
ACRONYMS = {"eu", "ecb", "ine", "imt", "imi", "irs", "aima", "vat"}


class Headlines(HTMLParser):
    """Collects numbered headlines: Heading 3 since layout 3.0, bold text before it."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.h3, self.bold, self._stack, self._buf = [], [], [], []

    def handle_starttag(self, tag, attrs):
        if tag in ("h3", "strong", "b"):
            self._stack.append(tag)
            self._buf.append("")

    def handle_endtag(self, tag):
        if self._stack and self._stack[-1] == tag:
            self._stack.pop()
            text = " ".join(self._buf.pop().split())
            (self.h3 if tag == "h3" else self.bold).append(text)
            if self._buf:
                self._buf[-1] += text

    def handle_data(self, data):
        if self._buf:
            self._buf[-1] += data


NUMBERED = re.compile(r"^\d+(?:\.\d+)+\.?\s+(?P<text>.+)$")


def sentence_case(text):
    out = []
    for i, word in enumerate(text.lower().split()):
        core = re.sub(r"[^\w'’]", "", word)
        key = core.replace("’", "'")
        if core and key in ACRONYMS:
            word = word.replace(core, core.upper(), 1)
        elif core and (key in PROPER or i == 0):
            word = word.replace(core, core[:1].upper() + core[1:], 1)
        out.append(word)
    return " ".join(out)


def headlines_from(content):
    p = Headlines()
    p.feed(content or "")
    found = []
    for source in (p.h3, p.bold):
        for t in source:
            m = NUMBERED.match(t)
            if m and len(m.group("text").split()) >= 3 and not m.group("text").startswith("-"):
                found.append(m.group("text").rstrip(" .:"))
        if found:
            break
    return [sentence_case(h) if h.isupper() else h for h in found]


def label_from(title):
    parts = [p.strip() for p in title.split("|")]
    if len(parts) >= 3:
        return parts[1], " | ".join(parts[2:])
    rest = title.split(",", 1)[1].strip() if "," in title else title
    return "", rest


def read_feed(args):
    if args.feed_file:
        return Path(args.feed_file).read_bytes()
    req = urllib.request.Request(FEED_URL, headers={
        "User-Agent": "Mozilla/5.0 (compatible; faria.pro newsletter sync; +https://faria.pro)",
        "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def parse(feed_bytes):
    root = ET.fromstring(feed_bytes)
    editions = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").split("?")[0].strip()
        if not title or not link:
            continue
        issue, week = label_from(title)
        published = email.utils.parsedate_to_datetime(item.findtext("pubDate"))
        editions.append({
            "link": link,
            "title": title,
            "issue": issue,
            "week": week,
            "date": published.date().isoformat(),
            "headlines": headlines_from(item.findtext("content:encoded", namespaces=NS)),
        })
    return editions


def merge(old, new):
    by_link = {e["link"]: e for e in old}
    for e in new:
        by_link[e["link"]] = e
    merged = sorted(by_link.values(), key=lambda e: e["date"])
    for n, e in enumerate(merged, 1):
        if not e["issue"]:
            e["issue"] = f"Issue #{n}"
    return list(reversed(merged))


def nice_date(iso):
    y, m, d = (int(x) for x in iso.split("-"))
    months = ["January", "February", "March", "April", "May", "June", "July",
              "August", "September", "October", "November", "December"]
    return f"{months[m - 1]} {d}, {y}"


def card(e, limit, level):
    e_ = {k: html.escape(v) if isinstance(v, str) else v for k, v in e.items()}
    items = "".join(f"<li>{html.escape(h)}</li>" for h in e["headlines"][:limit])
    return (
        f'<article class="nl-card">'
        f'<div class="nl-meta"><span class="nl-issue">{e_["issue"]}</span>'
        f'<time datetime="{e_["date"]}">{nice_date(e["date"])}</time></div>'
        f'<h{level} class="nl-week"><a href="{e_["link"]}">{e_["week"]}</a></h{level}>'
        + (f'<ul class="nl-heads">{items}</ul>' if items else "")
        + f'<a class="nl-read" href="{e_["link"]}">Read the edition</a>'
        f"</article>"
    )


def json_ld(editions):
    data = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": f"{NAME}, all editions",
        "url": f"{SITE}/newsletter.html",
        "author": {"@id": f"{SITE}/#pedro"},
        "mainEntity": {
            "@type": "ItemList",
            "itemListElement": [
                {
                    "@type": "ListItem",
                    "position": i,
                    "item": {
                        "@type": "Article",
                        "headline": e["title"],
                        "url": e["link"],
                        "datePublished": e["date"],
                        "author": {"@id": f"{SITE}/#pedro"},
                        "about": e["headlines"][:6],
                    },
                }
                for i, e in enumerate(editions, 1)
            ],
        },
    }
    return '<script type="application/ld+json">\n' + json.dumps(data, ensure_ascii=False, indent=2) + "\n</script>"


def replace_block(text, name, body):
    start, end = f"<!-- {name}:START -->", f"<!-- {name}:END -->"
    pattern = re.compile(re.escape(start) + r".*?" + re.escape(end), re.S)
    if not pattern.search(text):
        sys.exit(f"Marker {name} not found")
    return pattern.sub(lambda _: f"{start}\n{body}\n{end}", text)


def write_if_changed(path, text):
    if path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")
        print(f"updated {path.name}")
        return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--feed-file")
    args = ap.parse_args()

    old = json.loads(DATA.read_text(encoding="utf-8")) if DATA.exists() else []
    editions = merge(old, parse(read_feed(args)))
    if not editions:
        sys.exit("No editions found in the feed")

    DATA.parent.mkdir(exist_ok=True)
    data_text = json.dumps(editions, ensure_ascii=False, indent=2) + "\n"
    if not DATA.exists() or DATA.read_text(encoding="utf-8") != data_text:
        DATA.write_text(data_text, encoding="utf-8")
        print("updated editions.json")

    home = "\n".join(card(e, 3, 3) for e in editions[:HOME_COUNT])
    changed = write_if_changed(INDEX, replace_block(INDEX.read_text(encoding="utf-8"), "NEWSLETTER", home))

    archive = ARCHIVE.read_text(encoding="utf-8")
    archive = replace_block(archive, "NEWSLETTER", "\n".join(card(e, 12, 2) for e in editions))
    archive = replace_block(archive, "NEWSLETTER-LD", json_ld(editions))
    changed |= write_if_changed(ARCHIVE, archive)

    if changed:
        latest = editions[0]["date"]
        sm = SITEMAP.read_text(encoding="utf-8")
        for page in ("", "newsletter.html"):
            sm = re.sub(
                rf"(<loc>{re.escape(SITE)}/{re.escape(page)}</loc>\s*<lastmod>)[^<]*(</lastmod>)",
                rf"\g<1>{latest}\g<2>", sm)
        write_if_changed(SITEMAP, sm)


if __name__ == "__main__":
    main()
