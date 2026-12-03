#!/usr/bin/env python3
"""Reads the vinyl spreadsheet and builds data.js, art/ and audio/ for the app.

For every record:
  1. MusicBrainz  - finds the actual pressing and its track list by side (A1, A2, B1 ...)
  2. Deezer       - finds a 30-second preview for tracks of each side, keeps the two best known
  3. Cover Art Archive - the sleeve of that very pressing
Previews and covers are saved next to the app, so it works without the network.

    python3 tools/fetch.py            # everything from scratch
    python3 tools/fetch.py --missing  # only new rows and records still without clips
"""
import csv, io, json, re, subprocess, sys, time, unicodedata, urllib.parse
from pathlib import Path

# The spreadsheet link lives in tools/sheet.txt, which is not published with the site.
SHEET = (Path(__file__).resolve().parent / "sheet.txt").read_text().strip()
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data.js"
UA = "VinylShelf/1.0"
PER_SIDE = 2
EAST = ("amiga", "supraphon", "мелодия", "melodiya", "balkanton", "балкантон", "opus", "muza",
        "jugoton", "pronit", "eterna", "panton", "pepita", "electrecord")
GENERIC = ("greatesthits", "goldenhits", "puregold", "bestof", "piaf")


def get(url, ua=None):
    # system curl: python.org builds of Python often ship without root certificates
    cmd = ["curl", "-sSL", "--max-time", "40"] + (["-A", ua] if ua else []) + [url]
    return subprocess.run(cmd, check=True, capture_output=True).stdout.decode("utf-8", "replace")


def getjson(url, pause, ua=None):
    for attempt in range(6):
        try:
            data = json.loads(get(url, ua))
            if "error" not in data:           # both catalogues answer a quota hit with {"error": ...}
                time.sleep(pause)
                return data
        except Exception:
            pass
        time.sleep(3 * (attempt + 1))
    print("   gave up:", url[:90], file=sys.stderr)
    return {}


def download(url, path):
    path.parent.mkdir(exist_ok=True)     # always re-download: the track behind a file name can change between runs
    r = subprocess.run(["curl", "-sSLf", "--max-time", "60", "-A", UA, "-o", str(path), url])
    if r.returncode != 0 or not path.exists() or path.stat().st_size < 2000:
        path.unlink(missing_ok=True)
        return False
    return True


def norm(s):
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^0-9a-zа-яёіїєґ]", "", s)


def strip_parens(s):
    return re.sub(r"\s*[\(\[].*?[\)\]]", "", s or "").strip()


def artist_ok(wanted, got):
    w, g = norm(wanted), norm(got)
    if not w or not g:
        return False
    if w in g or g in w:
        return True
    parts = [norm(p) for p in re.split(r"\s*(?:&|/|,| and | und | a | feat\.? )\s*", wanted)]
    return any(p and len(p) > 3 and p in g for p in parts)


def title_ok(wanted, got):
    w, g = norm(strip_parens(wanted)), norm(strip_parens(got))
    if not w or not g:
        return False
    return w == g or (min(len(w), len(g)) >= 5 and (w in g or g in w))


# ───────── MusicBrainz: which pressing is it, and what is on each side ─────────
def mb_find(artist, album, year, various):
    parts = [album] + [p.strip() for p in re.split(r"\s+[/–—]\s+", album) if p.strip()]
    first_artist = re.split(r"\s*(?:&|/)\s*", artist)[0]
    generic = norm(album) == norm(artist) or any(norm(strip_parens(album)).startswith(g) for g in GENERIC)
    yr = int(year[:4]) if year[:4].isdigit() else None
    best, best_score = None, 0
    for part in dict.fromkeys(parts):
        q = 'release:"%s"' % part.replace('"', "")
        if not various:
            q += ' AND artist:"%s"' % first_artist.replace('"', "")
        d = getjson("https://musicbrainz.org/ws/2/release/?" + urllib.parse.urlencode(
            {"query": q, "fmt": "json", "limit": 100}), 1.1, UA)
        for r in d.get("releases", []):
            if not any(title_ok(p, r["title"]) for p in parts):
                continue
            credit = " ".join(a.get("name", "") for a in r.get("artist-credit", []))
            is_va = norm(credit) == "variousartists"
            if various != is_va or (not various and not artist_ok(artist, credit)):
                continue
            labels = " ".join((l.get("label") or {}).get("name", "") for l in r.get("label-info", [])).lower()
            east = any(e in labels for e in EAST)
            ry = int(r["date"][:4]) if (r.get("date") or "")[:4].isdigit() else None
            diff = abs(ry - yr) if ry and yr else None
            vinyl = any("vinyl" in (m.get("format") or "").lower() for m in r.get("media", []))
            whole = title_ok(album, r["title"])
            if not whole and not (diff is not None and diff <= 2):
                continue
            if generic and not (vinyl and (east or (diff is not None and diff <= 2))):
                continue
            score = (3 if vinyl else .5) + (3 if east else 0) + (0 if diff is None else 4 if diff == 0 else 3 if diff <= 1 else max(-3, -diff * .3))
            score += 1 if norm(strip_parens(album)) == norm(strip_parens(r["title"])) else 0
            if score > best_score:
                best, best_score = r, score
        if best:
            break
    if not best:
        return None
    rel = getjson(f"https://musicbrainz.org/ws/2/release/{best['id']}?inc=recordings+artist-credits+labels&fmt=json", 1.1, UA)
    return rel if rel.get("media") else None


