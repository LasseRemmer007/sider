#!/usr/bin/env python3
"""REMMER RYGTER: henter transfernyheder om FC København og Crystal Palace.

Kører i GitHub Actions. Henter RSS-feeds, filtrerer på transferord, gemmer
remmerrygter/news.json og sender push-notifikationer via ntfy.sh for nye historier.
Kun standardbiblioteket bruges.
"""
import email.utils
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "remmerrygter", "news.json")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
PAGE_URL = "https://sider.lasseremmer.dk/remmerrygter/"
MAX_ITEMS = 400
MAX_AGE_DAYS = 60
MAX_NOTIFY = 6


def gnews(query, lang):
    if lang == "da":
        tail = "hl=da&gl=DK&ceid=DK:da"
    else:
        tail = "hl=en-GB&gl=GB&ceid=GB:en"
    return "https://news.google.com/rss/search?q=" + urllib.parse.quote(query) + "&" + tail


TEAMS = {
    "fck": {
        "name": "FC København",
        "feeds": [
            # Google News har ingen dansk udgave, så danske medier hentes via site:-søgning
            gnews('(FCK OR "FC København") site:tipsbladet.dk when:14d', "en"),
            gnews('(FCK OR "FC København") site:bold.dk when:14d', "en"),
            gnews('(FCK OR "FC København") (site:bt.dk OR site:ekstrabladet.dk OR site:tv2.dk OR site:dr.dk OR site:jyllands-posten.dk OR site:jp.dk OR site:politiken.dk OR site:via.ritzau.dk OR site:superliga.dk) when:14d', "en"),
            gnews('(FCK OR "FC København") site:fck.dk when:30d', "en"),
            gnews('("FC København" OR FCK OR "FC Copenhagen") tipsbladet when:14d', "en"),
            gnews('("FC Copenhagen" OR "FC København" OR FCK) "Fabrizio Romano" when:30d', "en"),
            gnews('"FC Copenhagen" site:skysports.com when:30d', "en"),
            gnews('("FC København" OR "FC Copenhagen") (site:transfermarkt.com OR site:transfermarkt.co.uk OR site:transfermarkt.de) when:30d', "en"),
            gnews('"FC Copenhagen" (transfer OR signing OR bid OR loan OR deal OR contract) when:14d', "en"),
            "https://www.dr.dk/nyheder/service/feeds/sporten",
            "https://bold.dk/feed/rss.xml",
            "https://feeds.services.tv2.dk/api/feeds/sport/rss",
        ],
        "names": [r"\bFCK\b", r"FC København", r"FC Copenhagen", r"\bKøbenhavn", r"\bCopenhagen", r"Parken"],
    },
    "palace": {
        "name": "Crystal Palace",
        "feeds": [
            gnews('"Crystal Palace" (transfer OR signing OR bid OR loan OR deal OR contract OR target OR fee) when:14d', "en"),
            gnews('"Crystal Palace" (transfer OR køb OR salg OR skifter OR kontrakt OR leje) when:14d', "da"),
            gnews('"Crystal Palace" "Fabrizio Romano" when:14d', "en"),
            gnews('"Crystal Palace" site:skysports.com when:14d', "en"),
            gnews('"Crystal Palace" (site:nytimes.com OR site:theathletic.com OR Ornstein) when:14d', "en"),
            gnews('"Crystal Palace" (site:espn.co.uk OR site:espn.com OR site:standard.co.uk OR site:croydonadvertiser.co.uk OR site:mylondon.news) when:14d', "en"),
            gnews('"Crystal Palace" (site:premierleague.com OR site:cpfc.co.uk OR site:transfermarkt.com OR site:transfermarkt.co.uk) when:30d', "en"),
            "https://www.skysports.com/rss/11095",
            "https://feeds.bbci.co.uk/sport/football/teams/crystal-palace/rss.xml",
            "https://www.theguardian.com/football/crystalpalace/rss",
        ],
        "names": [r"Crystal Palace", r"\bPalace\b", r"\bEagles\b", r"Selhurst", r"Glasner"],
    },
}

