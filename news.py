#!/usr/bin/env python3
"""AI news catalog: SQLite store, feed gathering, and CLI used by the daily run.

Commands:
  init                      create/upgrade the database and load sources.json
  gather [--days N]         start a run, fetch feeds, store candidates; prints run id + candidates file
  context                   JSON summary of the preference catalog for the editor (Claude)
  add RUN_ID PICKS.json     insert picked stories (dedupes), link candidates, add proposed sources
  profile-set [--by WHO]    store a new taste-profile version from stdin
  finish RUN_ID [NOTES]     close a run
  stats                     source performance + prediction calibration
  images [--all]            backfill card images (share image / lead image)
  hosts                     JSON list of feed hosts (for a sandbox network allowlist)
"""
import email.utils
import html
import json
import re
import sqlite3
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DB_PATH = DATA / "news.db"
UA = "Mozilla/5.0 (Macintosh; personal-ai-news-reader) AppleWebKit/537.36"
PER_SOURCE_CAP = 15

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY, started_at TEXT, finished_at TEXT,
  n_candidates INTEGER DEFAULT 0, n_added INTEGER DEFAULT 0, notes TEXT);
CREATE TABLE IF NOT EXISTS sources(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE, kind TEXT, url TEXT, category TEXT,
  status TEXT DEFAULT 'trial',          -- trial | active | dropped
  origin TEXT DEFAULT 'seed',           -- seed | discovered | user
  why TEXT, added_at TEXT, last_ok_at TEXT, last_error TEXT);
CREATE TABLE IF NOT EXISTS candidates(
  id INTEGER PRIMARY KEY, run_id INTEGER, source TEXT, title TEXT, url TEXT,
  norm_url TEXT, published TEXT, summary TEXT, story_id INTEGER, image TEXT);
CREATE INDEX IF NOT EXISTS cand_run ON candidates(run_id);
CREATE TABLE IF NOT EXISTS stories(
  id INTEGER PRIMARY KEY, run_id INTEGER, rank INTEGER,
  headline TEXT, description TEXT, url TEXT, norm_url TEXT UNIQUE,
  source TEXT, also_covered_by TEXT, topic TEXT,
  pick_type TEXT CHECK(pick_type IN ('fit','long_shot')),
  confidence REAL, rationale TEXT, is_major_release INTEGER DEFAULT 0,
  published TEXT, created_at TEXT, image_url TEXT);
CREATE TABLE IF NOT EXISTS swipes(
  story_id INTEGER PRIMARY KEY REFERENCES stories(id),
  -- 'skip' = dismissed without rating: neutral, never used as a preference signal
  direction TEXT CHECK(direction IN ('right','left','skip')), reason TEXT, swiped_at TEXT);
CREATE TABLE IF NOT EXISTS profile(
  id INTEGER PRIMARY KEY, created_at TEXT, author TEXT, text TEXT, swipes_seen INTEGER);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db():
    DATA.mkdir(exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    migrate(con)
    return con


def migrate(con):
    for table, col in (("stories", "image_url"), ("candidates", "image")):
        if col not in [r[1] for r in con.execute("PRAGMA table_info(%s)" % table)]:
            con.execute("ALTER TABLE %s ADD COLUMN %s TEXT" % (table, col))
    sql = con.execute("SELECT sql FROM sqlite_master WHERE name='swipes'").fetchone()[0]
    if "'skip'" not in sql:  # v1 schema only allowed right/left
        con.executescript("""
          ALTER TABLE swipes RENAME TO swipes_v1;
          CREATE TABLE swipes(story_id INTEGER PRIMARY KEY REFERENCES stories(id),
            direction TEXT CHECK(direction IN ('right','left','skip')), reason TEXT, swiped_at TEXT);
          INSERT INTO swipes SELECT * FROM swipes_v1;
          DROP TABLE swipes_v1;""")


# ---------- normalization / dedupe ----------

TRACKING = re.compile(r"^(utm_|ref$|ref_|source$|mc_|fbclid|gclid|s$|sk$|r$)")


def norm_url(url):
    try:
        p = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return url.strip().lower()
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not TRACKING.match(k)]
    path = p.path.rstrip("/") or "/"
    return host + path + ("?" + urllib.parse.urlencode(sorted(q)) if q else "")