def sides_of(rel):
    tracks = []
    for m in rel["media"]:
        for t in m.get("tracks", []):
            by = "".join(a.get("name", "") + a.get("joinphrase", "") for a in t.get("artist-credit", []))
            tracks.append((t.get("number", ""), t["title"], by))
    letters = [re.match(r"[A-Za-z]", n) for n, _, _ in tracks]
    if tracks and all(letters) and len({l.group().upper() for l in letters}) >= 2:
        order = list(dict.fromkeys(l.group().upper() for l in letters))
        pick = lambda L: [(t, b) for (n, t, b) in tracks if n[:1].upper() == L]
        return pick(order[0]), pick(order[1])
    first = [(t, b) for _, t, b in tracks[:len(rel["media"][0].get("tracks", [])) or len(tracks)]]
    half = (len(first) + 1) // 2
    return first[:half], first[half:]


# ───────── Deezer: a preview for a given track ─────────
def deezer(q, limit=8):
    return getjson("https://api.deezer.com/search?" + urllib.parse.urlencode({"q": q, "limit": limit}), .3).get("data", [])


def preview_for(artist, title):
    t0 = strip_parens(title) or title
    a0 = re.split(r"\s*(?:&|/|,| feat)", artist)[0]
    for q in (f'artist:"{a0}" track:"{t0}"', f"{a0} {t0}"):
        for t in deezer(q):
            if t.get("preview") and title_ok(t0, t["title"]) and artist_ok(artist, t["artist"]["name"]):
                return {"title": t0, "by": t["artist"]["name"], "src": t["preview"], "rank": t.get("rank", 0)}
    return None


def best_of_side(side, fallback_artist):
    found = []
    for pos, (title, by) in enumerate(side[:9]):
        p = preview_for(by if by and norm(by) != "variousartists" else fallback_artist, title)
        if p:
            p["pos"] = pos
            found.append(p)
    found = sorted(found, key=lambda p: -p["rank"])[:PER_SIDE]
    return sorted(found, key=lambda p: p["pos"])


def top_of(artist):
    a0 = re.split(r"\s*(?:&|/)\s*", artist)[0]
    out, seen = [], set()
    for t in sorted(deezer(f'artist:"{a0}"', 40), key=lambda t: -t.get("rank", 0)):
        k = norm(strip_parens(t["title"]))
        if not t.get("preview") or k in seen or not artist_ok(artist, t["artist"]["name"]):
            continue
        seen.add(k)
        out.append({"title": strip_parens(t["title"]) or t["title"], "by": t["artist"]["name"], "src": t["preview"]})
        if len(out) == PER_SIDE * 2:
            break
    return out


def itunes_top(artist):
    """Last resort: the iTunes catalogue, which knows some artists Deezer has no previews for."""
    a0 = re.split(r"\s*(?:&|/)\s*", artist)[0]
    for country in ("US", "GB", "DE"):
        res = getjson("https://itunes.apple.com/search?" + urllib.parse.urlencode(
            {"term": a0, "entity": "song", "limit": 40, "country": country}), 3.2).get("results", [])
        out, seen = [], set()
        for t in res:
            k = norm(strip_parens(t.get("trackName", "")))
            if not t.get("previewUrl") or k in seen or not artist_ok(artist, t.get("artistName", "")):
                continue
            seen.add(k)
            out.append({"title": strip_parens(t["trackName"]) or t["trackName"], "by": t["artistName"], "src": t["previewUrl"]})
            if len(out) == PER_SIDE * 2:
                return out
        if len(out) >= 2:
            return out
    return []


