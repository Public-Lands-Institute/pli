#!/usr/bin/env python3
"""
reddit_comments.py: write a first-comment text file next to each JPEG exported
for Reddit. Posts nothing.

Each JPEG is matched to its site by camera filename (_DSF1611.jpg, and export
variants such as _DSF1611-2.jpg) against data/photos.json. The comment holds the
site name, state, managing agency, the site summary sentence, and the site page
link, and is saved as <jpeg name>.txt beside the JPEG.

Usage (from the pli folder):
  python3 tools/reddit_comments.py                  # ~/Desktop/Reddit
  python3 tools/reddit_comments.py <folder>         # another export folder
  python3 tools/reddit_comments.py --force          # overwrite existing .txt files
"""

import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from build import STATE_NAMES, SITE_URL, camera_filename  # noqa: E402

DEFAULT_DIR = Path.home() / 'Desktop' / 'Reddit'


def comment_text(site, agency):
    state = STATE_NAMES.get(site['state'], site['state'])
    head = f'{site["name"]}, {state}'
    if agency:
        head += f'. Managed by {agency}.'
    else:
        head += '.'
    lines = [head, '']
    summary = (site.get('summary') or '').strip()  # one sentence by house rule
    if summary:
        lines += [summary, '']
    lines.append(f'{SITE_URL}/sites/{site["slug"]}.html')
    return '\n'.join(lines) + '\n'


def main(argv):
    force = '--force' in argv
    args = [a for a in argv if not a.startswith('--')]
    folder = Path(args[0]).expanduser() if args else DEFAULT_DIR
    if not folder.is_dir():
        sys.exit(f'no such folder: {folder}')

    sites = {s['slug']: s for s in json.loads((ROOT / 'sites.json').read_text())}
    meta = json.loads((ROOT / 'sites_meta.json').read_text())
    photos = json.loads((ROOT / 'data' / 'photos.json').read_text())
    by_cam = defaultdict(list)  # camera filename stem -> [(slug, caption index)]
    for slug, entries in photos.items():
        for i, e in enumerate(entries):
            by_cam[Path(camera_filename(e)).stem.lower()].append((slug, i + 1))

    written, skipped, unmatched = 0, 0, []
    for jpg in sorted(folder.iterdir()):
        if jpg.suffix.lower() not in ('.jpg', '.jpeg'):
            continue
        stem = re.sub(r'-\d+$', '', jpg.stem).lower()  # _DSF1611-2 -> _dsf1611
        hits = by_cam.get(stem, [])
        if not hits:
            unmatched.append(jpg.name)
            continue
        out = jpg.with_suffix('.txt')
        if out.exists() and not force:
            skipped += 1
            continue
        texts = []
        for slug, _ in hits:
            site = sites[slug]
            texts.append(comment_text(site, meta.get(slug, {}).get('agency', '')))
        body = texts[0] if len(texts) == 1 else (
            'MORE THAN ONE SITE HAS THIS CAMERA FILENAME; keep the right one.\n\n' + '\n---\n\n'.join(texts))
        out.write_text(body)
        written += 1

    print(f'{folder}: {written} written, {skipped} already had a .txt (use --force to redo)')
    if unmatched:
        print(f'no PLI frame for {len(unmatched)}: {", ".join(unmatched)}')


if __name__ == '__main__':
    main(sys.argv[1:])
