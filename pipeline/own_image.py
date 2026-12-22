"""Article images from the site's own library, no outside service.

choose() returns an unused photo from data/image_library.json when one clearly fits the
article, otherwise a graphic drawn in the site's color.
"""
import hashlib, io, json, math, os, random, re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEROES = "/img/heroes/"
_STOP = set("a an and are at be best by can do does for from guide how i in is it know much my need of on or should "
            "the to vs what when which why will with without you your about after before cost costs explained really "
            "right get have this that photo image picture person people man woman close up background".split())

# a photo of the wrong animal is worse than no photo
_EXACT = set("cat kitten dog puppy rabbit hamster bird fish horse turtle lizard guinea ferret chicken chick hen rooster duck goat".split())


def _words(text):
    out = set()
    for w in re.findall(r"[a-z]+", str(text).lower()):
        if len(w) < 3 or w in _STOP:
            continue
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return out


def _load():
    p = ROOT / "data" / "image_library.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def used_images():
    used = set()
    for p in (ROOT / "content").rglob("*.md"):
        text = p.read_text(encoding="utf-8", errors="replace")
        if not re.search(r"^draft:\s*true", text[:3000], re.M):
            used.update(re.findall(r"/img/heroes/([\w.-]+)", text))
    return used


def pick(query, title, used):
    lib = [e for e in _load() if e.get("alt") and e["file"] not in used and (ROOT / "static/img/heroes" / e["file"]).exists()]
    if not lib:
        return None
    docs = [(e, _words(e.get("alt", "") + " " + " ".join(e.get("tags", []))), _words(" ".join(e.get("topics", [])))) for e in lib]
    n = len(docs)
    df = {}
    for _, a, b in docs:
        for w in a | b:
            df[w] = df.get(w, 0) + 1
    idf = lambda w: math.log(1 + n / (1 + df.get(w, 0)))
    q, t = _words(query), _words(title)
    if not q:
        return None
    total = sum(idf(w) for w in q)
    best = None
    for e, seen, topic in docs:
        fit = sum(idf(w) * (1 if w in seen else 0.8 if w in topic else 0) for w in q) / total
        hits = len(q & (seen | topic))
        if fit < 0.5 or hits < min(2, len(q)) or (q & _EXACT) - (seen or topic):
            continue
        score = fit + 0.05 * sum(idf(w) for w in t & (seen | topic))
        if best is None or score > best[0]:
            best = (score, e)
    return best[1] if best else None


def _color():
    cfg = (ROOT / "config.toml").read_text(encoding="utf-8", errors="replace")
    m = re.search(r'primary_color\s*=\s*"#([0-9a-fA-F]{6})"', cfg)
    h = m.group(1) if m else "1e3a8a"
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def draw(title):
    """Text-free graphic, centered so it survives wide, square and tall crops."""
    from PIL import Image, ImageDraw
    S, W, H = 2, 1200, 675
    base = _color()
    mix = lambda c, d, k: tuple(int(c[i] * (1 - k) + d[i] * k) for i in range(3))
    dark, pale = mix(base, (8, 12, 20), 0.55), mix(base, (255, 255, 255), 0.82)
    rnd = random.Random(int(hashlib.md5(title.encode()).hexdigest(), 16))
    im = Image.new("RGB", (W * S, H * S), pale)
    d = ImageDraw.Draw(im)
    sx, sy, r = W * S * rnd.uniform(0.42, 0.58), H * S * rnd.uniform(0.3, 0.42), H * S * rnd.uniform(0.15, 0.2)
    for k in (2.1, 1.55, 1):
        d.ellipse((sx - r * k, sy - r * k, sx + r * k, sy + r * k), fill=mix(pale, base, {2.1: 0.1, 1.55: 0.22, 1: 0.6}[k]))
    for n in range(5):
        top, amp = H * S * (0.48 + n * 0.115), H * S * rnd.uniform(0.03, 0.07)
        f1, f2, p1, p2 = rnd.uniform(0.8, 1.6), rnd.uniform(2.2, 3.4), rnd.uniform(0, 6.3), rnd.uniform(0, 6.3)
        pts = [(x, top + amp * math.sin(f1 * math.tau * x / (W * S) + p1) + amp * 0.4 * math.sin(f2 * math.tau * x / (W * S) + p2))
               for x in range(0, W * S + 8, 8)]
        d.polygon(pts + [(W * S, H * S), (0, H * S)], fill=mix(mix(pale, base, 0.45), dark, n / 4))
    im = im.resize((W, H), Image.LANCZOS)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=86, optimize=True, progressive=True)
    return b.getvalue()


def choose(query, title, used, slug=""):
    """Returns {"url", "alt", "bytes"}; bytes is set only for a new graphic that still has to be saved."""
    e = pick(query, title, used)
    if e:
        used.add(e["file"])
        return {"url": HEROES + e["file"], "alt": e.get("alt", ""), "bytes": None}
    name = "g-" + (re.sub(r"[^a-z0-9]+", "-", (slug or title).lower()).strip("-")[:70]) + ".jpg"
    used.add(name)
    return {"url": HEROES + name, "alt": "", "bytes": draw(title)}
