import json
import re
import time

import anthropic
import requests

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
SEARCH_MODEL = "claude-sonnet-5-5"
FAST_MODEL = "claude-haiku-5-5"
_STOP = set("the and for with from that this your their guide guidance about into over under page official national american association institute center centre department federal state services resource resources".split())


def _client(api_key):
    return anthropic.Anthropic(api_key=api_key, max_retries=4)


def _json(text):
    try:
        return json.loads(text[text.index("{"):text.rindex("}") + 1])
    except Exception:
        return None


def _sources_span(content):
    m = re.search(r"(?im)^## Sources[ \t]*\n", content)
    if not m:
        return None
    pos = end = m.end()
    for line in content[m.end():].splitlines(keepends=True):
        s = line.strip()
        if not s or s.startswith("- ") or (line[:1] in (" ", "\t") and end > m.end()) or (end == m.end() and s.endswith(":") and len(s) < 80):
            pos += len(line)
            if s:
                end = pos
            continue
        break
    return m.start(), m.end(), end


def _words(s):
    return {w for w in re.findall(r"[a-z][a-z0-9]{3,}", s.lower()) if w not in _STOP}


def _page_ok(url, label, trusted):
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}, timeout=20, allow_redirects=True)
    except Exception:
        return trusted
    if r.status_code in (401, 403, 429, 503):
        return trusted
    if r.status_code >= 400:
        return False
    if trusted:
        return True
    head = r.text[:60000].lower()
    t = re.search(r"<title[^>]*>(.*?)</title>", head, re.S)
    hay = (t.group(1) if t else "") + " " + re.sub(r"<[^>]+>", " ", head)[:20000]
    want = _words(label)
    return bool(want) and len([w for w in want if w in hay]) >= max(1, min(2, len(want)))


_CLASSIFY = """These are entries from the "Sources" list of an article titled "{title}". For each entry:

kind:
- "vague": not a findable source. Generic pointers like "your local building department", "manufacturer data sheets for your product", "your insurance policy", "local extension office", "forum threads", "industry data".
- "specific": a named report, handbook, standard, study, law, publication, or a specific page.
- "general": an organization or agency as a whole, or its guidance on a topic.

url: ONLY if you are certain of the exact URL of this source (official site, publisher, government page, DOI, PubMed). For "general" entries the organization's relevant official page is fine. Otherwise "". Never construct or guess a path.
label: the real name of the source, short (title or organization). Keep the entry's own wording if it is already right.

Entries:
{items}

Return only JSON: {{"items": [{{"i": <n>, "kind": "...", "url": "...", "label": "..."}}]}}"""

_SEARCH = """Find the real web page for each source entry below, from the "Sources" list of an article titled "{title}". Use web search, one search per entry.

found = true only if you located the real source the entry describes: the same organization AND the same work or page. For guidance from an organization (a guide, factsheet, handbook, standard), the same organization's real page on that topic counts. If the organization is real but the specific report, survey or statistic described does not appear to exist, found = false.
url: copied exactly from your search results; prefer the organization's own site over news or directories.
label: the real title or organization name, short.

Entries:
{items}

Return only JSON: {{"items": [{{"i": <n>, "found": true, "url": "...", "label": "..."}}]}}"""


def _search(cl, title, todo, log):
    msgs = [{"role": "user", "content": _SEARCH.format(title=title, items="\n".join(f"[{i}] {t}" for i, t in todo))}]
    urls, m = set(), None
    for _ in range(5):
        m = cl.messages.create(model=SEARCH_MODEL, max_tokens=6000, thinking={"type": "between_tools"}, output_config={"effort": "low"},
                               messages=msgs, tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": len(todo) + 1}])
        for b in m.content:
            if b.type == "web_search_tool_result" and isinstance(b.content, list):
                urls |= {r.url.rstrip("/") for r in b.content if getattr(r, "url", None)}
        if m.stop_reason != "pause_turn":
            break
        msgs = msgs + [{"role": "assistant", "content": m.content}]
    res = _json("".join(b.text for b in m.content if b.type == "text")) or {}
    out = {}
    for r in res.get("items", []):
        u = (r.get("url") or "").strip()
        if r.get("found") and u and u.rstrip("/") in urls:
            out[r.get("i")] = (u, r.get("label") or "")
    log(f"    Sources search: {len(todo)} entries, {len(out)} found in results")
    return out


def link_sources(content, title, api_key, log=print):
    """Turn name-only Sources entries into verified links; drop entries that are vague or can't be found."""
    span = _sources_span(content)
    if not span:
        return content
    start, body_start, end = span
    lines = content[body_start:end].splitlines()
    junk = lambda l: "pexels.com" in l or l.count("[") != l.count("]") or len(l.strip()) < 12
    items = [(n, l) for n, l in enumerate(lines) if l.strip().startswith("- ")]
    todo = [(n, l.strip()[2:]) for n, l in items if not re.search(r"\]\(https?://", l) and not junk(l)]
    drop = {n for n, l in items if junk(l)}
    if not todo and not drop:
        return content
    linked, vague = {}, 0
    if todo:
        cl = _client(api_key)
        m = cl.messages.create(model=FAST_MODEL, max_tokens=4000, output_config={"effort": "low"},
                               messages=[{"role": "user", "content": _CLASSIFY.format(title=title, items="\n".join(f"[{n}] {t}" for n, t in todo))}])
        got = {r.get("i"): r for r in (_json("".join(b.text for b in m.content if b.type == "text")) or {}).get("items", [])}
        if not got:
            return content
        need = []
        for n, t in todo:
            g = got.get(n, {})
            if g.get("kind") == "vague":
                continue
            u = (g.get("url") or "").strip()
            if u.startswith("http") and _page_ok(u, g.get("label") or t, False):
                linked[n] = (u, g.get("label") or "")
            else:
                need.append((n, t))
        for _ in range(2):
            need = [(n, t) for n, t in need if n not in linked]
            if not need:
                break
            for n, (u, lab) in _search(cl, title, need, log).items():
                if _page_ok(u, lab, True):
                    linked[n] = (u, lab)
        vague = sum(1 for n, _ in todo if got.get(n, {}).get("kind") == "vague")
    keep = []
    todo_ids = {n for n, _ in todo}
    for n, l in enumerate(lines):
        if n in drop:
            continue
        if n not in todo_ids:
            keep.append(l)
            continue
        if n not in linked:
            continue
        u, lab = linked[n]
        raw = l.strip()[2:]
        mm = re.match(r"\[?([^\]:]+?)\]?\s*[:\u2013-]\s+(.*)", raw)
        name, desc = (mm.group(1), mm.group(2)) if mm else (raw, "")
        lab = re.sub(r"[\[\]]", "", lab or name).strip()
        keep.append(f"- [{lab}]({u})" + (f": {desc.strip()}" if desc.strip() else ""))
    remaining = [l for l in keep if l.strip().startswith("- ")]
    log(f"    Sources: {len(todo)} unlinked, {len(linked)} linked, {vague} vague, {len(todo) - len(linked) - vague} not found, {len(drop)} junk")
    if not remaining:
        return content[:start].rstrip("\n") + "\n\n" + content[end:].lstrip("\n")
    return content[:body_start] + "\n" + "\n".join(l for l in keep if l.strip()) + "\n" + content[end:]
