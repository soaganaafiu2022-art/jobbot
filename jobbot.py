"""Private job-alert bot. Modes: run (default), check, test. Standard library only."""
import hashlib, html, json, os, re, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

WAT = timezone(timedelta(hours=1))
MAX_AGE_DAYS, MAX_PER_RUN = 14, 20
# Company career boards to watch. "check" mode shows which names actually work.
GREENHOUSE = ["gitlab", "canonical"]
ASHBY = []

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "personal-job-alerts/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()

def when(v):
    if not v: return None
    try:
        if isinstance(v, (int, float)) or str(v).isdigit():
            n = float(v); n = n / 1000 if n > 1e11 else n
            return datetime.fromtimestamp(n, timezone.utc)
        try: d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except ValueError: d = parsedate_to_datetime(str(v))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception: return None

def job(title, company, location, url, posted, desc="", level=""):
    if isinstance(location, list): location = ", ".join(map(str, location))
    if isinstance(level, list): level = ", ".join(map(str, level))
    return dict(title=html.unescape(str(title or "")).strip(), company=html.unescape(str(company or "")).strip(),
                location=str(location or "").strip(), url=str(url or "").strip(), posted=when(posted),
                desc=re.sub(r"<[^>]+>", " ", str(desc or "")), level=str(level or ""))

def remotive():
    return [job(j["title"], j["company_name"], j.get("candidate_required_location"), j["url"], j.get("publication_date"), j.get("description"))
            for j in json.loads(get("https://remotive.com/api/remote-jobs"))["jobs"]]
def remoteok():
    return [job(j["position"], j.get("company"), j.get("location"), j.get("url"), j.get("date"), j.get("description"))
            for j in json.loads(get("https://remoteok.com/api")) if "position" in j]
def jobicy():
    return [job(j["jobTitle"], j["companyName"], j.get("jobGeo"), j["url"], j.get("pubDate"), j.get("jobDescription"), j.get("jobLevel"))
            for j in json.loads(get("https://jobicy.com/api/v2/remote-jobs?count=100&industry=dev"))["jobs"]]
def himalayas():
    return [job(j["title"], j.get("companyName"), j.get("locationRestrictions") or "Worldwide", j.get("applicationLink") or j.get("guid"),
                j.get("pubDate"), j.get("description"), j.get("seniority"))
            for j in json.loads(get("https://himalayas.app/jobs/api?limit=20"))["jobs"]]
def arbeitnow():
    return [job(j["title"], j["company_name"], j.get("location"), j["url"], j.get("created_at"), j.get("description"))
            for j in json.loads(get("https://www.arbeitnow.com/api/job-board-api"))["data"]]

def rss(url, default_location=""):
    out = []
    for item in ET.fromstring(get(url)).iter("item"):
        f = {c.tag.split("}")[-1].lower(): (c.text or "") for c in item}
        title, company = f.get("position") or f.get("title", ""), f.get("company", "")
        if not company and ": " in title: company, title = title.split(": ", 1)
        elif not company and " at " in title: title, company = title.rsplit(" at ", 1)
        out.append(job(title, company, f.get("location") or f.get("region") or default_location,
                       f.get("link"), f.get("pubdate"), f.get("description")))
    return out