TRANSFER = re.compile(
    r"transfer|skift|\bkøb(?!enhavn)|\bsolgt|\bsalg|\bsælg|kontrakt|\blej|rygte|\bhent|interesse|\bbud\b|underskr|forlæng|"
    r"afløser|prøvetræn|tilbud|vinduet|klubskifte|millioner|jagt|på vej|farvel|frikøb|prisskilt|clause|\bpay|price|valued|-rated|discount|indkøb|afgiv|udlej|ny mand|vil have|ankom|"
    r"\bsign|\bdeal|\bbid\b|\bloan|\bfee\b|target|contract|\bmove\b|\bagree|interest|linked|swoop|rumou?r|medical|"
    r"window|\boffer|\btalks\b|pursu|chase|approach|\bexit|depart|\bsell|\bsale\b|\bbuy|extension|scout|"
    r"here we go|wanted|race for|in for|close in|nears?\b|set to join|joins?\b|leaves?\b",
    re.I,
)
OFFICIAL = re.compile(
    r"officiel|bekræft|præsenter|skriver under|underskriver|skrevet under|er færdig|på plads|"
    r"confirm|complete[sd]?\b|officially|\bsigns\b|\bjoins\b|unveil|here we go|announce",
    re.I,
)
RUMOUR = re.compile(r"rygte|interesse|\bbud\b|forhandl|ønske|kig|rumou?r|linked|target|interest|talks|eye|monitor|consider|\bbid\b|race for|weigh", re.I)

# støj: kampreferater, billetter, byggeri m.m.
NOISE = re.compile(
    r"housing|affordable|construction|ticket|billet|\bwomen|kvinde|\bu1[789]\b|\bu2[13]\b|player ratings|spillerkarakter|"
    r"highlights|live:|\blive\b blog|preview|predicted line|prediction|odds|betting|signs of life|vejret|"
    r"carabao cup quarter|kamprapport|match report|tabel|statisti|prediks|livestream|lagoppstilling|holdopstilling|resultat",
    re.I,
)

UA = "Mozilla/5.0 (compatible; RemmerRygter/1.0; +" + PAGE_URL + ")"


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read()