STOP = set("a an the and or of to in on for with by from at is are was be as new its it this that how why what you your we our".split())


def tokens(text):
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in STOP and len(w) > 1}


def similar(a, b, threshold=0.6):
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= threshold


def clean(text, limit=300):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


# ---------- feeds ----------

def fetch(url, timeout=25):
    # curl (bundled with macOS) is more reliable than urllib behind proxies, follows 30x
    # including 308, and uses the system trust store.
    r = subprocess.run(["curl", "-sSL", "--compressed", "--fail", "--retry", "2", "--max-time", str(timeout),
                        "-A", UA, url], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("curl exit %d: %s" % (r.returncode, r.stderr.decode(errors="replace").strip()[:200]))
    return r.stdout


def parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        d = None
    if d is None:
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


def local(tag):
    return tag.rsplit("}", 1)[-1]


IMG_TAG = re.compile(r'<img[^>]+src=["\']([^"\']+)', re.I)


def parse_feed(raw, summary_limit=300):
    """Parse RSS 2.0 / RSS 1.0 / Atom into [{title,url,published,summary}]."""
    root = ET.fromstring(raw)
    items = []
    for el in root.iter():
        if local(el.tag) not in ("item", "entry"):
            continue
        f = {"title": "", "url": "", "published": None, "summary": "", "image": None}
        for c in el:
            t = local(c.tag)
            if not f["image"]:
                if t in ("content", "thumbnail") and c.get("url") and (c.get("medium") in (None, "image")) \
                        and (c.get("type") or "image/").startswith("image"):
                    f["image"] = c.get("url")
                elif t == "enclosure" and (c.get("type") or "").startswith("image") and c.get("url"):
                    f["image"] = c.get("url")
                elif t in ("description", "summary", "content", "encoded") and c.text:
                    m = IMG_TAG.search(c.text)
                    if m:
                        f["image"] = html.unescape(m.group(1))
            if t == "title":
                f["title"] = clean(c.text, 300)
            elif t == "link":
                href = c.get("href")
                if href and (c.get("rel") in (None, "alternate")):
                    f["url"] = f["url"] or href
                elif c.text and c.text.strip():
                    f["url"] = c.text.strip()
            elif t in ("pubDate", "published", "updated", "date") and not f["published"]:
                f["published"] = parse_date(c.text)
            elif t in ("description", "summary", "content", "encoded") and not f["summary"]:
                f["summary"] = clean(c.text, summary_limit)
        if f["title"] and f["url"]:
            items.append(f)
    return items


def parse_hf_papers(raw):
    items = []
    for p in json.loads(raw):
        paper = p.get("paper", {})
        items.append({
            "title": clean(paper.get("title") or p.get("title"), 300),
            "url": "https://huggingface.co/papers/" + str(paper.get("id", "")),
            "published": parse_date(p.get("publishedAt") or paper.get("publishedAt")),
            "summary": "upvotes=%s. %s" % (paper.get("upvotes", 0), clean(paper.get("summary"), 250)),
            "_score": paper.get("upvotes", 0),
        })
    items.sort(key=lambda x: -x["_score"])
    return items


def fetch_source(src, since):
    try:
        raw = fetch(src["url"])
        # Newsletter issues bundle many stories; keep more text so the editor can see overlap.
        limit = 1500 if src["category"] == "newsletter" else 300
        items = parse_hf_papers(raw) if src["kind"] == "hf_papers" else parse_feed(raw, limit)
    except Exception as e:  # noqa: BLE001 - any feed failure is recorded, not fatal
        return src["name"], None, "%s: %s" % (type(e).__name__, str(e)[:200])
    fresh = [i for i in items if i["published"] is None or i["published"] >= since]
    return src["name"], fresh[:PER_SOURCE_CAP], None


def load_sources(con):
    seed = json.loads((ROOT / "sources.json").read_text())
    for s in seed:
        con.execute(
            "INSERT OR IGNORE INTO sources(name,kind,url,category,status,origin,why,added_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (s["name"], s.get("kind", "rss"), s["url"], s.get("category", "general"),
             s.get("status", "trial"), "seed", s.get("why", ""), now()))
    con.commit()


