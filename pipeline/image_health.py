#!/usr/bin/env python3
"""Image self-heal: every live page that needs an image gets one stored on this site.

Fixes images that are empty, missing on disk, or loaded from another site. Uses own_image.py
only, so there is no key to expire. The workflow commits any changes.
"""
import re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import own_image

ROOT = own_image.ROOT
used = own_image.used_images()
checked = fixed = drawn = 0
for path in sorted((ROOT / "content").rglob("*.md")):
    raw = path.read_bytes().decode("utf-8")
    text = raw.replace("\r\n", "\n")
    if not text.startswith("---\n") or "\n---" not in text[4:]:
        continue
    fm = text[4:].split("\n---", 1)[0]
    if re.search(r"^draft:\s*true", fm, re.M):
        continue
    get = lambda k: (re.search(rf'^{k}:[ \t]*["\']?(.*?)["\']?[ \t]*$', fm, re.M) or [0, ""])[1]
    url = get("image")
    if "posts" not in path.parts and not url:
        continue
    checked += 1
    if url.startswith("/") and (ROOT / "static" / url.lstrip("/")).exists():
        continue
    title = get("title") or path.stem.replace("-", " ")
    img = own_image.choose(path.stem.replace("-", " "), title, used, slug=path.stem)
    if img["bytes"]:
        dest = ROOT / "static" / img["url"].lstrip("/")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(img["bytes"])
        drawn += 1
    line = f'image: "{img["url"]}"'
    new = re.sub(r"^image:.*$", lambda m: line, fm, count=1, flags=re.M) if re.search(r"^image:", fm, re.M) else fm + "\n" + line
    text = text.replace(fm, new, 1)
    text = re.sub(r"\n+\*Photo: \[[^\n]*via Pexels\*", "", text)
    path.write_bytes((text.replace("\n", "\r\n") if "\r\n" in raw else text).encode("utf-8"))
    fixed += 1
    print(f"  fixed {path.stem} -> {img['url']}")
print(f"\nImage health: checked {checked}, fixed {fixed}, of which drawn {drawn}")