def strip_tags(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def parse_date(s):
    if not s:
        return None
    try:
        d = email.utils.parsedate_to_datetime(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None


def norm_title(t):
    t = t.lower()
    t = re.sub(r"[^a-z0-9æøåéü ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def parse_feed(raw, feed_url):
    items = []
    root = ET.fromstring(raw)
    host = urllib.parse.urlparse(feed_url).hostname or ""
    for it in root.iter("item"):
        title = strip_tags(it.findtext("title") or "")
        link = (it.findtext("link") or "").strip()
        desc = strip_tags(it.findtext("description") or "")
        src_el = it.find("source")
        source = (src_el.text or "").strip() if src_el is not None else ""
        if "news.google" in host:
            # Google News-titler slutter med " - Kilde"
            if source and title.endswith(" - " + source):
                title = title[: -len(" - " + source)].strip()
            desc = ""  # beskrivelsen er bare links
        elif "bbc" in host:
            source = "BBC Sport"
        elif "skysports" in host:
            source = "Sky Sports"
        elif "guardian" in host:
            source = "The Guardian"
        elif not source:
            source = {"www.dr.dk": "DR", "feeds.tv2.dk": "TV 2 Sport", "bold.dk": "bold.dk", "feeds.services.tv2.dk": "TV 2 Sport", "ekstrabladet.dk": "Ekstra Bladet", "www.tipsbladet.dk": "Tipsbladet"}.get(host, host)
        if not title or not link:
            continue
        items.append({
            "title": title,
            "link": link,
            "source": source or host,
            "summary": desc[:280],
            "published": parse_date(it.findtext("pubDate")),
        })
    return items


def relevant(team_key, it):
    names = re.compile("|".join(TEAMS[team_key]["names"]), re.I)
    text = it["title"] + " " + (it.get("summary") or "")
    return bool(names.search(text) and TRANSFER.search(text) and not NOISE.search(it["title"]))


def classify(text):
    if OFFICIAL.search(text):
        return "officielt"
    if RUMOUR.search(text):
        return "rygte"
    return "nyhed"


def notify(item, team_name):
    if not NTFY_TOPIC:
        return
    emoji = "lion" if item["team"] == "fck" else "eagle"
    label = {"officielt": "OFFICIELT", "rygte": "RYGTE", "nyhed": "NYT"}[item["tag"]]
    body = {
        "topic": NTFY_TOPIC,
        "title": f"{team_name} · {label}",
        "message": f"{item['title']}\n({item['source']})",
        "click": item["link"],
        "tags": [emoji, "soccer"],
        "actions": [{"action": "view", "label": "REMMER RYGTER", "url": PAGE_URL}],
    }
    if item["tag"] == "officielt":
        body["priority"] = 4
    send_ntfy(body)


def send_ntfy(body):
    req = urllib.request.Request(
        "https://ntfy.sh/",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": UA},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as e:  # notifikationer må aldrig vælte kørslen
        print("ntfy fejl:", e, file=sys.stderr)


def main():
    now = datetime.now(timezone.utc)
    now_s = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    first_run = not os.path.exists(OUT)
    old = {"items": []}
    if not first_run:
        with open(OUT, encoding="utf-8") as f:
            old = json.load(f)
    known = {it["id"]: it for it in old.get("items", [])}
    known_titles = {(it["team"], norm_title(it["title"])) for it in old.get("items", [])}

    fresh = []
    status = {}
    feed_status = []
    for key, team in TEAMS.items():
        got = 0
        for url in team["feeds"]:
            fs = {"team": key, "url": url, "fetched": 0, "kept": 0}
            feed_status.append(fs)
            try:
                raw = fetch(url)
                items = parse_feed(raw, url)
                fs["fetched"] = len(items)
            except Exception as e:
                print(f"[{key}] feed fejlede: {url[:90]} -> {e}", file=sys.stderr)
                fs["error"] = str(e)[:200]
                continue
            for it in items:
                if not relevant(key, it):
                    if len(fs.setdefault("skipped", [])) < 6:
                        fs["skipped"].append(it["title"][:120])
                    continue
                fs["kept"] += 1
                nt = norm_title(it["title"])
                if (key, nt) in known_titles:
                    continue
                iid = hashlib.sha1((key + "|" + nt).encode("utf-8")).hexdigest()[:14]
                if iid in known:
                    continue
                it.update(id=iid, team=key, tag=classify(it["title"]), firstSeen=now_s)
                if not it["published"]:
                    it["published"] = now_s
                known[iid] = it
                known_titles.add((key, nt))
                fresh.append(it)
                got += 1
        status[key] = got
        time.sleep(1)

    # ryd op: maks alder og antal
    cutoff = now.timestamp() - MAX_AGE_DAYS * 86400
    def ts(it):
        try:
            return datetime.strptime(it["published"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
        except Exception:
            return now.timestamp()
    # gamle historier vurderes igen med de nuværende filtre
    items = []
    for it in known.values():
        if ts(it) < cutoff or not relevant(it["team"], it):
            continue
        it["tag"] = classify(it["title"])
        if re.search(r"romano|here we go", it["title"] + " " + (it.get("summary") or "") + " " + it.get("source", ""), re.I):
            it["romano"] = True
        items.append(it)
    items.sort(key=ts, reverse=True)
    items = items[:MAX_ITEMS]

    changed = bool(fresh) or len(items) != len(old.get("items", []))
    data = {
        "updated": now_s if (changed or first_run) else old.get("updated", now_s),
        "teams": {k: {"name": v["name"]} for k, v in TEAMS.items()},
        "ntfyTopic": NTFY_TOPIC,
        "feeds": feed_status,
        "items": items,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"Nye historier: {status} (i alt {len(items)})")

    # notifikationer: ikke ved første kørsel, og kun historier fra de sidste 3 dage
    if first_run or not NTFY_TOPIC:
        return
    recent = [it for it in fresh if ts(it) >= now.timestamp() - 3 * 86400]
    recent.sort(key=ts)
    if len(recent) <= MAX_NOTIFY:
        for it in recent:
            notify(it, TEAMS[it["team"]]["name"])
            time.sleep(0.5)
    else:
        counts = {k: sum(1 for it in recent if it["team"] == k) for k in TEAMS}
        lines = [f"{TEAMS[k]['name']}: {n} nye" for k, n in counts.items() if n]
        top = [it["title"] for it in recent[-3:]]
        send_ntfy({
            "topic": NTFY_TOPIC,
            "title": f"REMMER RYGTER · {len(recent)} nye transferhistorier",
            "message": "\n".join(lines) + "\n\n" + "\n".join("• " + t for t in top),
            "click": PAGE_URL,
            "tags": ["soccer", "newspaper"],
        })


if __name__ == "__main__":
    main()