def load_old():
    if not OUT.exists():
        return {}
    txt = OUT.read_text(encoding="utf-8")
    return {r["n"]: r for r in json.loads(txt[txt.index("["):txt.rindex("]") + 1])}


def add_tracklists():
    """Fills in the full side-by-side track list for records already matched to a pressing."""
    recs = list(load_old().values())
    for r in recs:
        if r.get("real") and not r.get("list"):
            rel = mb_find(r["artist"], r["album"], r["year"], norm(r["artist"]) == "variousartists")
            if rel:
                sa, sb = sides_of(rel)
                r["list"] = {"A": [t for t, _ in sa], "B": [t for t, _ in sb]}
            print(r["n"], r["artist"][:24], len((r.get("list") or {}).get("A", [])), len((r.get("list") or {}).get("B", [])), flush=True)
    OUT.write_text("window.RECORDS = " + json.dumps(recs, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")


def main():
    if "--tracklists" in sys.argv:
        return add_tracklists()
    old = load_old()
    keep = "--missing" in sys.argv
    rows = list(csv.reader(io.StringIO(get(SHEET))))[1:]
    records = []
    for row in rows:
        row += [""] * 7
        if not row[1].strip().isdigit():
            continue
        num = int(row[1])
        artist_raw, album = row[2].strip(), row[3].strip()
        m = re.search(r"\((біла|чорна)\)", artist_raw)
        note = m.group(1) if m else ""
        artist = strip_parens(artist_raw) if m else artist_raw
        year = "" if row[4].strip() == "-" else row[4].strip()
        prev = old.get(num, {})
        if keep and prev.get("sides") and (prev["sides"]["A"] or prev["sides"]["B"]) \
                and prev["artist"] == artist and prev["album"] == album:
            records.append(prev)
            continue
        various = norm(artist) == "variousartists"

        A, B, real, press, cover_src, full = [], [], False, "", None, None
        rel = mb_find(artist, album, year, various)
        if rel:
            sa, sb = sides_of(rel)
            full = {"A": [t for t, _ in sa], "B": [t for t, _ in sb]}
            A, B = best_of_side(sa, artist), best_of_side(sb, artist)
            if len(A) + len(B) >= 2:
                real = True
                lab = ", ".join(dict.fromkeys((l.get("label") or {}).get("name", "") for l in rel.get("label-info", [])))
                press = " · ".join(x for x in (lab, (rel.get("date") or "")[:4]) if x)
                if (rel.get("cover-art-archive") or {}).get("front"):
                    cover_src = f"https://coverartarchive.org/release/{rel['id']}/front-500"
            else:
                A, B = [], []
        if not real:
            pool = [{"title": x["title"], "by": x.get("by", artist), "src": x["url"]}
                    for x in prev.get("moments", []) if str(x.get("url", "")).startswith("http")]
            if len(pool) < 2 and not various:
                pool = top_of(artist)
                if len(pool) < 2:
                    pool = itunes_top(artist) or pool
            half = (len(pool) + 1) // 2
            A, B = pool[:half], pool[half:]
        if not cover_src and prev.get("exact") and str(prev.get("cover", "")).startswith("http"):
            cover_src = prev["cover"]

        sides = {}
        for letter, side in (("A", A), ("B", B)):
            out = []
            for i, t in enumerate(side, 1):
                ext = ".m4a" if ".m4a" in t["src"] else ".mp3"
                rel_path = f"audio/{num}-{letter}{i}{ext}"
                if download(t["src"], ROOT / rel_path):
                    out.append({"title": t["title"], "by": t["by"], "url": rel_path})
            sides[letter] = out
        cover = None
        if cover_src and download(cover_src, ROOT / f"art/{num}.jpg"):
            cover = f"art/{num}.jpg"
        elif str(prev.get("cover", "")).startswith("art/") and (ROOT / prev["cover"]).exists():
            cover = prev["cover"]

        print(f"{num:>3} {artist[:24]:24} {album[:26]:26} "
              f"{'PRESSING' if real else 'artist  ' if A or B else '—       '} "
              f"A{len(sides['A'])} B{len(sides['B'])} {'cover' if cover else '     '} {press}", flush=True)
        records.append({"n": num, "artist": artist, "album": album, "year": year,
                        "country": row[5].strip(), "genre": re.sub(r"\s+", " ", row[6]).strip(),
                        "note": note, "cover": cover, "real": real, "press": press, "sides": sides,
                        "list": full if real else None})
    OUT.write_text("window.RECORDS = " + json.dumps(records, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")
    print("wrote", OUT, len(records))


if __name__ == "__main__":
    main()