def greenhouse(slug):
    return [job(j["title"], slug.title(), j.get("location", {}).get("name"), j["absolute_url"], j.get("first_published"))
            for j in json.loads(get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"))["jobs"]]
def ashby(slug):
    return [job(j["title"], slug.title(), j.get("location"), j["jobUrl"], j.get("publishedAt"), j.get("descriptionPlain"))
            for j in json.loads(get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}"))["jobs"]]

# name: (fetch function, minimum minutes between requests)
SOURCES = {
    "Remotive": (remotive, 360), "Remote OK": (remoteok, 60), "Jobicy": (jobicy, 60),
    "Himalayas": (himalayas, 60), "Arbeitnow": (arbeitnow, 60),
    "We Work Remotely": (lambda: rss("https://weworkremotely.com/remote-jobs.rss"), 60),
    "MyJobMag": (lambda: rss("https://www.myjobmag.com/aggregate_feed.xml", "Nigeria"), 30),
    "HotNigerianJobs": (lambda: rss("https://www.hotnigerianjobs.com/feed/rss.xml", "Nigeria"), 30),
}
for s in GREENHOUSE: SOURCES[f"{s} careers"] = (lambda s=s: greenhouse(s), 60)
for s in ASHBY: SOURCES[f"{s} careers"] = (lambda s=s: ashby(s), 60)

ROLE = r"software|front[\s-]?end|back[\s-]?end|full[\s-]?stack|web (developer|designer|engineer)|developer|react|javascript|python|\bjava\b|ui\s?/?\s?ux|product designer"
FRONT = r"front[\s-]?end|react|javascript|web developer|ui\s?/?\s?ux"
JUNIOR = r"\bintern(ship)?\b|junior|\bjr\b|entry[\s-]?level|graduate|trainee|apprentice"
SENIOR = r"senior|\bsr\b|\blead\b|staff|principal|manager|head of|director|architect|\bII+\b|business develop|sales|marketing"
OPEN = r"nigeria|lagos|abuja|ibadan|africa|emea|worldwide|anywhere|global|^\s*(fully )?remote\s*$"

def classify(j):
    """Return the experience label, or None if the job should be skipped."""
    t = j["title"]
    if not t or not j["url"].startswith("http") or not re.search(ROLE, t, re.I) or re.search(SENIOR, t, re.I): return None
    if j["location"] and not re.search(OPEN, j["location"], re.I): return None
    if re.search(r"senior|manager|lead", j["level"], re.I) and not re.search(r"entry|junior", j["level"], re.I): return None
    if re.search(JUNIOR, t + " " + j["level"], re.I): return "Entry-level / intern"
    years = re.search(r"\b([3-9]|1\d)\s*\+?\s*(-\s*\d+\s*)?years", j["desc"], re.I)
    if re.search(FRONT, t, re.I) and not years: return "Not stated (check requirements)"
    return None

def keys(j):
    norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    h = lambda s: hashlib.sha1(s.encode()).hexdigest()[:16]
    return [h(j["url"].split("?")[0] if "?utm" in j["url"] else j["url"]), h(norm(j["company"]) + "|" + norm(j["title"]))]

def telegram(text):
    data = urllib.parse.urlencode({"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text,
                                   "disable_web_page_preview": "true"}).encode()
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage"
    urllib.request.urlopen(url, data=data, timeout=30).read()
    time.sleep(1.5)

def message(j, label, source, now):
    posted = j["posted"].astimezone(WAT).strftime("%d %b %Y") if j["posted"] else "Not stated"
    return (f"{j['title']}\nCompany: {j['company'] or 'Not stated'}\nLocation: {j['location'] or 'Not stated'}\n"
            f"Level: {label}\nPosted: {posted}\nFound: {now.astimezone(WAT):%d %b %Y %H:%M} WAT\n"
            f"Source: {source}\nApply: {j['url']}")

def main(mode="run", path="state.json"):
    now = datetime.now(timezone.utc)
    if mode == "test": return telegram("Job bot test: Telegram connection works.")
    try:
        with open(path) as f: state = json.load(f)
    except FileNotFoundError: state = {"seen": {}, "last": {}}
    report, found, ok, tried = [], [], 0, 0
    for name, (fetch, gap) in SOURCES.items():
        if mode == "run" and now.timestamp() - state["last"].get(name, 0) < gap * 60 - 120: continue
        tried += 1
        state["last"][name] = now.timestamp()
        try:
            jobs = fetch()
            matches = [(j, c, name) for j in jobs if (c := classify(j))
                       and (not j["posted"] or now - j["posted"] <= timedelta(days=MAX_AGE_DAYS))]
            found += matches; ok += bool(jobs)
            report.append(f"{'OK' if jobs else 'EMPTY'} {name}: {len(jobs)} fetched, {len(matches)} match")
        except Exception as e:
            report.append(f"FAIL {name}: {type(e).__name__} {str(e)[:80]}")
    print("\n".join(report))
    if mode == "check": return telegram("Source check\n" + "\n".join(report))
    found.sort(key=lambda m: (m[0]["location"] != "" , m[0]["posted"] or now), reverse=True)
    sent = 0
    try:
        for j, label, source in found:
            k = keys(j)
            if sent >= MAX_PER_RUN or any(x in state["seen"] for x in k): continue
            telegram(message(j, label, source, now))
            for x in k: state["seen"][x] = now.date().isoformat()
            sent += 1
    finally:
        cutoff = (now - timedelta(days=90)).date().isoformat()
        state["seen"] = {k: v for k, v in state["seen"].items() if v >= cutoff}
        with open(path, "w") as f: json.dump(state, f)
    print(f"Sent {sent}")
    if tried and not ok: sys.exit("Every source failed or was empty")

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "run")