def cmd_init(_args):
    con = db()
    load_sources(con)
    n = con.execute("SELECT count(*) FROM sources").fetchone()[0]
    print("db ready at %s (%d sources)" % (DB_PATH, n))


def cmd_gather(args):
    days = 3
    if "--days" in args:
        days = int(args[args.index("--days") + 1])
    con = db()
    load_sources(con)
    last = con.execute("SELECT max(started_at) FROM runs WHERE finished_at IS NOT NULL").fetchone()[0]
    since = datetime.now(timezone.utc) - timedelta(days=days)
    if last and "--days" not in args:
        since = max(since, datetime.fromisoformat(last) - timedelta(hours=12))
    run_id = con.execute("INSERT INTO runs(started_at) VALUES(?)", (now(),)).lastrowid
    srcs = [dict(r) for r in con.execute(
        "SELECT * FROM sources WHERE status != 'dropped' AND kind IN ('rss','hf_papers')")]
    known = {r[0] for r in con.execute("SELECT norm_url FROM stories")}
    recent_heads = [r[0] for r in con.execute(
        "SELECT headline FROM stories WHERE created_at >= ?",
        ((datetime.now(timezone.utc) - timedelta(days=21)).isoformat(),))]
    out, health = [], []
    with ThreadPoolExecutor(max_workers=12) as ex:
        results = list(ex.map(lambda s: fetch_source(s, since), srcs))
    seen = set()
    for name, items, err in results:
        if err:
            con.execute("UPDATE sources SET last_error=? WHERE name=?", (err, name))
            health.append({"source": name, "error": err})
            continue
        con.execute("UPDATE sources SET last_ok_at=?, last_error=NULL WHERE name=?", (now(), name))
        health.append({"source": name, "items": len(items)})
        for it in items:
            nu = norm_url(it["url"])
            if nu in known or (nu, name) in seen:
                continue
            seen.add((nu, name))
            pub = it["published"].isoformat() if it["published"] else None
            cid = con.execute(
                "INSERT INTO candidates(run_id,source,title,url,norm_url,published,summary,image) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (run_id, name, it["title"], it["url"], nu, pub, it["summary"], it.get("image"))).lastrowid
            out.append({"id": cid, "source": name, "title": it["title"], "url": it["url"],
                        "published": pub[:10] if pub else None, "summary": it["summary"],
                        "maybe_seen_before": any(similar(it["title"], h) for h in recent_heads)})
    con.execute("UPDATE runs SET n_candidates=? WHERE id=?", (len(out), run_id))
    con.commit()
    # Group candidates whose titles look alike so the editor sees overlap across newsletters.
    group = {}
    for i, c in enumerate(out):
        for prev in out[:i]:
            if norm_url(prev["url"]) == norm_url(c["url"]) or similar(prev["title"], c["title"], 0.5):
                group[c["id"]] = group.get(prev["id"], prev["id"])
                break
    for c in out:
        c["dup_group"] = group.get(c["id"], c["id"])
    path = DATA / ("run-%d-candidates.json" % run_id)
    path.write_text(json.dumps({"run_id": run_id, "since": since.isoformat(), "source_health": health,
                                "candidates": out}, indent=1))
    ok = sum(1 for h in health if "items" in h)
    print(json.dumps({"run_id": run_id, "candidates": len(out), "candidates_file": str(path),
                      "sources_ok": ok, "sources_failed": len(health) - ok}))


# ---------- catalog / context ----------

def source_stats(con):
    rows = con.execute("""
      WITH cand AS (
        SELECT source, count(*) n_cand, count(story_id) n_used,
               count(DISTINCT run_id) n_runs FROM candidates GROUP BY source),
      sole AS (
        SELECT c.source, count(*) n_sole FROM candidates c
        WHERE c.story_id IS NOT NULL AND NOT EXISTS (
          SELECT 1 FROM candidates c2 WHERE c2.story_id=c.story_id AND c2.source != c.source)
        GROUP BY c.source),
      sw AS (
        SELECT s.source, sum(w.direction='right') rights, sum(w.direction='left') lefts
        FROM stories s JOIN swipes w ON w.story_id=s.id GROUP BY s.source)
      SELECT src.name, src.category, src.status, src.origin, src.last_error,
        coalesce(cand.n_cand,0) candidates, coalesce(cand.n_used,0) used,
        coalesce(sole.n_sole,0) sole_source, coalesce(sw.rights,0) rights, coalesce(sw.lefts,0) lefts
      FROM sources src LEFT JOIN cand ON cand.source=src.name
      LEFT JOIN sole ON sole.source=src.name LEFT JOIN sw ON sw.source=src.name
      UNION ALL
      SELECT sw.source, 'web', 'n/a', 'web_search', NULL, 0, 0, 0, sw.rights, sw.lefts
      FROM sw WHERE sw.source NOT IN (SELECT name FROM sources)
      ORDER BY used DESC, candidates DESC""").fetchall()
    return [dict(r) for r in rows]


def calibration(con):
    rows = con.execute("""
      SELECT s.pick_type, count(*) n, sum(w.direction='right') rights, avg(s.confidence) avg_conf
      FROM stories s JOIN swipes w ON w.story_id=s.id WHERE w.direction != 'skip'
      GROUP BY s.pick_type""").fetchall()
    out = {r["pick_type"]: {"swiped": r["n"], "rights": r["rights"],
                            "hit_rate": round(r["rights"] / r["n"], 2) if r["n"] else None,
                            "avg_predicted": round(r["avg_conf"] or 0, 2)} for r in rows}
    # Skips are reported for information only; they are not part of the hit rate.
    for r in con.execute("""SELECT s.pick_type, count(*) n FROM stories s JOIN swipes w ON w.story_id=s.id
                            WHERE w.direction='skip' GROUP BY s.pick_type"""):
        out.setdefault(r["pick_type"], {"swiped": 0, "rights": 0, "hit_rate": None, "avg_predicted": None})
        out[r["pick_type"]]["skipped"] = r["n"]
    buckets = con.execute("""
      SELECT CAST(min(s.confidence*5, 4) AS INT) b, count(*) n, sum(w.direction='right') rights
      FROM stories s JOIN swipes w ON w.story_id=s.id
      WHERE s.confidence IS NOT NULL AND w.direction != 'skip' GROUP BY b ORDER BY b""")
    out["by_confidence"] = [{"range": "%.1f-%.1f" % (r["b"] / 5, (r["b"] + 1) / 5), "swiped": r["n"],
                             "hit_rate": round(r["rights"] / r["n"], 2)} for r in buckets]
    return out


def context(con):
    prof = con.execute("SELECT * FROM profile ORDER BY id DESC LIMIT 1").fetchone()
    swipes = con.execute("""
      SELECT s.headline, s.topic, s.source, s.pick_type, s.confidence, w.direction, w.reason, w.swiped_at
      FROM swipes w JOIN stories s ON s.id=w.story_id WHERE w.direction != 'skip'
      ORDER BY w.swiped_at DESC LIMIT 80""").fetchall()
    total = con.execute("SELECT count(*) FROM swipes WHERE direction != 'skip'").fetchone()[0]
    skipped = con.execute("SELECT count(*) FROM swipes WHERE direction = 'skip'").fetchone()[0]
    since_profile = total - (prof["swipes_seen"] if prof else 0)
    unswiped = con.execute(
        "SELECT count(*) FROM stories WHERE id NOT IN (SELECT story_id FROM swipes)").fetchone()[0]
    recent = con.execute("""SELECT headline, url FROM stories WHERE created_at >= ?
                            ORDER BY id DESC""",
                         ((datetime.now(timezone.utc) - timedelta(days=30)).isoformat(),)).fetchall()
    topics = con.execute("""
      SELECT s.topic, sum(w.direction='right') rights, sum(w.direction='left') lefts
      FROM stories s JOIN swipes w ON w.story_id=s.id GROUP BY s.topic ORDER BY rights DESC""").fetchall()
    return {
        "profile": dict(prof) if prof else None,
        "total_swipes": total,
        "skipped_without_rating": skipped,
        "skip_note": "Skips are cards the reader dismissed without rating. They are neutral: never treat them "
                     "as likes or dislikes, and leave them out of the profile, calibration and source curation.",
        "swipes_since_profile_update": since_profile,
        "unswiped_backlog": unswiped,
        "recent_swipes": [dict(r) for r in swipes],
        "topic_stats": [dict(r) for r in topics],
        "calibration": calibration(con),
        "source_stats": source_stats(con),
        "recent_headlines_30d": [dict(r) for r in recent],
    }


def cmd_context(_args):
    print(json.dumps(context(db()), indent=1, default=str))


def cmd_add(args):
    run_id, path = int(args[0]), args[1]
    picks = json.loads(Path(path).read_text())
    con = db()
    recent = [(r["id"], r["headline"]) for r in con.execute(
        "SELECT id, headline FROM stories WHERE created_at >= ?",
        ((datetime.now(timezone.utc) - timedelta(days=21)).isoformat(),))]
    added, skipped = 0, []
    for rank, p in enumerate(picks.get("stories", []), 1):
        nu = norm_url(p["url"])
        dup = con.execute("SELECT id FROM stories WHERE norm_url=?", (nu,)).fetchone()
        if not dup:
            dup = next((sid for sid, h in recent if similar(h, p["headline"])), None)
        if dup:
            skipped.append(p["headline"])
            continue
        if p.get("pick_type") not in ("fit", "long_shot"):
            raise SystemExit("pick_type must be fit or long_shot: %r" % p.get("headline"))
        sid = con.execute("""
          INSERT INTO stories(run_id,rank,headline,description,url,norm_url,source,also_covered_by,topic,
            pick_type,confidence,rationale,is_major_release,published,created_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (run_id, rank, p["headline"], p["description"], p["url"], nu, p.get("source", "web"),
             json.dumps(p.get("also_covered_by", [])), p.get("topic", "other"), p["pick_type"],
             p.get("confidence"), p.get("rationale", ""), int(bool(p.get("is_major_release"))),
             p.get("published"), now())).lastrowid
        recent.append((sid, p["headline"]))
        ids = [int(i) for i in p.get("candidate_ids", [])]
        feed_imgs = [r[0] for r in con.execute(
            "SELECT image FROM candidates WHERE image IS NOT NULL AND id IN (%s)" % ",".join("?" * len(ids)), ids)] \
            if ids else []
        con.execute("UPDATE stories SET image_url=? WHERE id=?",
                    (p.get("image") or find_image(p["url"]) or (feed_imgs[0] if feed_imgs else None), sid))
        if ids:
            con.execute("UPDATE candidates SET story_id=? WHERE run_id=? AND id IN (%s)"
                        % ",".join("?" * len(ids)), [sid, run_id] + ids)
        added += 1
    new_src = 0
    for s in picks.get("new_sources", []):
        cur = con.execute("""INSERT OR IGNORE INTO sources(name,kind,url,category,status,origin,why,added_at)
                             VALUES(?,?,?,?,'trial','discovered',?,?)""",
                          (s["name"], s.get("kind", "rss"), s["url"], s.get("category", "general"),
                           s.get("why", ""), now()))
        new_src += cur.rowcount
    for name in picks.get("drop_sources", []):
        con.execute("UPDATE sources SET status='dropped' WHERE name=?", (name,))
    for name in picks.get("promote_sources", []):
        con.execute("UPDATE sources SET status='active' WHERE name=? AND status='trial'", (name,))
    con.execute("UPDATE runs SET n_added=n_added+? WHERE id=?", (added, run_id))
    con.commit()
    print(json.dumps({"added": added, "skipped_duplicates": skipped, "new_sources": new_src}))


META_IMG = [re.compile(p, re.I) for p in (
    r'<meta[^>]+(?:property|name)=["\'](?:og:image(?::secure_url)?|og:image:url)["\'][^>]*content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']og:image["\']',
    r'<meta[^>]+(?:property|name)=["\']twitter:image(?::src)?["\'][^>]*content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']twitter:image["\']',
    r'<link[^>]+rel=["\']image_src["\'][^>]*href=["\']([^"\']+)')]
SKIP_IMG = re.compile(r"logo|icon|avatar|sprite|pixel|badge|emoji|\.svg|gravatar|spinner|1x1", re.I)


def find_image(url):
    """Best-effort lead image for a page: share image first, else the first content-sized <img>."""
    try:
        page = fetch(url, timeout=12)[:600000].decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - a missing image is fine
        return None
    for rx in META_IMG:
        m = rx.search(page)
        if m:
            return urllib.parse.urljoin(url, html.unescape(m.group(1).strip()))
    body = page.split("<article", 1)[-1] if "<article" in page else page
    for m in re.finditer(r'<img[^>]+>', body, re.I):
        tag = m.group(0)
        src = re.search(r'(?:data-src|src)=["\']([^"\']+)', tag)
        width = re.search(r'width=["\']?(\d+)', tag)
        if src and not src.group(1).startswith("data:") and not SKIP_IMG.search(src.group(1)) \
                and not (width and int(width.group(1)) < 200):
            return urllib.parse.urljoin(url, html.unescape(src.group(1)))
    return None


def cmd_images(args):
    """Backfill missing card images (or all, with --all)."""
    con = db()
    where = "" if "--all" in args else "WHERE image_url IS NULL"
    rows = con.execute("SELECT id, url FROM stories %s" % where).fetchall()
    with ThreadPoolExecutor(max_workers=8) as ex:
        found = list(ex.map(lambda r: (r["id"], find_image(r["url"])), rows))
    for sid, img in found:
        if img:
            con.execute("UPDATE stories SET image_url=? WHERE id=?", (img, sid))
    con.commit()
    print(json.dumps({"checked": len(rows), "found": sum(1 for _, i in found if i)}))


def cmd_hosts(_args):
    """Hosts the gather step contacts, for a sandbox allowlist."""
    con = db()
    load_sources(con)
    hosts = sorted({urllib.parse.urlsplit(r[0]).netloc for r in
                    con.execute("SELECT url FROM sources WHERE status != 'dropped'")})
    print(json.dumps(hosts))


def cmd_profile_set(args):
    author = args[args.index("--by") + 1] if "--by" in args else "claude"
    text = sys.stdin.read().strip()
    if not text:
        raise SystemExit("empty profile")
    con = db()
    total = con.execute("SELECT count(*) FROM swipes WHERE direction != 'skip'").fetchone()[0]
    con.execute("INSERT INTO profile(created_at,author,text,swipes_seen) VALUES(?,?,?,?)",
                (now(), author, text, total))
    con.commit()
    print("profile saved (%d swipes seen)" % total)


def cmd_finish(args):
    con = db()
    con.execute("UPDATE runs SET finished_at=?, notes=? WHERE id=?",
                (now(), " ".join(args[1:]) or None, int(args[0])))
    con.commit()
    print("run %s finished" % args[0])


def cmd_stats(_args):
    con = db()
    print(json.dumps({"calibration": calibration(con), "sources": source_stats(con)}, indent=1))


COMMANDS = {"init": cmd_init, "gather": cmd_gather, "context": cmd_context, "add": cmd_add,
            "profile-set": cmd_profile_set, "finish": cmd_finish, "stats": cmd_stats,
            "images": cmd_images, "hosts": cmd_hosts}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(1)
    COMMANDS[sys.argv[1]](sys.argv[2:])
