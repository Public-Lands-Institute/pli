#!/usr/bin/env python3
"""
Public Lands Institute — build.py
Single-source-of-truth page builder.
Run from the root of the PLI site folder:
    python3 build.py                 # build everything, then validate
    python3 build.py archive mapjs   # build a subset
    python3 build.py --no-validate   # skip tools/validate_pli.py

Inputs:
  sites.json            location records (one object per site)
  sites_meta.json       agency / agency_type / nations / cultures
  data/photos.json      per-site image entries, keyed by slug
                        entry shape: f, d, thumb, large, t, r, x, c

Outputs:
  sites/<slug>.html     one page per site (record column + photo pane)
  archive.html          plain-text download index (all rows, per-site sections)
  photographs.html      visual feed grouped by site
  about.html            stats sentence only — the rest of the page is hand-maintained
  contribute.html          counts line only — the rest of the page is hand-maintained
  prospective.html      public Prospective Sites page (map + list), from the public
                        entries in submissions/suggestions.json
  data/suggestions-map.js  SUGGESTIONS geojson (public fields only), loaded by
                        index.html and prospective.html with a ?v= content hash
  use.html              site-wide reuse terms (counts line from site_counts())
  data/pli-sites.geojson, data/pli-sites.csv
                        open-data site index, CC0, same sources as the map
  sitemap.xml           lastmod = each source file's actual last-modified date
  data/nations.geojson  per-(site, nation or culture) points for the map's native
                        layer, derived from sites_meta.json on every mapjs build
  data/sites-map.js     SITES / NATIONS_GJ / PHOTOS / NATION_COLORS / NATION_LIST /
                        CULTURE_LIST / NATION_COUNTS,
                        loaded by index.html with a ?v= content-hash query string

glossary.html and index.html are hand-maintained (build.py only stamps the
sites-map.js version string into index.html).

Ends by running tools/validate_pli.py; exits nonzero if validation fails.
"""

import csv
import datetime
import hashlib
import io
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from urllib.parse import quote

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)


# Endonym/exonym label variants that name the SAME nation. Only true duplicates
# are merged here; distinct bands (the various Ute or Dakota divisions, Wea vs
# Miami, Sauk vs Meskwaki) are deliberately left separate.
NATION_CANON = {
    'Miami': 'Myaamia (Miami)',
    'Myaamia': 'Myaamia (Miami)',
    'Miami (Myaamia)': 'Myaamia (Miami)',
    'Odawa': 'Ottawa (Odawa)',
    'Odawa (Ottawa)': 'Ottawa (Odawa)',
    'Ojibwe (Chippewa)': 'Ojibwe',
    'Potawatomi (Bodéwadmi)': 'Potawatomi',
    'Wea (Waayaahtanwa)': 'Wea',
    'Lenape': 'Lenape (Delaware)',
    'Delaware': 'Lenape (Delaware)',
    'Delaware (Lenape)': 'Lenape (Delaware)',
    'Comanche (Nʉmʉnʉʉ)': 'Comanche',
    'Kiowa (Cáuigù)': 'Kiowa',
    'Osage (Wazhazhe)': 'Osage',
    'Ottawa': 'Ottawa (Odawa)',
    'Hopi (Hopisinom)': 'Hopi',
    'Yuchi (Tsoyaha)': 'Yuchi',
    'Wichita (Kitikiti’sh)': 'Wichita',
    'Ute Mountain Ute (Weeminuche)': 'Ute Mountain Ute',
}


# ── Native Land filter ────────────────────────────────────────────────────────
# Native Land's territory polygons are broad (the Kaskaskia polygon covers all
# of Ohio and Indiana), so a point-in-polygon match alone does not put a nation
# on the map. A nation from `nations_nld` is kept for a site only when the
# site's native_lands or displacement_tenure text names it, by the canonical
# label or a common alternate below. Nations in the curated `nations` list are
# always kept. The raw Native Land result stays in sites_meta.json
# (`nations_nld`), so this filter can be rerun or changed at any time.
# A second test, a Royce cession polygon containing the site and made by that
# nation, is not applied: the pipeline has no Royce cession geometry.
# Patterns are case-insensitive except inside (?-i:...); lookarounds keep place
# names (Little Miami River, Lake Erie, Ottawa County, Taum Sauk) from counting.
NATION_ALIASES = {
    'Kaskaskia': r'\bKaskaskias?\b(?!\s+River)',
    'Peoria': r'\bPeorias?\b(?!\s+(County|Lake))|Illinois Confederacy|Illiniwek|Inoka',
    'Shawnee': r'\bShawnees?\b|Shawanwaki|Šawanwaki|Shawandasse',
    'Myaamia (Miami)': r'Myaamia|(?<!Great )(?<!Little )\bMiamis?\b(?!\)?\s+(River|Valley|Canal|and Erie|County|University|Whitewater|Township|Bend|Fort|Purchase|Conservancy|Rapids))',
    'Osage': r'\bOsages?\b(?!\s+(orange|River|Plains|County|Cuestas|Reserve))|Wazhazhe',
    'Kickapoo': r'Kickapoo|Kiikaapoi|Kiiakapoi',
    'Oceti Sakowin (Sioux)': r'Oceti|Očhéthi|\bSioux\b(?!\s+River)|\bLakh?ota\b|(?<!North )(?<!South )\bDakotas?\b(?!\s+Territory)|\bNakota\b',
    'Cherokee': r'Cherokee|Tsalagi|Tsalaguwetiyi|Aniyvwiya',
    'Yuchi': r'Yuchi|Euchee|Tsoyaha',
    'Potawatomi': r'Potawatomi|Pottawatomi|Bod[ée]wadmi|Bodwéwadmi|Bodewadmi|Neshnab',
    'O-ga-xpa (Quapaw)': r'Quapaw(?!\s+Agency)|O-ga-xpa',
    'Cheyenne': r'Cheyenne(?!\s+River)|Tsitsistas',
    'Comanche': r'Comanche|Nʉmʉnʉʉ',
    'Ute (Núuchi-u / Núu-agha-tʉvʉ-pʉ̱)': r'\bUtes?\b|Núuchi|Núu-agha',
    'Meskwaki': r'Meskwaki|Mesquakie|Sau?k and Fox|Sac and Fox|Sauk, Fox',
    'Sauk': r'(?<!Taum )\bSauk\b|\bSac\b|Ozaakiiwaki',
    'Ofo': r'\bOfo\b|Mosopelea',
    'Miccosukee': r'Miccosukee|Mikasuki',
    'Kiowa': r'Kiowa|Cáuigù|Gáuigú',
    'Wyandot': r'Wyandott?e?s?\b(?!\s+County)|Wendat|(?<!Lake )\bHurons?\b(?!\s+(River|County))',
    'Ottawa (Odawa)': r'Odawa|\bOttawas?\b(?!\s+(County|National|River))',
    'Muscogee (Creek)': r'Muscogee|Muskogee|Mvskoke|\bCreeks?\s+(Nation|Confederacy|War|Indians)|Upper Creek|Lower Creek|\(Creek\)|(?<=, )Creeks?(?=[,;)]| and )',
    'Wichita': r'(?<!town of )\bWichita\b(?!\s+(Mountains|Falls|County|Forest))|Kitikiti',
    'Lipan Apache (Ndé Kónitsąąíí Gokíyaa)': r'Lipan|Kónitsąąíí',
    'Apache': r'Apache',
    'Jicarilla Apache (Tinde)': r'Jicarilla',
    'Pueblos': r'(?-i:(?<!Ancestral )\bPueblos?\b)|Zuni|A:shiwi|\bTewa\b|\bTiwa\b|\bKeres',
    'Apsáalooke (Crow)': r'Apsáalooke|Apsaalooke|(?-i:\bCrow\b)',
    'Hitchiti': r'Hitchiti',
    'Navajo (Diné)': r'Navajo|Diné',
    'Yankton Dakota': r'Yankton|Ihanktonwan|Ihanktunwan',
    'Erie': r'(?<!Lake )(?<!and )\bErie\b(?!\s+(Canal|County|Railroad|Basin|Lowland|Lake Plain|Shale))|Eriehronon',
    'Yamasee': r'Yamasee|Yemassee',
    'Timpanogos': r'Timpanogos(?!\s+(Cave|Mountain|Peak))',
    'Southern Paiute (Nuwuvi)': r'Paiute|Nuwuvi',
    'Eastern Shoshone': r'Shoshone|\bNewe\b',
    'Cayuse, Umatilla and Walla Walla': r'Cayuse|Umatilla|Walla Walla',
    'Mnicoujou': r'Mnicoujou|Miniconjou|Minneconjou',
    'Wahpeton': r'Wahpeton',
    'Ho-Chunk': r'Ho-?Chunk|Hoocąk|Hochungra|Winnebago',
    'Mississauga': r'Mississauga',
    'Moneton': r'Moneton',
    'Yesan (Tutelo)': r'Tutelo|Yesan',
    'Karankawa': r'Karankawa',
    'Ishak (Atakapa-Ishak)': r'Atakapa|Ishak',
}
_NATION_RX = {}


def nation_rx(cn):
    """Compiled pattern for a canonical nation label. A label with no entry in
    NATION_ALIASES falls back to its own name parts, e.g. 'Foo (Bar)' matches
    Foo or Bar."""
    if cn not in _NATION_RX:
        pat = NATION_ALIASES.get(cn)
        if pat is None:
            parts = [p.strip() for p in re.split(r'[()/]', cn) if p.strip()]
            pat = '|'.join(r'\b' + re.escape(p) + r'\b' for p in parts)
        _NATION_RX[cn] = re.compile(pat, re.I)
    return _NATION_RX[cn]


def site_nations(site, m):
    """Nations for one site under the filter rule.
    Returns (kept, dropped): kept is a list of (canonical label, source), source
    'record' (curated `nations`) or 'text' (Native Land, named in the record
    text); dropped lists canonical Native Land labels the record does not name."""
    text = ' '.join([site.get('native_lands', ''), site.get('displacement_tenure', '')])
    kept, seen, dropped = [], set(), []
    for n in m.get('nations', []):
        cn = NATION_CANON.get(n, n)
        if cn not in seen:
            seen.add(cn)
            kept.append((cn, 'record'))
    for n in m.get('nations_nld', []):
        cn = NATION_CANON.get(n, n)
        if cn in seen or cn in dropped:
            continue
        if nation_rx(cn).search(text):
            seen.add(cn)
            kept.append((cn, 'text'))
        else:
            dropped.append(cn)
    return kept, dropped


NATION_PALETTE = [
    '#e8a838', '#5b9e6e', '#5b8abf', '#bf5b7a', '#7a5bbf', '#c87840', '#5bbfbf',
    '#bf5b5b', '#8cbf5b', '#4a6ebf', '#bf9e5b', '#5bbf8c', '#bf5b9e', '#5b9ebf',
    '#9ebf5b', '#bf6e5b', '#8a5bbf', '#bfbf5b', '#e87c5b', '#5be8a8', '#c45be8',
    '#e8c45b', '#5bc4e8', '#e85b8a', '#a8e85b', '#c8a050', '#6abf9e', '#9e6abf',
]


def nation_color(name):
    """Deterministic legend color from the (canonical) label."""
    return NATION_PALETTE[int(hashlib.md5(name.encode()).hexdigest(), 16) % len(NATION_PALETTE)]


def build_nations_geojson(sites, meta):
    """One point per (site, nation or culture), from sites_meta.json.

    Nations are the curated `nations` (documented in the site record) plus the
    `nations_nld` entries (Native Land territories containing the site, written
    by tools/nativeland_territories.py) that pass the filter in site_nations().
    Cultures come from `cultures` only. Regenerated on every build so new sites
    can never be missing from the map's territory layer.
    """
    features = []
    for site in sites:
        lat, lng = site.get('lat'), site.get('lng')
        if lat is None or lng is None:
            continue
        m = meta.get(site['slug'], {})
        kept, _ = site_nations(site, m)
        cultures, seen = [], set()
        for n in m.get('cultures', []):
            cn = NATION_CANON.get(n, n)
            if cn not in seen:
                seen.add(cn)
                cultures.append(cn)
        for group, names in (('nation', [cn for cn, _ in kept]), ('culture', cultures)):
            for cn in names:
                features.append({
                    'type': 'Feature',
                    'geometry': {'type': 'Point', 'coordinates': [lng, lat]},
                    'properties': {'slug': site['slug'], 'nation': cn,
                                   'group': group, 'color': nation_color(cn)},
                })
    return {'type': 'FeatureCollection', 'features': features}


def load_data():
    with open('sites.json') as f:
        sites = json.load(f)
    with open('sites_meta.json') as f:
        meta = json.load(f)
    with open('data/photos.json') as f:
        photos = json.load(f)
    nations_gj = build_nations_geojson(sites, meta)
    return sites, meta, photos, nations_gj


# ── Image records ──────────────────────────────────────────────────────────────

def camera_filename(entry):
    """Recover the camera filename (e.g. _DSF2909.jpg) from a photos.json entry."""
    if entry.get('thumb'):
        return os.path.basename(entry['thumb'])
    if entry.get('large'):
        return os.path.basename(entry['large'])[3:]  # strip lg_ prefix
    f = entry.get('f', '')
    if f.lower().endswith(('.jpg', '.jpeg')):
        return f
    if entry.get('r'):
        return os.path.splitext(os.path.basename(entry['r']))[0] + '.jpg'
    raise ValueError(f'cannot derive camera filename for entry {entry!r}')


def commons_download_url(filepath_url):
    """Direct upload.wikimedia.org URL with ?download for a Special:FilePath
    TIFF link. Commons stores originals under the md5 of the underscored file
    name, and ?download makes the server send Content-Disposition: attachment,
    so the TIFF saves without leaving the page (Special:FilePath drops the
    query string on its redirect, so it cannot do this itself)."""
    if not filepath_url or 'Special:FilePath/' not in filepath_url:
        return filepath_url or None
    from urllib.parse import unquote
    name = unquote(filepath_url.split('Special:FilePath/', 1)[1]).replace(' ', '_')
    h = hashlib.md5(name.encode('utf-8')).hexdigest()
    return (f'https://upload.wikimedia.org/wikipedia/commons/{h[0]}/{h[:2]}/'
            f'{quote(name, safe="()!*,;:@$~")}?download')


def image_records(slug, entries):
    """Template-facing view of a site's photos.json entries, in caption order."""
    out = []
    for i, e in enumerate(entries):
        cam = camera_filename(e)
        out.append({
            'jpg': f'img/jpg/{slug}/{cam}',
            'camera_filename': cam,
            'caption_index': str(i + 1),
            'date': e.get('d', '') or '',
            'tif_url': e.get('t') or None,
            'tif_download': commons_download_url(e.get('t')),
            'commons_page': e.get('c') or None,
            'raw': e.get('r') or None,
            'xmp': e.get('x') or None,
            'desc': (e.get('desc') or '').strip().rstrip('.'),
        })
    return out


def format_obs_date(date_str):
    """Format 'YYYY-MM' as 'January 2026', or return as-is."""
    if not date_str or len(date_str) < 7:
        return date_str or ''
    try:
        dt = datetime.datetime.strptime(date_str[:7], '%Y-%m')
        return dt.strftime('%B %Y')
    except ValueError:
        return date_str


# ── Project counts (single source for every page that states them) ────────────

def site_counts(all_sites, photos):
    """The four project figures, derived from sites.json + data/photos.json.
    Photographs count unique frames: one (slug, camera filename) pair each.
    Acreage sums the numeric acreage_n field and is reported in millions to one
    decimal place. Every page that states these figures goes through here."""
    frames = {(slug, camera_filename(e))
              for slug, entries in photos.items() for e in entries}
    acres = sum(s.get('acreage_n') or 0 for s in all_sites)
    with open('sites_meta.json') as f:
        meta = json.load(f)
    return {
        'sites': len(all_sites),
        'agencies': len(lead_agencies(all_sites, meta)),
        'states': len({s['state'] for s in all_sites}),
        'photographs': len(frames),
        'acres': acres,
        'acres_m': f'{acres / 1_000_000:.1f}',
    }


def long_date(iso):
    """'2026-12-09' -> 'December 9, 2026'."""
    d = datetime.date.fromisoformat(iso)
    return f'{d.strftime("%B")} {d.day}, {d.year}'


def _git(*args):
    try:
        return subprocess.run(['git', *args], capture_output=True, text=True,
                              check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None


_RECORD_DATES = None


def record_dates():
    """{slug: 'YYYY-MM-DD'}: the date of the last commit that changed each
    site's entry in sites.json. An entry that differs from the committed copy
    (an edit not yet committed) is dated today. Empty without git history."""
    global _RECORD_DATES
    if _RECORD_DATES is not None:
        return _RECORD_DATES
    _RECORD_DATES = {}
    log = _git('log', '--reverse', '--format=%H %cs', '--', 'sites.json')
    if not log:
        return _RECORD_DATES
    prev = {}
    for line in log.split('\n'):
        if not line.strip():
            continue
        h, day = line.split()
        text = _git('show', f'{h}:sites.json')
        try:
            recs = {s['slug']: s for s in json.loads(text)}
        except (TypeError, ValueError, KeyError):
            continue
        for slug, rec in recs.items():
            if prev.get(slug) != rec:
                _RECORD_DATES[slug] = day
        prev = recs
    with open('sites.json') as f:
        current = {s['slug']: s for s in json.load(f)}
    today = datetime.date.today().isoformat()
    for slug, rec in current.items():
        if prev.get(slug) != rec:
            _RECORD_DATES[slug] = today
    return _RECORD_DATES


INDEX_DATA_FILES = ['sites.json', 'sites_meta.json', 'data/photos.json']


def index_updated():
    """'YYYY-MM-DD' of the last change to the index data: the last commit
    touching sites.json, sites_meta.json or data/photos.json, or today if any
    of them has uncommitted changes."""
    if _git('status', '--porcelain', '--', *INDEX_DATA_FILES):
        return datetime.date.today().isoformat()
    day = (_git('log', '-1', '--format=%cs', '--', *INDEX_DATA_FILES) or '').strip()
    return day or datetime.date.today().isoformat()


# Managing agencies are counted by lead agency: the text before any
# parenthesis, semicolon or slash, with DNR spelled out and division names
# dropped, plus the aliases below (one agency under two names; a joint
# designation counted under the agency named first).
AGENCY_ALIASES = {
    'Kentucky State Parks': 'Kentucky Department of Parks',
    'Bureau of Land Management and USDA Forest Service': 'Bureau of Land Management',
}


def lead_agency(agency):
    a = re.split(r'\s*(?:\(|;|/)', agency or '', maxsplit=1)[0].strip().rstrip(',')
    a = re.sub(r'\bDNR\b', 'Department of Natural Resources', a)
    a = re.sub(r',?\s+Division of .*$|,\s+[^,]*Division$', '', a).strip()
    return AGENCY_ALIASES.get(a, a)


def lead_agencies(all_sites, meta):
    return sorted({lead_agency(meta.get(s['slug'], {}).get('agency', ''))
                   for s in all_sites} - {''})


def counts_line(all_sites, photos):
    """Single-line form of the four figures, used on contribute.html."""
    c = site_counts(all_sites, photos)
    return (f'{c["sites"]} sites, {c["states"]} states, '
            f'{c["photographs"]} photographs, {c["acres_m"]} million acres')


def amp(text):
    """Escape bare ampersands in record text (existing entities are left alone)."""
    return re.sub(r'&(?!#?\w+;)', '&amp;', text)


def format_acreage(acreage):
    """'1,820' -> '1,820 acres'; values that already carry a unit are unchanged."""
    a = (acreage or '').strip()
    return f'{a} acres' if re.fullmatch(r'\d[\d,]*', a) else a


# ── Image license metadata (schema.org ImageObject, Google image license) ────
# Google requires contentUrl plus one of creator / creditText / copyrightNotice /
# license, and needs license for the Licensable badge. One ImageObject per image
# instance on the page, in a single JSON-LD array.

SITE_URL = 'https://publiclandsinstitute.net'
CC0_URL = 'https://creativecommons.org/publicdomain/zero/1.0/'
CREATOR_NAME = 'Jordan Tate'
CREDIT_TEXT = 'Public Lands Institute'
COPYRIGHT_NOTICE = 'No rights reserved (CC0 1.0)'
# Address shown in the "Use this image" block for reports of where an image was
# used. Empty: the block points to the Contribute page instead.
USE_REPORT_EMAIL = 'contact@publiclandsinstitute.net'
# Address for requests for a specific frame at a specific size, shown on
# use.html. Empty: that sentence is left off the page (build prints a notice).
FRAME_REQUEST_EMAIL = ''


def image_alt(site, agency, caption_index, date='', desc=''):
    """Plain descriptive alt text. With a per-photo description (photos.json
    "desc": what the frame shows) it leads with that, then site, state and
    month; without one, site, state, month, caption number and agency."""
    state = STATE_NAMES.get(site['state'], site['state'])
    when = format_obs_date(date[:7]) if date else ''
    if desc:
        alt = f'{desc}. {site["name"]}, {state}'
        if when:
            alt += f', {when}'
        return alt
    alt = f'{site["name"]}, {state}: photograph {caption_index}'
    if when:
        alt += f', {when}'
    if agency:
        alt += f', managed by {agency}'
    return alt


def image_object(site, agency, img, total, license_page):
    """Description leads with the place and capture month, then the site's
    one-sentence summary (the record's own words), so image search has the
    place and its central fact rather than only a caption number."""
    state = STATE_NAMES.get(site['state'], site['state'])
    when = format_obs_date(img['date'][:7]) if img.get('date') else ''
    desc = f'{img["desc"]}. ' if img.get('desc') else ''
    desc += f'{site["name"]}, {state}'
    desc += f', photographed {when}.' if when else '.'
    summary = (site.get('summary') or '').strip()
    if summary:
        desc += ' ' + summary
    elif agency:
        desc += f' Managed by {agency}.'
    desc += f' Photograph {img["caption_index"]} of {total} in the Public Lands Institute photographic index.'
    obj = {
        '@type': 'ImageObject',
        'contentUrl': f'{SITE_URL}/{img["jpg"]}',
        'name': f'{site["name"]}, {state}: photograph {img["caption_index"]}',
        'description': desc,
        'license': CC0_URL,
        'acquireLicensePage': license_page,
        'creator': {'@type': 'Person', 'name': CREATOR_NAME},
        'creditText': CREDIT_TEXT,
        'copyrightNotice': COPYRIGHT_NOTICE,
    }
    if img.get('date'):
        obj['dateCreated'] = img['date']
    place = {'@type': 'Place', 'name': f'{site["name"]}, {state}'}
    if site.get('lat') is not None and site.get('lng') is not None:
        place['geo'] = {'@type': 'GeoCoordinates',
                        'latitude': site['lat'], 'longitude': site['lng']}
    obj['contentLocation'] = place
    return obj


def json_ld(objects):
    """<script type="application/ld+json"> block; '</' escaped so record text
    can never close the script element."""
    if not objects:
        return ''
    data = {'@context': 'https://schema.org', '@graph': objects}
    body = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    return f'<script type="application/ld+json">\n{body}\n</script>\n'


def write_if_changed(path, content):
    """Write only when the content differs, so file dates (and the sitemap
    lastmod values read from them) change only when a page really changes."""
    try:
        with open(path) as f:
            if f.read() == content:
                return False
    except FileNotFoundError:
        pass
    with open(path, 'w') as f:
        f.write(content)
    return True


def lightbox_src(prefix=''):
    """js/lightbox.js with a ?v= content hash. .htaccess caches .js for a year
    as immutable, so an unversioned URL would never refresh for returning
    visitors."""
    with open('js/lightbox.js', 'rb') as f:
        v = hashlib.md5(f.read()).hexdigest()[:10]
    return f'{prefix}js/lightbox.js?v={v}'


# ── Shared page chrome ─────────────────────────────────────────────────────────

FONT_LINKS = '''<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@200;300;400;500&display=swap" rel="stylesheet">'''

SHARED_CSS = '''  :root {
    --bg: #161616;
    --fg: #e8e8e8;
    --muted: #8c8c8c;
    --border: rgba(255,255,255,0.16);
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: var(--bg);
    color: var(--fg);
    font-family: 'Inter', system-ui, -apple-system, BlinkMacSystemFont, "Helvetica Neue", "Segoe UI", sans-serif;
    font-weight: 300;
    line-height: 1.5;
    letter-spacing: 0.01em;
  }
  a { color: inherit; text-decoration: none; }
  a:hover { text-decoration: underline; }
  .page {
    max-width: 1500px;
    margin: 24px auto 56px auto;
    padding: 0 18px;
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    margin-bottom: 28px;
    gap: 12px;
    flex-wrap: wrap;
  }
  .logotype {
    text-transform: uppercase;
    letter-spacing: 0.24em;
    font-size: 11px;
    font-weight: 500;
  }
  .header-nav {
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.16em;
    color: var(--muted);
    display: flex;
    gap: 16px;
  }
  .header-nav a.active { color: var(--fg); }
  .divider { border-bottom: 1px solid var(--border); margin: 0 0 28px 0; }
  footer {
    margin-top: 40px;
    padding-top: 12px;
    border-top: 1px solid var(--border);
    font-size: 11px;
    display: flex;
    justify-content: space-between;
    color: var(--muted);
    flex-wrap: wrap;
    gap: 8px;
  }
  @media (min-width: 720px) {
    .page { margin-top: 40px; padding: 0 24px; }
    header { margin-bottom: 40px; }
  }
  .gps-link {
    color: inherit;
    text-decoration: none;
    display: inline-block;
    padding: 11px 0;
    margin: -11px 0;
  }
  .gps-link:hover { text-decoration: underline; }
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border: 0;
  }
  /* Header geometry matches the map page (index.html #wordmark and #topnav):
     same type, spacing and position, so the menu does not move between pages. */
  .page { margin-top: 16px; padding: 0 16px; }
  header { flex-direction: column; align-items: flex-start; gap: 9px; margin-bottom: 28px; }
  .logotype { font-size: 11px; font-weight: 300; letter-spacing: 0.2em; line-height: 1; opacity: 0.85; }
  .logotype a:hover { text-decoration: none; }
  .header-nav { font-size: 10px; letter-spacing: 0.14em; gap: 6px 14px; flex-wrap: wrap; line-height: 1; }
  .header-nav a { color: rgba(255,255,255,0.55); white-space: nowrap; transition: color 0.15s; }
  .header-nav a.active, .header-nav a:hover { color: var(--fg); text-decoration: none; }
  @media (min-width: 641px) {
    .page { margin-top: 28px; padding: 0 32px; }
    header { flex-direction: row; justify-content: space-between; margin-bottom: 40px; }
    .logotype { font-size: 13px; }
    .header-nav { font-size: 11px; gap: 18px; flex-wrap: nowrap; }
  }'''


STATE_NAMES = {
    'AL': 'Alabama', 'AK': 'Alaska', 'AZ': 'Arizona', 'AR': 'Arkansas',
    'CA': 'California', 'CO': 'Colorado', 'CT': 'Connecticut', 'DE': 'Delaware',
    'FL': 'Florida', 'GA': 'Georgia', 'HI': 'Hawaii', 'ID': 'Idaho',
    'IL': 'Illinois', 'IN': 'Indiana', 'IA': 'Iowa', 'KS': 'Kansas',
    'KY': 'Kentucky', 'LA': 'Louisiana', 'ME': 'Maine', 'MD': 'Maryland',
    'MA': 'Massachusetts', 'MI': 'Michigan', 'MN': 'Minnesota', 'MS': 'Mississippi',
    'MO': 'Missouri', 'MT': 'Montana', 'NE': 'Nebraska', 'NV': 'Nevada',
    'NH': 'New Hampshire', 'NJ': 'New Jersey', 'NM': 'New Mexico', 'NY': 'New York',
    'NC': 'North Carolina', 'ND': 'North Dakota', 'OH': 'Ohio', 'OK': 'Oklahoma',
    'OR': 'Oregon', 'PA': 'Pennsylvania', 'RI': 'Rhode Island', 'SC': 'South Carolina',
    'SD': 'South Dakota', 'TN': 'Tennessee', 'TX': 'Texas', 'UT': 'Utah',
    'VT': 'Vermont', 'VA': 'Virginia', 'WA': 'Washington', 'WV': 'West Virginia',
    'WI': 'Wisconsin', 'WY': 'Wyoming',
}


# ── Site pages ─────────────────────────────────────────────────────────────────

# Eras/epochs matched against geological_age + epoch text; color + onset Mya.
GEO_TIMESCALE = [
    ('Archean', '#3a3a52', 4000), ('Proterozoic', '#5c5c8a', 2500),
    ('Cambrian', '#a0522d', 541), ('Ordovician', '#c8a86e', 485),
    ('Silurian', '#7ecfc0', 444), ('Devonian', '#4aaa78', 419),
    ('Mississippian', '#3d7fbf', 359), ('Pennsylvanian', '#5d5abf', 323),
    ('Permian', '#9b59b6', 299), ('Triassic', '#e07050', 252),
    ('Jurassic', '#c8a840', 201), ('Cretaceous', '#d4b840', 145),
    ('Paleogene', '#d4704a', 66), ('Eocene', '#d4704a', 56), ('Oligocene', '#d4704a', 34),
    ('Neogene', '#c85a8a', 23),
    ('Quaternary', '#8c8c8c', 2.6), ('Pleistocene', '#8c8c8c', 2.6),
]
EARTH_TIMELINE_MYA = 541


def make_geo_block(geo_text, epoch_text=''):
    """Era swatch + timeline bar + full geological_age prose, mirroring the map panel.

    Matches era names across geological_age and epoch text combined, since some
    entries state the era only in one field. Picks the oldest era mentioned as
    the headline. The Mya number badge is only attached when the winning era is
    also the first era name to appear in its clause, so a badge never gets
    paired with a number that actually belongs to a different, later-mentioned era.
    """
    if not geo_text:
        return ''
    combined = geo_text + ('; ' + epoch_text if epoch_text else '')
    clauses = re.split(r'[;.]', combined)
    best = None  # (era, color, oldest, clause)
    for clause in clauses:
        c = clause.lower()
        for era, color, oldest in GEO_TIMESCALE:
            if era.lower() in c and (best is None or oldest > best[2]):
                best = (era, color, oldest, clause)
    era_row = ''
    bar = ''
    if best:
        era, color, oldest, clause = best
        mya = ''
        m = re.search(r'~?([\d,]+)(?:\s*(?:-|to)\s*([\d,]+))?\s*[Mm]ya', clause)
        if m:
            c = clause.lower()
            positions = [(c.find(e.lower()), e) for e, _, _ in GEO_TIMESCALE if e.lower() in c]
            first_era = min(positions)[1] if positions else None
            if first_era == era:
                num = m.group(1).replace(',', '')
                if m.group(2):
                    num += '-' + m.group(2).replace(',', '')
                mya = f'<span class="geo-mya">{num} Mya</span>'
        pct = min(100, round(oldest / EARTH_TIMELINE_MYA * 100))
        era_row = (f'<div class="geo-era-row"><div class="geo-swatch" style="background:{color}"></div>'
                   f'<span class="geo-era-name">{era}</span>{mya}</div>')
        bar = (f'<div class="geo-bar-wrap"><div class="geo-bar-fill" '
               f'style="width:{pct}%;background:{color};opacity:0.55"></div></div>')
    return (f'<div class="rec-section"><div class="rec-label">Geologic Age'
            f' <a href="../glossary.html#geologic-time" class="rec-glossary-link">Glossary →</a></div>'
            f'{era_row}{bar}<p class="geo-prose">{amp(geo_text)}</p></div>')


def observations_for_site(site, entries):
    """[{date, notes, images}] groups for a site's photo pane.

    If the site has an explicit 'observations' key (see CLAUDE.md schema), its
    image_list filenames are matched against data/photos.json. Otherwise the
    photos.json order is canonical: consecutive entries sharing a capture month
    form one group. Caption numbers always come from photos.json position.
    """
    recs = image_records(site['slug'], entries)
    if 'observations' in site:
        by_cam = {r['camera_filename']: r for r in recs}
        result = []
        for obs in site['observations']:
            images = [by_cam[f] for f in obs.get('image_list', []) if f in by_cam]
            result.append({'date': obs.get('date', ''), 'notes': obs.get('notes', ''),
                           'images': images})
        return result
    result = []
    for r in recs:
        key = r['date'][:7] if r['date'] and len(r['date']) >= 7 else ''
        if not result or result[-1]['date'] != key:
            result.append({'date': key, 'notes': '', 'images': []})
        result[-1]['images'].append(r)
    return result


def make_use_block(slug, observations):
    """'Use this image' terms + per-image TIFF / RAW / XMP download links."""
    page_url = f'{SITE_URL}/sites/{slug}.html'
    rows = ''
    for obs in observations:
        for img in obs['images']:
            if img['tif_download']:
                ext = img['tif_download'].split('?')[0].rsplit('.', 1)[-1].upper()
                label = 'TIFF' if ext in ('TIF', 'TIFF') else ext
                links = f'<a href="{img["tif_download"]}" download>{label}</a>'
            else:
                links = '<span class="use-pending">Uploading</span>'
            links += (f' <a href="{img["raw"]}" download>RAW</a>' if img['raw']
                      else ' <span></span>')
            links += (f' <a href="{img["xmp"]}" download>XMP</a>' if img['xmp']
                      else ' <span></span>')
            rows += (f'      <li><span class="use-n">{img["caption_index"]}</span> '
                     f'<span class="use-file">{img["camera_filename"]}</span> {links}</li>\n')
    if not rows:
        return ''
    if USE_REPORT_EMAIL:
        report = f'write to <a href="mailto:{USE_REPORT_EMAIL}">{USE_REPORT_EMAIL}</a>'
    else:
        report = 'use the <a href="../contribute.html">Contribute page</a>'
    return f'''<section class="use-block" id="use">
  <div class="rec-label">Use this image</div>
  <p>These photographs are in the public domain (CC0 1.0). No permission is required. No credit is required.</p>
  <p>Optional credit line: Public Lands Institute, <a href="{page_url}">{page_url[len("https://"):]}</a></p>
  <p>To tell PLI where an image was used, {report}.</p>
  <p>Full-resolution and raw files, credit, and reuse: <a href="../use.html">Using these images</a>.</p>
  <ul class="use-list">
{rows}  </ul>
</section>
'''


# ── Per-site sources (from shadow_history_bibliography.txt) ────────────────────

CONTACT_EMAIL = 'contact@publiclandsinstitute.net'
BIBLIOGRAPHY_PATH = 'shadow_history_bibliography.txt'
_BIB = None


def _name_key(text):
    return re.sub(r'[^a-z0-9]', '', re.sub(r'\(.*?\)', '', text.lower()))


def load_bibliography():
    """{normalized section heading: [(citation text, [urls])]}.
    Sections are headings boxed between rule lines; entries are separated by
    blank lines, with indented URL lines under the citation text."""
    global _BIB
    if _BIB is not None:
        return _BIB
    _BIB = {}
    if not os.path.exists(BIBLIOGRAPHY_PATH):
        return _BIB
    with open(BIBLIOGRAPHY_PATH) as f:
        lines = f.read().split('\n')
    is_rule = lambda l: l.startswith('━━━')
    heads = [i for i in range(1, len(lines) - 1) if is_rule(lines[i - 1]) and is_rule(lines[i + 1])]
    for n, i in enumerate(heads):
        end = heads[n + 1] - 1 if n + 1 < len(heads) else len(lines)
        entries, text, urls = [], [], []
        for line in lines[i + 2:end] + ['']:
            s = line.strip()
            if not s:
                if text:
                    entries.append((' '.join(text), urls))
                text, urls = [], []
            elif s.startswith('http'):
                urls.append(s)
            else:
                text.append(s)
        _BIB[_name_key(lines[i])] = entries
    return _BIB


def site_sources(site):
    bib = load_bibliography()
    key = _name_key(site['name'])
    if key in bib:
        return bib[key]
    # A heading may carry a longer form of the name (e.g. "X / Y Nature Center")
    close = [k for k in bib if k.startswith(key)]
    return bib[close[0]] if len(close) == 1 else []


def _cite(text):
    """Citation text for display: house rule, no em or en dashes."""
    text = re.sub(r'\s+(—|--)\s+', ', ', text).replace('—', ', ').replace('–', '-')
    return esc(text)


def make_sources_block(site):
    """Collapsed list of the sources consulted for the record, plus the
    corrections link."""
    subject = ('Correction: ' + site['name']).replace(' ', '%20').replace("'", '%27').replace(',', '%2C')
    correct = (f'<div class="rec-section rec-correct"><div class="rec-label">Corrections</div>'
               f'<p><a href="mailto:{CONTACT_EMAIL}?subject={subject}">Report an error in this record</a></p></div>')
    entries = site_sources(site)
    if not entries:
        return correct
    items = ''
    for text, urls in entries:
        links = ''.join(f' <a href="{esc(u)}" target="_blank" rel="noopener">Link</a>' for u in urls)
        items += f'<li>{_cite(text)}{links}</li>'
    return (f'<details class="rec-section sources"><summary class="rec-label">Sources consulted ({len(entries)})</summary>'
            f'<ol>{items}</ol></details>' + correct)


# ── Status changes (optional sites.json field) ─────────────────────────────────
# "status_changes": dated, sourced actions that changed or propose to change a
# site's designation, boundary or management since the project began (2025):
# proclamations, laws, final and proposed rules, transfers, court filings.
# Documented actions only, never forecasts. Entries with reviewed false are
# published like the rest; build.py lists them so they get checked.

STATUS_STAGES = {'enacted': 'Enacted', 'litigation': 'In litigation', 'proposed': 'Proposed'}
_DASH_RX = re.compile(r'[—–]|(?<![!<-])--(?!>)')


def status_entries(site):
    """A site's status_changes, validated, newest first."""
    out = []
    for i, e in enumerate(site.get('status_changes') or []):
        where = f'{site["slug"]} status_changes[{i}]'
        try:
            datetime.date.fromisoformat(e.get('date', ''))
        except ValueError:
            raise RuntimeError(f'{where}: date must be YYYY-MM-DD')
        if e.get('stage') not in STATUS_STAGES:
            raise RuntimeError(f'{where}: stage must be one of {", ".join(STATUS_STAGES)}')
        for k in ('action', 'source', 'url'):
            if not (e.get(k) or '').strip():
                raise RuntimeError(f'{where}: {k} is required')
        for k in ('action', 'source'):
            if _DASH_RX.search(e[k]):
                raise RuntimeError(f'{where}: {k} contains a dash (house rule)')
        out.append(e)
    return sorted(out, key=lambda e: e['date'], reverse=True)


def status_item(e, site_link=''):
    return (f'<li><span class="st-meta"><time datetime="{e["date"]}">{long_date(e["date"])}</time>'
            f' · {STATUS_STAGES[e["stage"]]}{site_link}</span>'
            f'{esc(e["action"])} <a href="{esc(e["url"])}" target="_blank" rel="noopener" '
            f'title="{esc(e["source"])}">Source</a></li>')


def make_status_block(site):
    entries = status_entries(site)
    if not entries:
        return ''
    items = ''.join(status_item(e) for e in entries)
    return (f'<div class="rec-section"><div class="rec-label">Status Changes'
            f' <a href="../changes.html" class="rec-glossary-link">All changes →</a></div>'
            f'<ul class="status-list">{items}</ul></div>')


def make_changes_page(all_sites, photos):
    rows = [(e, s) for s in all_sites for e in status_entries(s)]
    groups = ''
    for stage, label in STATUS_STAGES.items():
        items = sorted([r for r in rows if r[0]['stage'] == stage],
                       key=lambda r: (r[0]['date'], r[1]['name']), reverse=True)
        if not items:
            continue
        lis = ''.join(
            '    ' + status_item(e, f' · <a href="sites/{s["slug"]}.html">{esc(s["name"])}</a>, '
                                  f'{STATE_NAMES.get(s["state"], s["state"])}') + '\n'
            for e, s in items)
        groups += f'  <h2 id="{stage}">{label}</h2>\n  <ul class="status-list">\n{lis}  </ul>\n'
    if not groups:
        groups = '  <p>No status changes are recorded.</p>\n'
    n_sites = len({s['slug'] for _, s in rows})
    desc = ('Dated, sourced changes to the designation, boundary, or management of sites in the '
            'Public Lands Institute index since 2025.')
    summary = (f'{len(rows)} recorded action{"" if len(rows) == 1 else "s"} at {n_sites} '
               f'site{"" if n_sites == 1 else "s"}. {index_updated_line()}')
    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<!-- Google tag (gtag.js) -->
<script async src="https://www.googletagmanager.com/gtag/js?id=G-TMR79M95R4"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{dataLayer.push(arguments);}}
  gtag('js', new Date());
  gtag('config', 'G-TMR79M95R4');
</script>
<meta charset="utf-8"/>
<title>Status changes · Public Lands Institute</title>
<meta content="width=device-width, initial-scale=1" name="viewport"/>
<meta content="index, follow" name="robots"/>
<meta content="{desc}" name="description"/>
<meta property="og:title" content="Status changes · Public Lands Institute"/>
<meta property="og:description" content="{desc}"/>
<meta property="og:type" content="website"/>
<meta property="og:url" content="{SITE_URL}/changes.html"/>
<meta property="og:site_name" content="Public Lands Institute"/>
<meta property="og:image" content="{SITE_URL}/img/cards/site.jpg"/>
<meta property="og:image:width" content="1200"/>
<meta property="og:image:height" content="630"/>
<meta name="twitter:card" content="summary_large_image"/>
<link href="{SITE_URL}/changes.html" rel="canonical"/>
<link href="/favicon-32.png" rel="icon" sizes="32x32" type="image/png"/>
<link href="/favicon-16.png" rel="icon" sizes="16x16" type="image/png"/>
<link href="/apple-touch-icon.png" rel="apple-touch-icon"/>
{FONT_LINKS}
<style>
{SHARED_CSS}
  .about-body {{ max-width: 760px; }}
  .about-body h1 {{ font-size: 26px; font-weight: 300; letter-spacing: -0.01em; line-height: 1.2; margin-bottom: 6px; }}
  .about-body h2 {{
    font-size: 11px; font-weight: 500; text-transform: uppercase;
    letter-spacing: 0.18em; color: var(--muted); margin: 36px 0 10px 0;
  }}
  .about-body p {{ font-size: 14px; line-height: 1.7; margin-bottom: 14px; }}
  .about-body a {{ border-bottom: 1px solid var(--border); }}
  .about-body a:hover {{ text-decoration: none; border-bottom-color: var(--fg); }}
  .support-counts {{ font-size: 13px; color: var(--muted); }}
{STATUS_CSS}
</style>
</head>
<body>
<div class="page">
<header>
  <div class="logotype"><a href="index.html">Public Lands Institute</a></div>
  <nav class="header-nav">
    <a href="index.html">Map</a>
    <a href="photographs.html">Images</a>
    <a href="archive.html">Archive</a>
    <a href="about.html">About</a>
    <a href="contribute.html">Contribute</a>
    <a href="press.html">Press</a>
  </nav>
</header>
<div class="divider"></div>
<div class="about-body">
  <h1>Status changes</h1>
  <p>Changes to the designation, boundary, or management of sites in the index since the project began in 2025: proclamations, laws, final and proposed rules, transfers of land, and court filings. Each entry is a dated action with its source. Proposed actions are listed at the stage they have reached; nothing here is a forecast.</p>
  <p class="support-counts">{summary}</p>
{groups}</div>
<footer>
  <span>Public Lands Institute · fiscally sponsored by <a href="support/">CENTER</a>, a 501(c)(3)</span>
  <span>CC0 Public Domain</span>
  <span><a href="prospective.html">Prospective sites</a> · <a href="changes.html">Status changes</a> · <a href="contribute.html">Contribute</a> · <a href="use.html">Use</a> · <a href="glossary.html">Glossary</a> · <a href="press.html">Press</a> · <a href="support/">Support</a></span>
</footer>
</div>
</body>
</html>'''


STATUS_CSS = '''  .status-list { list-style: none; }
  .status-list li { font-size: 13.5px; font-weight: 300; line-height: 1.7; margin-bottom: 12px; }
  .status-list .st-meta { display: block; font-size: 10px; font-weight: 400; letter-spacing: 0.14em; text-transform: uppercase; color: var(--muted); }
  .status-list .st-meta a { color: var(--fg); }
  .status-list li > a { color: var(--fg); border-bottom: 1px solid var(--border); }
  .status-list li > a:hover { text-decoration: none; border-bottom-color: var(--fg); }'''


def make_site_page(site, all_sites, photos, meta=None):
    slug  = site['slug']
    name  = site['name']
    state = site['state']
    state_name = STATE_NAMES.get(state, state)
    agency = (meta or {}).get(slug, {}).get('agency', '')
    observations = observations_for_site(site, photos.get(slug, []))
    page_url = f'{SITE_URL}/sites/{slug}.html'
    all_imgs = [img for obs in observations for img in obs['images']]
    ld_block = json_ld([image_object(site, agency, img, len(all_imgs), f'{page_url}#use')
                        for img in all_imgs])
    use_block = make_use_block(slug, observations)
    agency_html = f'  <div class="agency">Agency: {esc(agency)}</div>\n' if agency else ''
    rec_date = record_dates().get(slug)
    updated_html = (f'  <div class="rec-updated">Record updated <time datetime="{rec_date}">{long_date(rec_date)}</time></div>\n'
                    if rec_date else '')

    og_image_tags = ''
    if os.path.exists(f'img/cards/{slug}.jpg'):
        og_image_tags = (
            f'<meta property="og:image" content="https://publiclandsinstitute.net/img/cards/{slug}.jpg"/>\n'
            f'<meta property="og:image:width" content="1200"/>\n'
            f'<meta property="og:image:height" content="630"/>\n'
            f'<meta name="twitter:card" content="summary_large_image"/>\n')

    idx       = next(i for i, s in enumerate(all_sites) if s['slug'] == slug)
    prev_site = all_sites[idx - 1] if idx > 0 else None
    next_site = all_sites[idx + 1] if idx < len(all_sites) - 1 else None

    nav_prev = f'<a href="{prev_site["slug"]}.html">← {prev_site["name"]}</a>' if prev_site else '<span></span>'
    nav_next = f'<a href="{next_site["slug"]}.html">{next_site["name"]} →</a>' if next_site else '<span></span>'

    def sec(label, val, glossary_anchor=None):
        if not val:
            return ''
        link = f' <a href="../glossary.html#{glossary_anchor}" class="rec-glossary-link">Glossary →</a>' if glossary_anchor else ''
        return f'<div class="rec-section"><div class="rec-label">{label}{link}</div><p>{amp(val)}</p></div>'

    gps_val = ''
    if site.get('gps'):
        lat = site.get('lat', '')
        lng = site.get('lng', '')
        gps_val = f'<a class="gps-link" href="https://maps.google.com/?q={lat},{lng}" target="_blank" rel="noopener">{site["gps"]}</a>'

    sections = make_geo_block(site.get('geological_age', ''), site.get('epoch', ''))
    sections += sec('Epoch', site.get('epoch', ''))
    sections += sec('Native lands', site.get('native_lands', ''), glossary_anchor='indigenous-nations')
    sections += sec('Displacement &amp; Tenure', site.get('displacement_tenure', ''))
    sections += sec('Shadow History', site.get('shadow_history', ''))
    sections += sec('Ecology', site.get('ecology', ''))
    sections += sec('Hydrology', site.get('hydrology', ''))
    sections += sec('Conservation Status', site.get('conservation_status', ''))
    sections += make_status_block(site)
    sections += sec('Endangered Species', site.get('endangered_species', ''))
    sections += sec('Acreage', format_acreage(site.get('acreage', '')))
    sections += sec('GPS', gps_val)
    sections += make_sources_block(site)

    # The summary is shown in the map panel, used as the page description, and
    # printed under the site name so the page opens with the central fact.
    summary = site.get('summary', '')
    summary_html = f'  <p class="summary">{amp(summary)}</p>\n' if summary else ''
    meta_desc = esc(summary) if summary else f'{name}. Public Lands Institute photographic index. CC0 Public Domain.'

    show_obs_headers = len(observations) > 1 or any(obs.get('notes') for obs in observations)
    total_images = sum(len(obs['images']) for obs in observations)
    view_all_label = f'View all {total_images} images →' if total_images > 1 else 'Open viewer →'
    images_html = ''
    for obs in observations:
        if show_obs_headers:
            label = format_obs_date(obs['date']) if obs['date'] else 'Undated'
            notes_html = f'<p class="obs-notes">{obs["notes"]}</p>' if obs.get('notes') else ''
            images_html += f'    <div class="obs-header"><span class="obs-date">{label}</span>{notes_html}</div>\n'
        for img in obs['images']:
            caption = f'{name} {img["caption_index"]}'
            date_str = f' &middot; {img["date"]}' if img['date'] else ''
            tif_attr = f' data-tif="{img["tif_download"]}"' if img['tif_download'] else ''
            commons_attr = f' data-commons="{img["commons_page"]}"' if img['commons_page'] else ''
            raw_attr = f' data-raw="{img["raw"]}"' if img['raw'] else ''
            xmp_attr = f' data-xmp="{img["xmp"]}"' if img['xmp'] else ''
            alt = esc(image_alt(site, agency, img['caption_index'], img['date'], img['desc']))
            images_html += f'''    <figure class="ph"{tif_attr}{commons_attr}{raw_attr}{xmp_attr}>
      <a href="../{img["jpg"]}" download title="{caption}">
        <img src="../{img["jpg"]}" alt="{alt}" loading="lazy"/>
      </a>
      <figcaption>
        <span class="caption-title">{caption}{date_str}</span>
        <span class="caption-filename">{img["camera_filename"]}</span>
      </figcaption>
    </figure>\n'''

    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<!-- Google tag (gtag.js) -->
<script async src="https://www.googletagmanager.com/gtag/js?id=G-TMR79M95R4"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{dataLayer.push(arguments);}}
  gtag('js', new Date());
  gtag('config', 'G-TMR79M95R4');
</script>
<meta charset="utf-8"/>
<title>{name}, {state_name} · Public Lands Institute</title>
<meta content="width=device-width, initial-scale=1" name="viewport"/>
<meta content="index, follow" name="robots"/>
<meta content="{meta_desc}" name="description"/>
<meta property="og:title" content="{name}, {state_name} · Public Lands Institute"/>
<meta property="og:description" content="{meta_desc}"/>
<meta property="og:type" content="website"/>
<meta property="og:url" content="https://publiclandsinstitute.net/sites/{slug}.html"/>
<meta property="og:site_name" content="Public Lands Institute"/>
{og_image_tags}
<link href="https://publiclandsinstitute.net/sites/{slug}.html" rel="canonical"/>
<link href="/favicon-32.png" rel="icon" sizes="32x32" type="image/png"/>
<link href="/favicon-16.png" rel="icon" sizes="16x16" type="image/png"/>
<link href="/apple-touch-icon.png" rel="apple-touch-icon"/>
{ld_block}{FONT_LINKS}
<style>
{SHARED_CSS}
  .use-block {{
    margin-top: 40px;
    padding-top: 14px;
    border-top: 1px solid var(--border);
    max-width: 720px;
  }}
  .use-block p {{ font-size: 13.5px; line-height: 1.7; margin-bottom: 6px; }}
  .use-block p a {{ border-bottom: 1px solid var(--border); }}
  .use-block p a:hover {{ text-decoration: none; border-bottom-color: var(--fg); }}
  .use-list {{ list-style: none; margin-top: 14px; }}
  .use-list li {{
    display: grid;
    grid-template-columns: 2.5em 1fr max-content max-content max-content;
    gap: 18px;
    align-items: baseline;
    padding: 4px 0;
    font-size: 11px;
    border-top: 1px solid rgba(255,255,255,0.07);
  }}
  .use-n {{ color: var(--fg); }}
  .use-file {{ color: var(--muted); font-size: 10px; font-family: monospace; letter-spacing: 0.04em; }}
  .use-list a, .use-pending {{
    color: var(--muted); font-size: 10px; text-transform: uppercase; letter-spacing: 0.14em;
  }}
  .use-list a:hover {{ color: var(--fg); }}
  .site-header {{ margin-bottom: 28px; }}
  .site-header h1 {{
    font-size: 26px;
    font-weight: 300;
    letter-spacing: -0.01em;
    line-height: 1.2;
    margin-bottom: 4px;
  }}
  .site-header .state {{
    font-size: 11px;
    font-weight: 400;
    text-transform: uppercase;
    letter-spacing: 0.2em;
    color: var(--muted);
  }}
  .site-header .agency {{ font-size: 12px; font-weight: 300; color: var(--fg); margin-top: 6px; }}
  .site-header .rec-updated {{ font-size: 11px; font-weight: 300; color: var(--muted); margin-top: 4px; }}
  .site-header .summary {{ font-size: 15px; font-weight: 300; line-height: 1.55; color: var(--fg); max-width: 62ch; margin: 16px 0 0; }}
{STATUS_CSS}
  .sources summary {{ cursor: pointer; list-style: none; }}
  .sources summary::-webkit-details-marker {{ display: none; }}
  .sources summary::after {{ content: ' +'; }}
  .sources[open] summary::after {{ content: ''; }}
  .sources ol {{ margin: 4px 0 0 18px; font-size: 12px; font-weight: 300; line-height: 1.6; color: var(--muted); }}
  .sources li {{ margin-bottom: 8px; overflow-wrap: anywhere; }}
  .sources a, .rec-correct a {{ color: var(--fg); border-bottom: 1px solid var(--border); }}
  .sources a:hover, .rec-correct a:hover {{ text-decoration: none; border-bottom-color: var(--fg); }}
  .site-layout {{
    display: grid;
    grid-template-columns: 1fr;
    gap: 32px;
  }}
  .site-record {{ align-content: start; }}
  .rec-section {{
    border-top: 1px solid var(--border);
    padding-top: 14px;
    margin-bottom: 18px;
  }}
  .rec-label {{
    font-size: 10px;
    font-weight: 500;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: var(--muted);
    margin-bottom: 8px;
  }}
  .rec-glossary-link {{
    text-transform: none;
    letter-spacing: normal;
    font-weight: 300;
    color: var(--muted);
    border-bottom: 1px solid var(--border);
    margin-left: 8px;
  }}
  .rec-glossary-link:hover {{ color: var(--fg); border-bottom-color: var(--fg); }}
  .rec-section p {{
    font-size: 13.5px;
    font-weight: 300;
    line-height: 1.7;
  }}
  .geo-era-row {{ display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }}
  .geo-swatch {{ width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; }}
  .geo-era-name {{ font-size: 14px; font-weight: 300; }}
  .geo-mya {{ font-size: 11px; font-weight: 300; color: var(--muted); margin-left: auto; letter-spacing: 0.04em; }}
  .geo-bar-wrap {{ position: relative; height: 3px; background: rgba(255,255,255,0.08); margin-bottom: 8px; border-radius: 2px; }}
  .geo-bar-fill {{ position: absolute; right: 0; top: 0; height: 100%; border-radius: 2px; }}
  .geo-prose {{ color: var(--fg); }}
  .photo-pane {{ min-width: 0; }}
  .photo-scroll {{
    display: flex; flex-direction: column; gap: 16px;
    overflow-y: auto; min-height: 0; flex: 1;
    scrollbar-width: thin; scrollbar-color: rgba(255,255,255,0.18) transparent;
  }}
  .photo-scroll::-webkit-scrollbar {{ width: 6px; }}
  .photo-scroll::-webkit-scrollbar-thumb {{ background: rgba(255,255,255,0.18); }}
  .ph {{ background: #1f1f1f; flex-shrink: 0; }}
  .ph a {{ display: block; width: 100%; }}
  .ph img {{
    width: 100%; height: auto; display: block;
    filter: grayscale(100%);
    opacity: 0.92;
    transition: opacity 0.15s;
  }}
  .ph:hover img {{ opacity: 1; }}
  .ph figcaption {{ display: none; }}
  .photo-foot {{
    flex-shrink: 0;
    padding-top: 12px;
    margin-top: 4px;
    border-top: 1px solid var(--border);
    display: flex;
    justify-content: flex-end;
  }}
  .plb-view-all {{
    font-family: inherit; font-size: 10px; font-weight: 400;
    letter-spacing: 0.14em; text-transform: uppercase;
    color: var(--muted); background: none; border: none;
    cursor: pointer; padding: 0;
  }}
  .plb-view-all:hover {{ color: var(--fg); }}
  .obs-header {{
    padding: 10px 0 4px 0;
  }}
  .obs-header:first-child {{ padding-top: 0; }}
  .obs-date {{
    font-size: 10px;
    text-transform: uppercase;
    letter-spacing: 0.14em;
    color: var(--muted);
    display: block;
  }}
  .obs-notes {{
    font-size: 12px;
    font-weight: 300;
    color: var(--fg);
    margin-top: 4px;
    line-height: 1.6;
  }}
  .site-nav {{
    margin-top: 40px;
    padding-top: 12px;
    border-top: 1px solid var(--border);
    display: flex;
    justify-content: space-between;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.14em;
    color: var(--muted);
    flex-wrap: wrap;
    gap: 8px;
  }}
  @media (min-width: 720px) {{
    .site-layout {{ grid-template-columns: 360px 1fr; gap: 48px; align-items: start; }}
    .photo-pane {{ position: sticky; top: 24px; height: calc(100vh - 48px); display: flex; flex-direction: column; }}
  }}
  @media (min-width: 1148px) {{
    .site-layout {{ grid-template-columns: 7fr 15fr; }}
  }}
  @media (max-width: 719px) {{
    .photo-pane {{ order: -1; display: flex; flex-direction: column; }}
    .photo-scroll {{ max-height: 70vh; }}
  }}
</style>
</head>
<body>
<div class="page">
<header>
  <div class="logotype"><a href="../index.html">Public Lands Institute</a></div>
  <nav class="header-nav">
    <a href="../index.html">Map</a>
    <a href="../photographs.html">Images</a>
    <a href="../archive.html">Archive</a>
    <a href="../about.html">About</a>
    <a href="../contribute.html">Contribute</a>
    <a href="../press.html">Press</a>
  </nav>
</header>
<div class="divider"></div>
<div class="site-header">
  <h1>{name}</h1>
  <div class="state">{state}</div>
{agency_html}{updated_html}{summary_html}</div>
<div class="site-layout">
  <aside class="site-record">
{sections}  </aside>
  <div class="photo-pane">
    <div class="photo-scroll">
{images_html}    </div>
    <div class="photo-foot">
      <button class="plb-view-all">{view_all_label}</button>
    </div>
  </div>
</div>
{use_block}<nav class="site-nav">
  {nav_prev}
  {nav_next}
</nav>
<footer>
  <span>Public Lands Institute · fiscally sponsored by <a href="../support/">CENTER</a>, a 501(c)(3)</span>
  <span>CC0 Public Domain</span>
  <span><a href="../prospective.html">Prospective sites</a> · <a href="../changes.html">Status changes</a> · <a href="../contribute.html">Contribute</a> · <a href="../use.html">Use</a> · <a href="../glossary.html">Glossary</a> · <a href="../press.html">Press</a> · <a href="../support/">Support</a></span>
</footer>
</div>
<script src="{lightbox_src('../')}"></script>
</body>
</html>'''


# ── photographs.html ───────────────────────────────────────────────────────────

def make_gallery_page(all_sites, photos, meta=None):
    """Visual feed of every image grouped into per-park sections.
    Sections default to most-recent order; a client-side toggle re-sorts
    alphabetically. Reuses js/lightbox.js via the shared <figure> markup."""
    meta = meta or {}
    ld_objects = []
    groups = []
    for site in all_sites:
        slug = site['slug']
        imgs = []
        for img in image_records(slug, photos.get(slug, [])):
            thumb = f'thumbs/{slug}/{img["camera_filename"]}'
            if not os.path.exists(thumb):
                continue
            imgs.append({'img': img, 'thumb': thumb})
        if not imgs:
            continue
        # Newest image first within a park
        imgs.sort(key=lambda e: e['img'].get('date') or '', reverse=True)
        dates = [e['img'].get('date') for e in imgs if e['img'].get('date')]
        recent = max(dates) if dates else ''
        groups.append({'site': site, 'imgs': imgs, 'recent': recent})
    # Default order: most recently photographed park first
    groups.sort(key=lambda g: g['recent'], reverse=True)

    # Same helper as about/support, scoped to the images this feed actually renders
    gallery = site_counts([g['site'] for g in groups],
                          {g['site']['slug']: [{'thumb': e['thumb']} for e in g['imgs']]
                           for g in groups})
    total = gallery['photographs']
    n_sites = gallery['sites']
    states = sorted({g['site']['state'] for g in groups}, key=lambda s: STATE_NAMES.get(s, s))
    state_opts = ''.join(f'<option value="{s}">{STATE_NAMES.get(s, s)}</option>' for s in states)

    sections = ''
    for g in groups:
        site = g['site']
        name, slug = site['name'], site['slug']
        date_label = format_obs_date(g['recent'][:7]) if g['recent'] else ''
        agency = meta.get(slug, {}).get('agency', '')
        n_site = len(photos.get(slug, []))
        figs = ''
        for e in g['imgs']:
            img = e['img']
            caption = f'{name} {img["caption_index"]}'
            alt = esc(image_alt(site, agency, img['caption_index'], img['date'], img['desc']))
            obj = image_object(site, agency, img, n_site, f'{SITE_URL}/sites/{slug}.html#use')
            obj['thumbnailUrl'] = f'{SITE_URL}/{e["thumb"]}'
            ld_objects.append(obj)
            date_str = img['date'] or ''
            meta_caption = caption + (f' · {date_str}' if date_str else '')
            tif_attr = f' data-tif="{img["tif_url"]}"' if img['tif_url'] else ''
            commons_attr = f' data-commons="{img["commons_page"]}"' if img['commons_page'] else ''
            raw_attr = f' data-raw="{img["raw"]}"' if img['raw'] else ''
            xmp_attr = f' data-xmp="{img["xmp"]}"' if img['xmp'] else ''
            figs += f'''      <figure class="feed-fig"{tif_attr}{commons_attr}{raw_attr}{xmp_attr}>
        <a class="feed-link" href="{img['jpg']}" download title="{caption}"><img class="feed-img" src="{e['thumb']}" data-full="{img['jpg']}" alt="{alt}" loading="lazy"/></a>
        <span class="caption-title" style="display:none">{meta_caption}</span>
        <span class="caption-filename" style="display:none">{img['camera_filename']}</span>
      </figure>
'''
        meta_suffix = f' · {date_label}' if date_label else ''
        sections += f'''  <section class="feed-park" data-name="{name.lower()}" data-recent="{g['recent']}" data-state="{site['state']}">
    <div class="feed-park-head">
      <a class="feed-park-name" href="sites/{slug}.html">{name}</a>
      <span class="feed-park-meta">{site['state']}{meta_suffix}</span>
    </div>
    <div class="feed-grid">
{figs}    </div>
  </section>
'''
    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<!-- Google tag (gtag.js) -->
<script async src="https://www.googletagmanager.com/gtag/js?id=G-TMR79M95R4"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{dataLayer.push(arguments);}}
  gtag('js', new Date());
  gtag('config', 'G-TMR79M95R4');
</script>
<meta charset="utf-8"/>
<title>Images · Public Lands Institute</title>
<meta content="width=device-width, initial-scale=1" name="viewport"/>
<meta content="index, follow" name="robots"/>
<meta content="A visual index of American public lands, grouped by site. CC0 Public Domain." name="description"/>
<meta property="og:title" content="Images · Public Lands Institute"/>
<meta property="og:description" content="A visual index of American public lands, grouped by site. CC0 Public Domain."/>
<meta property="og:type" content="website"/>
<meta property="og:url" content="https://publiclandsinstitute.net/photographs.html"/>
<meta property="og:site_name" content="Public Lands Institute"/>
<meta property="og:image" content="https://publiclandsinstitute.net/img/cards/site.jpg"/>
<meta property="og:image:width" content="1200"/>
<meta property="og:image:height" content="630"/>
<meta name="twitter:card" content="summary_large_image"/>
<link href="https://publiclandsinstitute.net/photographs.html" rel="canonical"/>
<link href="/favicon-32.png" rel="icon" sizes="32x32" type="image/png"/>
<link href="/favicon-16.png" rel="icon" sizes="16x16" type="image/png"/>
<link href="/apple-touch-icon.png" rel="apple-touch-icon"/>
{json_ld(ld_objects)}{FONT_LINKS}
<style>
{SHARED_CSS}
  .feed-intro {{ font-size: 13px; color: var(--muted); margin-bottom: 14px; max-width: 640px; }}
  .feed-controls {{ display: flex; align-items: center; gap: 8px; margin-bottom: 30px; }}
  .feed-sort-label {{ font-size: 10px; text-transform: uppercase; letter-spacing: 0.14em; color: var(--muted); margin-right: 2px; }}
  .feed-sort-btn {{ background: transparent; border: 1px solid var(--border); color: var(--muted); font-family: inherit; font-size: 11px; letter-spacing: 0.08em; padding: 5px 11px; cursor: pointer; transition: border-color 0.2s, color 0.2s; }}
  .feed-sort-btn:hover {{ color: var(--fg); }}
  .feed-sort-btn.active {{ color: var(--fg); border-color: rgba(255,255,255,0.5); }}
  .feed-state-label {{ margin-left: 14px; }}
  .feed-state {{ background: transparent; border: 1px solid var(--border); color: var(--fg); font-family: inherit; font-size: 11px; letter-spacing: 0.04em; padding: 5px 8px; }}
  .feed-state option {{ background: #1a1a1a; }}
  .feed-park {{ margin-bottom: 36px; }}
  .feed-park[hidden] {{ display: none; }}
  .feed-park-head {{ display: flex; align-items: baseline; gap: 12px; border-bottom: 1px solid var(--border); padding-bottom: 8px; margin-bottom: 10px; flex-wrap: wrap; }}
  .feed-park-name {{ font-size: 14px; font-weight: 400; letter-spacing: 0.02em; color: var(--fg); }}
  .feed-park-name:hover {{ text-decoration: underline; }}
  .feed-park-meta {{ font-size: 10px; text-transform: uppercase; letter-spacing: 0.12em; color: var(--muted); }}
  .feed-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); gap: 4px; }}
  .feed-fig {{ background: #1f1f1f; }}
  .feed-link {{ display: block; cursor: zoom-in; }}
  .feed-img {{ width: 100%; aspect-ratio: 3 / 2; object-fit: cover; display: block; filter: grayscale(100%); opacity: 0.9; transition: opacity 0.2s, filter 0.2s; }}
  .feed-link:hover .feed-img {{ opacity: 1; filter: grayscale(0%); }}
  @media (min-width: 720px) {{ .feed-grid {{ grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); }} }}
  @media (max-width: 540px) {{ .feed-grid {{ grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 3px; }} }}
</style>
</head>
<body>
<div class="page">
<h1 class="sr-only">Images</h1>
<header>
  <div class="logotype"><a href="index.html">Public Lands Institute</a></div>
  <nav class="header-nav">
    <a href="index.html">Map</a>
    <a href="photographs.html" class="active">Images</a>
    <a href="archive.html">Archive</a>
    <a href="about.html">About</a>
    <a href="contribute.html">Contribute</a>
    <a href="press.html">Press</a>
  </nav>
</header>
<div class="divider"></div>
<p class="feed-intro">{total} images across {n_sites} sites. Click any image to view full resolution and download. CC0 Public Domain.</p>
<div class="feed-controls">
  <span class="feed-sort-label">Sort</span>
  <button class="feed-sort-btn active" data-sort="recent">Most recent</button>
  <button class="feed-sort-btn" data-sort="alpha">A to Z</button>
  <label class="feed-sort-label feed-state-label" for="feed-state">State</label>
  <select id="feed-state" class="feed-state"><option value="">All states</option>{state_opts}</select>
</div>
<div id="feed-parks">
{sections}</div>
<footer>
  <span>Public Lands Institute · fiscally sponsored by <a href="support/">CENTER</a>, a 501(c)(3)</span>
  <span>CC0 Public Domain</span>
  <span><a href="prospective.html">Prospective sites</a> · <a href="changes.html">Status changes</a> · <a href="contribute.html">Contribute</a> · <a href="use.html">Use</a> · <a href="glossary.html">Glossary</a> · <a href="press.html">Press</a> · <a href="support/">Support</a></span>
</footer>
</div>
<script>
(function() {{
  var container = document.getElementById('feed-parks');
  var sections = Array.prototype.slice.call(container.querySelectorAll('.feed-park'));
  var btns = Array.prototype.slice.call(document.querySelectorAll('.feed-sort-btn'));
  function apply(mode) {{
    var sorted = sections.slice().sort(function(a, b) {{
      if (mode === 'alpha') return a.getAttribute('data-name').localeCompare(b.getAttribute('data-name'));
      return (b.getAttribute('data-recent') || '').localeCompare(a.getAttribute('data-recent') || '');
    }});
    sorted.forEach(function(s) {{ container.appendChild(s); }});
  }}
  var stateSel = document.getElementById('feed-state');
  stateSel.addEventListener('change', function() {{
    var v = stateSel.value;
    sections.forEach(function(s) {{ s.hidden = !!v && s.getAttribute('data-state') !== v; }});
  }});
  btns.forEach(function(btn) {{
    btn.addEventListener('click', function() {{
      btns.forEach(function(b) {{ b.classList.remove('active'); }});
      btn.classList.add('active');
      apply(btn.getAttribute('data-sort'));
    }});
  }});
}})();
</script>
<script src="{lightbox_src()}"></script>
</body>
</html>'''


# ── archive.html ───────────────────────────────────────────────────────────────

def make_archive_page(all_sites, photos):
    rows = ''
    for site in sorted(all_sites, key=lambda s: s['name'].lower()):
        images = image_records(site['slug'], photos.get(site['slug'], []))
        if not images:
            continue
        _search_key = f'{site["name"]} {site["state"]} {STATE_NAMES.get(site["state"], "")}'.rstrip().lower()
        rows += f'<div class="archive-location" data-name="{_search_key}">\n'
        rows += f'  <h2 class="archive-location-name"><a href="sites/{site["slug"]}.html">{site["name"]} · {site["state"]}</a></h2>\n'
        for img in images:
            caption = f'{site["name"]} {img["caption_index"]}'
            date_str = f' &middot; {img["date"]}' if img['date'] else ''
            rows += f'  <div class="archive-item">\n'
            rows += f'    <span class="archive-caption">{caption}{date_str}</span>\n'
            rows += f'    <span class="archive-filename">{img["camera_filename"]}</span>\n'
            if img['tif_url']:
                rows += f'    <a class="archive-download" href="{img["tif_url"]}">TIFF</a>\n'
            else:
                rows += f'    <span class="archive-download" style="visibility:hidden">TIFF</span>\n'
            if img['commons_page']:
                rows += f'    <a class="archive-download" href="{img["commons_page"]}" target="_blank" rel="noopener">Commons</a>\n'
            else:
                rows += f'    <span class="archive-download archive-pending">Uploading</span>\n'
            if img['raw']:
                rows += f'    <a class="archive-download" href="{img["raw"]}" download>Download RAW</a>\n'
            else:
                rows += f'    <span class="archive-download" style="visibility:hidden">Download RAW</span>\n'
            if img['xmp']:
                rows += f'    <a class="archive-download" href="{img["xmp"]}" download>XMP</a>\n'
            else:
                rows += f'    <span class="archive-download" style="visibility:hidden">XMP</span>\n'
            rows += f'  </div>\n'
        rows += '</div>\n'

    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<!-- Google tag (gtag.js) -->
<script async src="https://www.googletagmanager.com/gtag/js?id=G-TMR79M95R4"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{dataLayer.push(arguments);}}
  gtag('js', new Date());
  gtag('config', 'G-TMR79M95R4');
</script>
<meta charset="utf-8"/>
<title>Archive · Public Lands Institute</title>
<meta content="width=device-width, initial-scale=1" name="viewport"/>
<meta content="index, follow" name="robots"/>
<meta content="Full-resolution TIFFs and RAW files from the Public Lands Institute photographic archive. CC0 Public Domain." name="description"/>
<meta property="og:title" content="Archive · Public Lands Institute"/>
<meta property="og:description" content="Full-resolution TIFFs and RAW files from the Public Lands Institute photographic archive. CC0 Public Domain."/>
<meta property="og:type" content="website"/>
<meta property="og:url" content="https://publiclandsinstitute.net/archive.html"/>
<meta property="og:site_name" content="Public Lands Institute"/>
<meta property="og:image" content="https://publiclandsinstitute.net/img/cards/site.jpg"/>
<meta property="og:image:width" content="1200"/>
<meta property="og:image:height" content="630"/>
<meta name="twitter:card" content="summary_large_image"/>
<link href="https://publiclandsinstitute.net/archive.html" rel="canonical"/>
<link href="/favicon-32.png" rel="icon" sizes="32x32" type="image/png"/>
<link href="/favicon-16.png" rel="icon" sizes="16x16" type="image/png"/>
<link href="/apple-touch-icon.png" rel="apple-touch-icon"/>
{FONT_LINKS}
<style>
{SHARED_CSS}
  .archive-intro {{
    font-size: 13px;
    color: var(--muted);
    margin-bottom: 20px;
    max-width: 640px;
  }}
  .archive-intro a {{ color: var(--fg); border-bottom: 1px solid var(--border); }}
  .archive-intro a:hover {{ text-decoration: none; border-bottom-color: var(--fg); }}
  .archive-search {{
    width: 100%;
    max-width: 320px;
    box-sizing: border-box;
    background: rgba(255,255,255,0.04);
    border: 1px solid var(--border);
    color: var(--fg);
    font-family: inherit;
    font-size: 12px;
    font-weight: 300;
    letter-spacing: 0.06em;
    padding: 8px 12px;
    margin-bottom: 28px;
    outline: none;
    transition: border-color 0.2s;
  }}
  .archive-search::placeholder {{ color: var(--muted); letter-spacing: 0.12em; text-transform: uppercase; font-size: 11px; }}
  .archive-search:focus {{ border-color: rgba(255,255,255,0.45); }}
  .archive-noresults {{ color: var(--muted); font-size: 12px; padding: 12px 0; }}
  .archive-noresults[hidden] {{ display: none; }}
  .archive-location {{
    border-top: 1px solid var(--border);
    padding: 16px 0 8px 0;
  }}
  .archive-location-name {{
    font-size: 11px;
    font-weight: 500;
    text-transform: uppercase;
    letter-spacing: 0.18em;
    margin-bottom: 10px;
  }}
  .archive-item {{
    display: grid;
    grid-template-columns: 1fr max-content max-content max-content max-content max-content;
    gap: 24px;
    align-items: baseline;
    padding: 4px 0;
    font-size: 11px;
    border-top: 1px solid rgba(255,255,255,0.07);
  }}
  .archive-caption {{ color: var(--fg); letter-spacing: 0.04em; }}
  .archive-filename {{
    color: var(--muted);
    font-size: 10px;
    letter-spacing: 0.04em;
    font-family: monospace;
  }}
  .archive-download {{
    color: var(--muted);
    font-size: 10px;
    text-transform: uppercase;
    letter-spacing: 0.14em;
    white-space: nowrap;
  }}
  .archive-pending {{
    border: 1px solid rgba(200,144,74,0.5);
    padding: 2px 8px;
  }}
  @media (max-width: 540px) {{
    .archive-item {{ grid-template-columns: 1fr max-content max-content max-content max-content; gap: 12px; }}
    .archive-filename {{ display: none; }}
  }}
</style>
</head>
<body>
<div class="page">
<h1 class="sr-only">Archive</h1>
<header>
  <div class="logotype"><a href="index.html">Public Lands Institute</a></div>
  <nav class="header-nav">
    <a href="index.html">Map</a>
    <a href="photographs.html">Images</a>
    <a href="archive.html" class="active">Archive</a>
    <a href="about.html">About</a>
    <a href="contribute.html">Contribute</a>
    <a href="press.html">Press</a>
  </nav>
</header>
<div class="divider"></div>
<p class="archive-intro">All photographs are dedicated to the Public Domain under the Creative Commons CC0 license. Full-resolution TIFFs and RAW files are available for download below.</p>
<p class="archive-intro">The site index is also open data, CC0: <a href="{OPEN_DATA_GEOJSON}">GeoJSON</a> · <a href="{OPEN_DATA_CSV}">CSV</a>, with each site's agency, acreage, page, and Commons and Internet Archive links.</p>
<input id="archive-search" class="archive-search" type="text" placeholder="Filter by site or state" autocomplete="off" spellcheck="false">
<p id="archive-noresults" class="archive-noresults" hidden>No sites match your search.</p>
{rows}
<footer>
  <span>Public Lands Institute · fiscally sponsored by <a href="support/">CENTER</a>, a 501(c)(3)</span>
  <span>CC0 Public Domain</span>
  <span><a href="prospective.html">Prospective sites</a> · <a href="changes.html">Status changes</a> · <a href="contribute.html">Contribute</a> · <a href="use.html">Use</a> · <a href="glossary.html">Glossary</a> · <a href="press.html">Press</a> · <a href="support/">Support</a></span>
</footer>
</div>
<script>
(function() {{
  var input = document.getElementById('archive-search');
  var locations = Array.prototype.slice.call(document.querySelectorAll('.archive-location'));
  var noResults = document.getElementById('archive-noresults');
  input.addEventListener('input', function() {{
    var q = input.value.trim().toLowerCase();
    var shown = 0;
    locations.forEach(function(loc) {{
      var match = !q || loc.getAttribute('data-name').indexOf(q) !== -1;
      loc.style.display = match ? '' : 'none';
      if (match) shown++;
    }});
    noResults.hidden = shown > 0;
  }});
}})();
</script>
</body>
</html>'''


# ── about.html (stats sentence only) ──────────────────────────────────────────

STATS_RE = re.compile(
    r'The index currently holds \d[\d,]* sites across \d[\d,]* states, '
    r'documented in \d[\d,]* photographs')


def update_about_stats(all_sites, photos):
    """Rewrite the stats sentence in about.html in place, from site_counts()."""
    c = site_counts(all_sites, photos)
    sentence = (f'The index currently holds {c["sites"]} sites across {c["states"]} states, '
                f'documented in {c["photographs"]} photographs')
    with open('about.html') as f:
        html = f.read()
    new_html, n = STATS_RE.subn(sentence, html)
    if n != 1:
        raise RuntimeError(f'about.html stats sentence: expected 1 match, found {n}')
    if new_html != html:
        with open('about.html', 'w') as f:
            f.write(new_html)
    return new_html != html


# ── contribute.html (counts line only) ───────────────────────────────────────────

SUPPORT_COUNTS_RE = re.compile(
    r'\d[\d,]* sites, \d[\d,]* states, \d[\d,]* photographs, '
    r'\d+\.\d million acres')


def update_support_counts(all_sites, photos):
    """Rewrite the counts line in contribute.html in place, from counts_line()."""
    line = counts_line(all_sites, photos)
    with open('contribute.html') as f:
        html = f.read()
    new_html, n = SUPPORT_COUNTS_RE.subn(line, html)
    if n != 1:
        raise RuntimeError(f'contribute.html counts line: expected 1 match, found {n}')
    if new_html != html:
        with open('contribute.html', 'w') as f:
            f.write(new_html)
    return new_html != html


# ── Marked regions in hand-maintained pages ───────────────────────────────────
# index.html, about.html and contribute.html carry build-owned spans between
# <!--pli:NAME--> and <!--/pli:NAME--> comments; build.py rewrites only those.

def replace_marked(html, name, content, page):
    rx = re.compile(r'(<!--pli:%s-->).*?(<!--/pli:%s-->)' % (name, name), re.S)
    new, n = rx.subn(lambda m: m.group(1) + content + m.group(2), html)
    if n != 1:
        raise RuntimeError(f'{page}: expected 1 <!--pli:{name}--> region, found {n}')
    return new


def update_marked(page, regions):
    with open(page) as f:
        html = f.read()
    new = html
    for name, content in regions.items():
        new = replace_marked(new, name, content, page)
    if new != html:
        with open(page, 'w') as f:
            f.write(new)
    return new != html


def short_description(all_sites, photos):
    """The project's short description with computed figures (press page,
    map intro, press kit README)."""
    c = site_counts(all_sites, photos)
    return ('The Public Lands Institute is an ongoing photographic index of American public lands '
            f'by the artist Jordan Tate. Since 2025 it has documented {c["sites"]} sites in '
            f'{c["states"]} states, managed by {c["agencies"]} agencies and covering about '
            f'{c["acres_m"]} million acres, from national parks to state forests, county preserves, '
            'reservoirs, and former nuclear and military sites. Every photograph is dedicated to the '
            'public domain under CC0, with full-resolution files on Wikimedia Commons and the '
            'Internet Archive. Each site record pairs the photographs with geology, ecology, '
            'Indigenous territorial history, and a shadow history of how the land became public '
            'and what happened on it.')


def index_updated_line():
    d = index_updated()
    return f'Index updated <time datetime="{d}">{long_date(d)}</time>.'


def update_index_intro(all_sites, photos):
    d = index_updated()
    text = (f'{short_description(all_sites, photos)} '
            f'<span class="intro-asof">As of <time datetime="{d}">{long_date(d)}</time>.</span>')
    return update_marked('index.html', {'intro': text})


def update_about_extras(all_sites, photos):
    """Index-updated line and the Dataset JSON-LD on about.html."""
    ld = json_ld([open_data_dataset(all_sites, photos, date_modified=index_updated())])
    return update_marked('about.html', {'updated': index_updated_line(), 'dataset': '\n' + ld})


def update_contribute_extras():
    return update_marked('contribute.html', {'updated': index_updated_line()})


# ── use.html ───────────────────────────────────────────────────────────────────

CAPTION_FORMAT = '[Site name], [State]. Photograph: Jordan Tate / Public Lands Institute (CC0).'
PRESS_PATH = 'press.json'


def load_press():
    try:
        with open(PRESS_PATH) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


COMMONS_CATEGORY_URL = 'https://commons.wikimedia.org/wiki/Category:Public_Lands_Institute'
IA_SEARCH_URL = 'https://archive.org/search?query=creator%3A%22Public+Lands+Institute%22'
OPEN_DATA_GEOJSON = 'data/pli-sites.geojson'
OPEN_DATA_CSV = 'data/pli-sites.csv'


def open_data_dataset(all_sites, photos, date_modified=None):
    """schema.org Dataset for the open site index, for Google Dataset Search.
    dateModified is the index-updated date (last data commit), so it changes
    only when the data does."""
    c = site_counts(all_sites, photos)
    ds = {
        '@type': 'Dataset',
        'name': 'Public Lands Institute site index',
        'description': (f'Open index of the {c["sites"]} public land sites in the Public Lands '
                        f'Institute photographic index, across {c["states"]} US states: one record '
                        'per site with its name, state, managing agency, agency type, acreage, '
                        'coordinates, number of photographs, site page, and links to the '
                        'public domain image files on Wikimedia Commons and the Internet Archive.'),
        'url': f'{SITE_URL}/use.html',
        'license': CC0_URL,
        'isAccessibleForFree': True,
        'creator': [{'@type': 'Person', 'name': CREATOR_NAME},
                    {'@type': 'Organization', 'name': CREDIT_TEXT, 'url': f'{SITE_URL}/'}],
        'keywords': ['public lands', 'protected areas', 'national parks', 'state parks',
                     'nature preserves', 'wildlife refuges', 'land management agencies',
                     'photography', 'United States'],
        'spatialCoverage': {'@type': 'Place', 'name': 'United States'},
        'distribution': [
            {'@type': 'DataDownload', 'encodingFormat': 'application/geo+json',
             'contentUrl': f'{SITE_URL}/{OPEN_DATA_GEOJSON}'},
            {'@type': 'DataDownload', 'encodingFormat': 'text/csv',
             'contentUrl': f'{SITE_URL}/{OPEN_DATA_CSV}'},
        ],
    }
    if date_modified:
        ds['dateModified'] = date_modified
    return ds


def make_use_page(all_sites, photos):
    """Site-wide reuse terms. The counts line comes from counts_line(), the
    same figures as contribute.html."""
    counts = counts_line(all_sites, photos)
    frame = ''
    if FRAME_REQUEST_EMAIL:
        frame = (f' For a specific frame at a specific size, write to '
                 f'<a href="mailto:{FRAME_REQUEST_EMAIL}">{FRAME_REQUEST_EMAIL}</a>.')
    note = (f'<a href="mailto:{USE_REPORT_EMAIL}?subject=Where%20a%20PLI%20image%20was%20used">a note saying where</a>'
            if USE_REPORT_EMAIL else 'a note saying where')
    sites_by_slug = {x['slug']: x for x in all_sites}
    in_use = sorted(load_press().get('in_use', []), key=lambda e: e.get('date', ''), reverse=True)
    in_use_html = ''
    if in_use:
        items = ''
        for e in in_use:
            outlet = esc(e.get('outlet', ''))
            outlet = f'<a href="{esc(e["url"])}" target="_blank" rel="noopener">{outlet}</a>' if e.get('url') else outlet
            site = sites_by_slug.get(e.get('site_slug', ''))
            where = f', <a href="sites/{site["slug"]}.html">{esc(site["name"])}</a>' if site else ''
            when = f', {long_date(e["date"])}' if e.get('date') else ''
            items += f'    <li>{outlet}{where}{when}</li>\n'
        in_use_html = f'''
  <h2 id="in-use">In use</h2>
  <ul class="in-use">
{items}  </ul>
'''
    desc = ('Every Public Lands Institute photograph is in the public domain under CC0 1.0: '
            'reuse terms, credit, and where to download full-resolution TIFFs and raw files.')
    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<!-- Google tag (gtag.js) -->
<script async src="https://www.googletagmanager.com/gtag/js?id=G-TMR79M95R4"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{dataLayer.push(arguments);}}
  gtag('js', new Date());
  gtag('config', 'G-TMR79M95R4');
</script>
<meta charset="utf-8"/>
<title>Using these images · Public Lands Institute</title>
<meta content="width=device-width, initial-scale=1" name="viewport"/>
<meta content="index, follow" name="robots"/>
<meta content="{desc}" name="description"/>
<meta property="og:title" content="Using these images · Public Lands Institute"/>
<meta property="og:description" content="{desc}"/>
<meta property="og:type" content="website"/>
<meta property="og:url" content="{SITE_URL}/use.html"/>
<meta property="og:site_name" content="Public Lands Institute"/>
<meta property="og:image" content="{SITE_URL}/img/cards/site.jpg"/>
<meta property="og:image:width" content="1200"/>
<meta property="og:image:height" content="630"/>
<meta name="twitter:card" content="summary_large_image"/>
<link href="{SITE_URL}/use.html" rel="canonical"/>
{json_ld([open_data_dataset(all_sites, photos, date_modified=index_updated())])}
<link href="/favicon-32.png" rel="icon" sizes="32x32" type="image/png"/>
<link href="/favicon-16.png" rel="icon" sizes="16x16" type="image/png"/>
<link href="/apple-touch-icon.png" rel="apple-touch-icon"/>
{FONT_LINKS}
<style>
{SHARED_CSS}
  .about-body {{ max-width: 760px; }}
  .about-body h2 {{
    font-size: 11px; font-weight: 500; text-transform: uppercase;
    letter-spacing: 0.18em; color: var(--muted); margin: 36px 0 10px 0;
  }}
  .about-body h2:first-of-type {{ margin-top: 0; }}
  .about-body p {{ font-size: 14px; line-height: 1.7; margin-bottom: 14px; }}
  .about-body a {{ border-bottom: 1px solid var(--border); }}
  .about-body a:hover {{ text-decoration: none; border-bottom-color: var(--fg); }}
  .support-counts {{ font-size: 13px; color: var(--muted); margin-bottom: 14px; }}
  .caption-format {{ font-family: monospace; font-size: 12.5px; color: var(--fg); }}
  .in-use {{ list-style: none; font-size: 14px; line-height: 1.7; }}
</style>
</head>
<body>
<div class="page">
<h1 class="sr-only">Using these images</h1>
<header>
  <div class="logotype"><a href="index.html">Public Lands Institute</a></div>
  <nav class="header-nav">
    <a href="index.html">Map</a>
    <a href="photographs.html">Images</a>
    <a href="archive.html">Archive</a>
    <a href="about.html">About</a>
    <a href="contribute.html">Contribute</a>
    <a href="press.html">Press</a>
  </nav>
</header>
<div class="divider"></div>
<div class="about-body">
  <p class="support-counts">{counts}. {index_updated_line()}</p>

  <h2>Using these images</h2>
  <p>Every photograph in the Public Lands Institute is released into the public domain under <a href="{CC0_URL}" target="_blank" rel="noopener">CC0 1.0</a>. You may copy, crop, print, publish and adapt them for any purpose, commercial or not, without asking permission or paying a fee. Credit is not required. If you would like to credit the work, use: Jordan Tate / Public Lands Institute.</p>
  <p>Suggested caption format:</p>
  <p class="caption-format">{esc(CAPTION_FORMAT)}</p>
  <p>Full-resolution TIFFs for every image are on <a href="{COMMONS_CATEGORY_URL}" target="_blank" rel="noopener">Wikimedia Commons</a>, and the original raw camera files, which are in color, are on the <a href="{IA_SEARCH_URL}" target="_blank" rel="noopener">Internet Archive</a> with their XMP sidecars. Both are linked from each photograph's entry on its site page and in the <a href="archive.html">archive</a>.{frame}</p>
  <p>Park friends groups, conservation organizations, journalists, teachers and Wikipedia editors use PLI images. If you publish one, {note} helps the project track its reach.</p>
{in_use_html}
  <h2>Open data</h2>
  <p>The site index is published as open data under CC0: <a href="{OPEN_DATA_GEOJSON}">GeoJSON</a> and <a href="{OPEN_DATA_CSV}">CSV</a>, one row per site with its agency, acreage, page, and Commons and Internet Archive links.</p>
</div>
<footer>
  <span>Public Lands Institute · fiscally sponsored by <a href="support/">CENTER</a>, a 501(c)(3)</span>
  <span>CC0 Public Domain</span>
  <span><a href="prospective.html">Prospective sites</a> · <a href="changes.html">Status changes</a> · <a href="contribute.html">Contribute</a> · <a href="use.html">Use</a> · <a href="glossary.html">Glossary</a> · <a href="press.html">Press</a> · <a href="support/">Support</a></span>
</footer>
</div>
</body>
</html>'''


# ── press.html + img/press/ ────────────────────────────────────────────────────
# Source: press.json (images, coverage, in_use) plus the computed figures.
# Press JPEGs are 3000 px on the long edge, made from the TIFF masters in
# img/full/<slug>/ with every metadata tag copied over by exiftool. img/ is not
# in the HTML deploy, so img/press/ ships with the image workflow.

PRESS_DIR = 'img/press'
PRESS_ZIP = f'{PRESS_DIR}/pli-press-images.zip'
PRESS_KIT = f'{PRESS_DIR}/pli-press-kit.pdf'
PRESS_KIT_LONG_EDGE = 2400
PRESS_LONG_EDGE = 3000
PRESS_CARD = 'img/cards/press.jpg'
PROJECT_START = '2025'
COMMONS_UPLOAD_LOG = '../pli-commons/upload_log.json'
CREDIT_LINE = 'Jordan Tate / Public Lands Institute'

# Prior-use sites named in the press text: each is named only if its slug is in
# sites.json and its record text still contains the phrase that supports it.
PRIOR_USE_SITES = [
    ('fernald-preserve', 'uranium', 'was a uranium processing plant for nuclear weapons'),
    ('big-oaks-national-wildlife-refuge', 'Jefferson Proving Ground', 'is the former Jefferson Proving Ground'),
    ('charlestown-state-park', 'smokeless powder plant',
     "lies on the riverfront of what was the world's largest smokeless powder plant"),
]


def prior_use_sentence(all_sites):
    by_slug = {s['slug']: s for s in all_sites}
    parts = []
    for slug, needle, phrase in PRIOR_USE_SITES:
        s = by_slug.get(slug)
        if s and needle.lower() in ' '.join(str(v) for v in s.values()).lower():
            parts.append(f'{s["name"]} {phrase}')
    if not parts:
        return ''
    if len(parts) == 1:
        return parts[0]
    return ', '.join(parts[:-1]) + (',' if len(parts) > 2 else '') + ' and ' + parts[-1]


def commons_file_count(photos):
    """Files in the Commons upload log that are still in the index (photos.json
    f values), or None when the log is unavailable."""
    try:
        with open(COMMONS_UPLOAD_LOG) as f:
            log = json.load(f)
    except (OSError, ValueError):
        return None
    logged = {e.get('commons_filename') for e in log if isinstance(e, dict)}
    current = {e.get('f') for entries in photos.values() for e in entries}
    return len((logged - {None}) & current)


def press_items(all_sites, photos, meta, press):
    """Resolved press.json images: site, photos.json entry and file paths.
    Entries naming a missing site or frame are skipped with a notice."""
    by_slug = {s['slug']: s for s in all_sites}
    items = []
    for ref in press.get('images', []):
        slug, cam = ref.get('slug'), ref.get('file')
        site = by_slug.get(slug)
        entry = next((e for e in photos.get(slug, []) if camera_filename(e) == cam), None)
        if not site or not entry:
            print(f'  notice: press.json image {slug}/{cam} not found, skipped')
            continue
        stem = os.path.splitext(cam)[0]
        items.append({
            'site': site, 'entry': entry, 'cam': cam,
            # press.json may give a shorter agency line for press captions.
            'agency': ref.get('agency') or meta.get(slug, {}).get('agency', ''),
            'src': f'img/full/{slug}/{stem}.tif',
            'jpg': f'{PRESS_DIR}/pli-{slug}-{stem.lstrip("_")}.jpg',
            # Name inside the zip: PLI_<slug>_<camera filename>, so an editor can
            # tell the files apart after unzipping.
            'zip_name': f'PLI_{slug}_{cam}',
            'view': f'img/jpg/{slug}/{cam}',
        })
    return items


def make_press_jpeg(src, dst):
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    with Image.open(src) as im:
        icc = im.info.get('icc_profile')
        im = im.convert('RGB')
        im.thumbnail((PRESS_LONG_EDGE, PRESS_LONG_EDGE), Image.LANCZOS)
        kw = {'quality': 90, 'subsampling': 0}
        if icc:
            kw['icc_profile'] = icc
        im.save(dst, 'JPEG', **kw)
    # Copy every tag from the master (EXIF, IPTC, XMP); nothing is stripped.
    subprocess.run(['exiftool', '-q', '-q', '-overwrite_original', '-TagsFromFile', src,
                    '-all:all', '-unsafe', dst], check=True)


def make_press_assets(items, readme_text, kit_fn):
    """Press JPEGs, the press kit PDF (kit_fn() returns its bytes once the
    JPEGs exist), the zip, and the 1200x630 card. Returns a list of notes."""
    from PIL import Image
    import zipfile
    os.makedirs(PRESS_DIR, exist_ok=True)
    notes = []
    for it in items:
        if not os.path.exists(it['src']):
            notes.append(f'missing TIFF master {it["src"]}; no press JPEG')
            continue
        if (not os.path.exists(it['jpg'])
                or os.path.getmtime(it['jpg']) < os.path.getmtime(it['src'])):
            make_press_jpeg(it['src'], it['jpg'])
            notes.append(f'made {it["jpg"]}')
    made = [it for it in items if os.path.exists(it['jpg'])]
    kit = kit_fn()
    old = open(PRESS_KIT, 'rb').read() if os.path.exists(PRESS_KIT) else None
    if old != kit:
        with open(PRESS_KIT, 'wb') as f:
            f.write(kit)
        notes.append(f'wrote {PRESS_KIT} ({len(kit) / 1_000_000:.1f} MB)')
    # Zip with fixed timestamps so it is byte-identical when nothing changed.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        info = zipfile.ZipInfo('README.txt', date_time=(2025, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, readme_text)
        for it in made:
            info = zipfile.ZipInfo(it['zip_name'], date_time=(2025, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED
            with open(it['jpg'], 'rb') as f:
                z.writestr(info, f.read())
        info = zipfile.ZipInfo(os.path.basename(PRESS_KIT), date_time=(2025, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_STORED
        z.writestr(info, kit)
    data = buf.getvalue()
    old = open(PRESS_ZIP, 'rb').read() if os.path.exists(PRESS_ZIP) else None
    if old != data:
        with open(PRESS_ZIP, 'wb') as f:
            f.write(data)
        notes.append(f'wrote {PRESS_ZIP} ({len(made)} images)')
    if made:
        # Card from the first press image; rewritten only when its bytes change
        # (a reorder in press.json changes it).
        with Image.open(made[0]['jpg']) as im:
            im = im.convert('RGB')
            scale = max(1200 / im.width, 630 / im.height)
            im = im.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS)
            left, top = (im.width - 1200) // 2, (im.height - 630) // 2
            card = io.BytesIO()
            im.crop((left, top, left + 1200, top + 630)).save(card, 'JPEG', quality=88)
        old = open(PRESS_CARD, 'rb').read() if os.path.exists(PRESS_CARD) else None
        if old != card.getvalue():
            with open(PRESS_CARD, 'wb') as f:
                f.write(card.getvalue())
            notes.append(f'wrote {PRESS_CARD}')
    return notes


def press_facts(all_sites, photos, meta):
    """[(label, value text, value html)] for the fact sheet and README."""
    c = site_counts(all_sites, photos)
    rows = [
        ('Sites documented', str(c['sites'])),
        ('States', str(c['states'])),
        ('Managing agencies', str(c['agencies'])),
        ('Total acreage', f'about {c["acres_m"]} million'),
        ('Photographs', str(c['photographs'])),
    ]
    n = commons_file_count(photos)
    if n is not None:
        rows.append(('Files on Wikimedia Commons', str(n)))
    rows += [('Project start', PROJECT_START), ('License', 'CC0 1.0 Universal')]
    out = [(k, v, esc(v)) for k, v in rows]
    out.append(('Open data', f'{SITE_URL}/{OPEN_DATA_GEOJSON} (GeoJSON), {SITE_URL}/{OPEN_DATA_CSV} (CSV)',
                f'<a href="{OPEN_DATA_GEOJSON}">GeoJSON</a> · <a href="{OPEN_DATA_CSV}">CSV</a>'))
    return out


def press_caption(it):
    site, e = it['site'], it['entry']
    state = STATE_NAMES.get(site['state'], site['state'])
    parts = [site['name'], state]
    if it['agency']:
        parts.append(it['agency'])
    if e.get('d'):
        parts.append(long_date(e['d']))
    return ', '.join(parts)


def long_description(all_sites):
    prior = prior_use_sentence(all_sites)
    p2 = ('Some of the lands in the index became public because cleaning them up was more '
          f'expensive than keeping them; {prior}. ' if prior else '')
    return [
        ('The index treats every site the same way. A county preserve receives the same '
         'documentation as Yellowstone: a set of black-and-white photographs made in whatever '
         'conditions are present on the day, and a structured record drawn from primary sources '
         'such as EPA cleanup files, National Park Service administrative histories, treaty texts, '
         'Royce cession maps, court records, and research-grade iNaturalist observations. The '
         'shadow history field records what standard interpretive materials leave out, including '
         'contamination, eminent domain displacement, segregated Civilian Conservation Corps '
         'labor, and the removal of ancestral remains.'),
        (p2 + 'The project is organized around the managing agency, and it continues through '
         'annual regional field circuits with no planned endpoint.'),
        ('The photographs are released with no rights reserved so that anyone, including '
         'newsrooms, schools, conservation groups, and Wikipedia editors, can use them without '
         'permission or payment. The site data is also published as CC0 GeoJSON and CSV.'),
    ]


ARTIST_BIO = (
    'Jordan Tate is an artist and Professor of Art at the University of Cincinnati, where he is '
    'Head of Photography in the College of Design, Architecture, Art, and Planning. His work has '
    'long examined the systems that shape how we understand the world, among them language, the '
    'photographic apparatus, perception, and the institutions of art, and the Public Lands '
    'Institute extends that inquiry to land and public ownership. He is a Fulbright Fellow, a '
    'finalist for the Aperture Portfolio Prize, and a FOAM Talent runner-up, and his work is held '
    'by the Cincinnati Art Museum, the Columbus Museum of Art, the Museum of Contemporary '
    'Photography, and the Rhizome ArtBase at the New Museum.')


def press_readme(all_sites, photos, meta, items):
    d = index_updated()
    lines = ['PUBLIC LANDS INSTITUTE: PRESS IMAGES', '', short_description(all_sites, photos), '',
             f'FACT SHEET (as of {long_date(d)})']
    lines += [f'{k}: {v}' for k, v, _ in press_facts(all_sites, photos, meta)]
    lines += ['', 'CREDIT AND USE',
              'All photographs are dedicated to the public domain under CC0 1.0 Universal. '
              'No permission or credit is required.',
              f'Suggested credit: {CREDIT_LINE}',
              f'Caption format: {CAPTION_FORMAT}',
              f'If you publish an image, please tell us where: {CONTACT_EMAIL}', '',
              'IMAGES (3000 px on the long edge)']
    for it in items:
        if os.path.exists(it['jpg']):
            lines.append(f'{it["zip_name"]}: {press_caption(it)}. '
                         f'Site record: {SITE_URL}/sites/{it["site"]["slug"]}.html')
    lines += ['', f'Press kit: {os.path.basename(PRESS_KIT)}', f'Press page: {SITE_URL}/press.html', '']
    return '\n'.join(lines)


def make_press_kit(all_sites, photos, meta, press, items):
    """img/press/pli-press-kit.pdf as bytes: a cover page with the short
    description and fact sheet, one press image per page with its caption and
    credit, the long description and artist note, and a page on use. Set in
    Inter (the site typeface, fonts/) and drawn with rl_config.invariant so the
    bytes only change when the content does. Images are downsampled to 2400 px
    on the long edge at JPEG quality 85."""
    from PIL import Image as PILImage
    from reportlab import rl_config
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (BaseDocTemplate, Frame, Image, KeepTogether, PageBreak,
                                    PageTemplate, Paragraph, Spacer, Table, TableStyle)
    from reportlab.lib.fonts import addMapping

    rl_config.invariant = 1
    if 'Inter' not in pdfmetrics.getRegisteredFontNames():
        try:
            pdfmetrics.registerFont(TTFont('Inter', 'fonts/Inter-Regular.ttf'))
            pdfmetrics.registerFont(TTFont('Inter-Bold', 'fonts/Inter-Medium.ttf'))
            for bold in (0, 1):
                for italic in (0, 1):
                    addMapping('Inter', bold, italic, 'Inter-Bold' if bold else 'Inter')
        except Exception:
            pass
    face, bold_face = (('Inter', 'Inter-Bold') if 'Inter' in pdfmetrics.getRegisteredFontNames()
                       else ('Helvetica', 'Helvetica-Bold'))

    page_w, page_h = letter
    margin = 0.85 * inch
    frame_w, frame_h = page_w - 2 * margin, page_h - 2 * margin

    def st(name, size, lead, font=face, space=0, **kw):
        return ParagraphStyle(name, fontName=font, fontSize=size, leading=lead,
                              spaceAfter=space, alignment=TA_LEFT, textColor='black', **kw)
    title = st('title', 24, 29, bold_face, 6)
    sub = st('sub', 11.5, 15, face, 18)
    h2 = st('h2', 13, 17, bold_face, 8, spaceBefore=6)
    body = st('body', 10, 14.5, face, 9)
    small = st('small', 8.5, 12, face, 6)
    cap1 = st('cap1', 10.5, 14, bold_face, 1)
    cap = st('cap', 9.5, 13, face, 1)
    capid = st('capid', 7.5, 10.5, face, 3)
    credit = st('credit', 8.5, 12, face, 0)

    def link(url, text=None):
        return f'<a href="{esc(url)}">{esc(text or url)}</a>'

    d = index_updated()
    facts = []
    for k, v, _ in press_facts(all_sites, photos, meta):
        if k == 'Open data':
            val = (f'{link(f"{SITE_URL}/{OPEN_DATA_GEOJSON}", "GeoJSON")}, '
                   f'{link(f"{SITE_URL}/{OPEN_DATA_CSV}", "CSV")}')
        else:
            val = esc(v)
        facts.append([Paragraph(esc(k), small), Paragraph(val, small)])
    fact_table = Table(facts, colWidths=[1.9 * inch, frame_w - 1.9 * inch], hAlign='LEFT')
    fact_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LINEBELOW', (0, 0), (-1, -1), 0.4, 'black'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
    ]))

    story = [
        Paragraph('Public Lands Institute', title),
        Paragraph('An ongoing photographic index of American public lands by Jordan Tate', sub),
        Paragraph(esc(short_description(all_sites, photos)), body),
        Spacer(1, 8),
        Paragraph('Fact sheet', h2),
        Paragraph(f'As of {long_date(d)}', small),
        fact_table,
        Spacer(1, 18),
        Paragraph(link(SITE_URL, 'publiclandsinstitute.net'), body),
    ]

    credit_line = f'Photograph: {CREDIT_LINE} (CC0)'
    for it in items:
        if not os.path.exists(it['jpg']):
            continue
        site, e = it['site'], it['entry']
        state = STATE_NAMES.get(site['state'], site['state'])
        second = ', '.join(x for x in (it['agency'], long_date(e['d']) if e.get('d') else '') if x)
        ident = esc(it['cam'])
        if e.get('c'):
            ident += ' · ' + link(e['c'])
        caption = [Paragraph(esc(f'{site["name"]}, {state}'), cap1)]
        if second:
            caption.append(Paragraph(esc(second), cap))
        caption += [Paragraph(ident, capid), Paragraph(esc(credit_line), credit)]
        cap_h = sum(p.wrap(frame_w, frame_h)[1] + p.getSpaceAfter() for p in caption) + 14
        with PILImage.open(it['jpg']) as im:
            im = im.convert('RGB')
            im.thumbnail((PRESS_KIT_LONG_EDGE, PRESS_KIT_LONG_EDGE), PILImage.LANCZOS)
            w, h = im.size
            buf = io.BytesIO()
            im.save(buf, 'JPEG', quality=85)
        buf.seek(0)
        scale = min(frame_w / w, (frame_h - cap_h) / h)
        img = Image(buf, width=w * scale, height=h * scale)
        img.hAlign = 'LEFT'
        story += [PageBreak(), KeepTogether([img, Spacer(1, 10), *caption])]

    story += [PageBreak(), Paragraph('About the project', h2)]
    story += [Paragraph(esc(p), body) for p in long_description(all_sites)]
    story += [Spacer(1, 10), Paragraph('About the artist', h2), Paragraph(esc(ARTIST_BIO), body)]

    contact_name = press.get('contact_name') or CREATOR_NAME
    contact_email = press.get('contact_email') or CONTACT_EMAIL
    story += [
        PageBreak(),
        Paragraph('Using these images', h2),
        Paragraph(f'Every photograph is dedicated to the public domain under '
                  f'{link(CC0_URL, "CC0 1.0 Universal")}. No permission is needed and no credit '
                  'is required.', body),
        Paragraph(f'Suggested credit: {esc(CREDIT_LINE)}', body),
        Paragraph(f'Caption format: {esc(CAPTION_FORMAT)}', body),
        Paragraph(f'Full-resolution TIFFs are on Wikimedia Commons and raw files on the Internet '
                  f'Archive; see {link(f"{SITE_URL}/use.html")}. If you publish an image, please '
                  f'email {link("mailto:" + contact_email, contact_email)} with where it appeared.', body),
        Spacer(1, 8),
        Paragraph('Open data', h2),
        Paragraph(f'The site index is published as CC0 GeoJSON '
                  f'({link(f"{SITE_URL}/{OPEN_DATA_GEOJSON}")}) and CSV '
                  f'({link(f"{SITE_URL}/{OPEN_DATA_CSV}")}).', body),
        Spacer(1, 8),
        Paragraph('Contact', h2),
        Paragraph(f'Press inquiries: {esc(contact_name)}, '
                  f'{link("mailto:" + contact_email, contact_email)}', body),
        Paragraph(f'Press page: {link(f"{SITE_URL}/press.html")}', body),
    ]

    def number(canvas, doc):
        canvas.saveState()
        canvas.setFont(face, 8)
        canvas.drawCentredString(page_w / 2, margin / 2, str(doc.page))
        canvas.restoreState()

    out = io.BytesIO()
    doc = BaseDocTemplate(out, pagesize=letter, leftMargin=margin, rightMargin=margin,
                          topMargin=margin, bottomMargin=margin,
                          title='Public Lands Institute Press Kit', author=CREATOR_NAME,
                          subject='Press kit', creator='Public Lands Institute build.py')
    frame = Frame(margin, margin, frame_w, frame_h, leftPadding=0, rightPadding=0,
                  topPadding=0, bottomPadding=0, id='f')
    doc.addPageTemplates([PageTemplate(id='first', frames=[frame]),
                          PageTemplate(id='rest', frames=[frame], onPage=number)])
    story.insert(1, _NextTemplate('rest'))
    doc.build(story)
    return out.getvalue()


def _NextTemplate(name):
    from reportlab.platypus.doctemplate import NextPageTemplate
    return NextPageTemplate(name)


def make_press_page(all_sites, photos, meta, press, items):
    d = index_updated()
    desc_line = ('Press materials for the Public Lands Institute: project descriptions, a fact '
                 'sheet, and selected public domain photographs to download.')
    facts = ''.join(f'    <tr><th scope="row">{esc(k)}</th><td>{h}</td></tr>\n'
                    for k, _, h in press_facts(all_sites, photos, meta))
    long_html = ''.join(f'  <p>{esc(p)}</p>\n' for p in long_description(all_sites))
    grid = ''
    for it in items:
        site, e = it['site'], it['entry']
        links = []
        if os.path.exists(it['jpg']):
            links.append(f'<a href="{it["jpg"]}" download>JPEG (3000 px)</a>')
        if e.get('c'):
            links.append(f'<a href="{esc(e["c"])}" target="_blank" rel="noopener">Full TIFF (Commons)</a>')
        links.append(f'<a href="sites/{site["slug"]}.html">Site record</a>')
        place = f'{site["name"]}, {STATE_NAMES.get(site["state"], site["state"])}'
        desc = (e.get('desc') or '').strip().rstrip('.')
        alt = esc(f'{desc}. {place}' if desc else place)
        grid += (f'    <figure class="press-item">\n'
                 f'      <img src="{it["view"]}" alt="{alt}" loading="lazy"/>\n'
                 f'      <figcaption>{esc(press_caption(it))}<span class="press-links">{" · ".join(links)}</span></figcaption>\n'
                 f'    </figure>\n')
    dl = []
    if os.path.exists(PRESS_KIT):
        dl.append(f'<a href="{PRESS_KIT}" download>Press kit (PDF)</a>')
    if os.path.exists(PRESS_ZIP):
        dl.append(f'<a href="{PRESS_ZIP}" download>All images (ZIP)</a>')
    zip_link = (f'  <p class="press-downloads">{" · ".join(dl)}</p>\n'
                '  <p class="press-note">The zip holds the 3000 px JPEGs, the press kit, and a README '
                'with the description, fact sheet, credit line, and caption format.</p>\n'
                if dl else '')
    portrait = ''
    if os.path.exists(f'{PRESS_DIR}/portrait.jpg'):
        portrait = (f'  <figure class="press-portrait"><img src="{PRESS_DIR}/portrait.jpg" alt="Jordan Tate"/>'
                    f'<figcaption><a href="{PRESS_DIR}/portrait.jpg" download>Download portrait</a></figcaption></figure>\n')
    coverage = sorted(press.get('coverage', []), key=lambda c: c.get('date', ''), reverse=True)
    coverage_html = ''
    if coverage:
        rows = ''
        for c in coverage:
            title = esc(c.get('title', ''))
            if c.get('url'):
                title = f'<a href="{esc(c["url"])}" target="_blank" rel="noopener">{title}</a>'
            when = f', {long_date(c["date"])}' if c.get('date') else ''
            rows += f'    <li>{esc(c.get("outlet", ""))}: {title}{when}</li>\n'
        coverage_html = f'\n  <h2 id="coverage">Coverage</h2>\n  <ul class="press-list">\n{rows}  </ul>\n'
    contact_name = esc(press.get('contact_name') or CREATOR_NAME)
    contact_email = esc(press.get('contact_email') or CONTACT_EMAIL)
    og_image = ''
    if os.path.exists(PRESS_CARD):
        og_image = (f'<meta property="og:image" content="{SITE_URL}/{PRESS_CARD}"/>\n'
                    '<meta property="og:image:width" content="1200"/>\n'
                    '<meta property="og:image:height" content="630"/>\n'
                    '<meta name="twitter:card" content="summary_large_image"/>\n')
    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<!-- Google tag (gtag.js) -->
<script async src="https://www.googletagmanager.com/gtag/js?id=G-TMR79M95R4"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{dataLayer.push(arguments);}}
  gtag('js', new Date());
  gtag('config', 'G-TMR79M95R4');
</script>
<meta charset="utf-8"/>
<title>Press · Public Lands Institute</title>
<meta content="width=device-width, initial-scale=1" name="viewport"/>
<meta content="index, follow" name="robots"/>
<meta content="{desc_line}" name="description"/>
<meta property="og:title" content="Press · Public Lands Institute"/>
<meta property="og:description" content="{desc_line}"/>
<meta property="og:type" content="website"/>
<meta property="og:url" content="{SITE_URL}/press.html"/>
<meta property="og:site_name" content="Public Lands Institute"/>
{og_image}<link href="{SITE_URL}/press.html" rel="canonical"/>
<link href="/favicon-32.png" rel="icon" sizes="32x32" type="image/png"/>
<link href="/favicon-16.png" rel="icon" sizes="16x16" type="image/png"/>
<link href="/apple-touch-icon.png" rel="apple-touch-icon"/>
{FONT_LINKS}
<style>
{SHARED_CSS}
  .about-body {{ max-width: 760px; }}
  .about-body h1 {{ font-size: 26px; font-weight: 300; letter-spacing: -0.01em; line-height: 1.2; margin-bottom: 6px; }}
  .press-lede {{ font-size: 13px; color: var(--muted); margin-bottom: 28px; }}
  .about-body h2 {{
    font-size: 11px; font-weight: 500; text-transform: uppercase;
    letter-spacing: 0.18em; color: var(--muted); margin: 36px 0 10px 0;
  }}
  .about-body p {{ font-size: 14px; line-height: 1.7; margin-bottom: 14px; }}
  .about-body a {{ border-bottom: 1px solid var(--border); }}
  .about-body a:hover {{ text-decoration: none; border-bottom-color: var(--fg); }}
  .asof {{ font-size: 12px; color: var(--muted); margin-bottom: 8px; }}
  .facts {{ border-collapse: collapse; font-size: 13.5px; width: 100%; max-width: 560px; }}
  .facts th, .facts td {{ text-align: left; font-weight: 300; padding: 6px 0; border-top: 1px solid var(--border); vertical-align: baseline; }}
  .facts th {{ color: var(--muted); width: 45%; padding-right: 16px; }}
  .press-grid {{ display: grid; grid-template-columns: 1fr; gap: 28px; margin: 8px 0 20px; }}
  .press-item img {{ width: 100%; height: auto; display: block; background: #1f1f1f; }}
  .press-item figcaption {{ font-size: 12px; line-height: 1.6; color: var(--fg); margin-top: 8px; }}
  .press-links {{ display: block; color: var(--muted); font-size: 10px; text-transform: uppercase; letter-spacing: 0.14em; margin-top: 4px; }}
  .press-links a {{ border-bottom: none; }}
  .press-links a:hover {{ color: var(--fg); }}
  .press-wide {{ max-width: 1200px; }}
  .press-portrait img {{ width: 240px; height: auto; display: block; }}
  .press-portrait figcaption {{ font-size: 11px; margin: 6px 0 14px; }}
  .press-list {{ list-style: none; font-size: 14px; line-height: 1.7; }}
  .caption-format {{ font-family: monospace; font-size: 12.5px; }}
  @media (min-width: 720px) {{ .press-grid {{ grid-template-columns: 1fr 1fr; }} }}
  @media (min-width: 1148px) {{ .press-grid {{ grid-template-columns: 1fr 1fr 1fr; }} }}
</style>
</head>
<body>
<div class="page">
<header>
  <div class="logotype"><a href="index.html">Public Lands Institute</a></div>
  <nav class="header-nav">
    <a href="index.html">Map</a>
    <a href="photographs.html">Images</a>
    <a href="archive.html">Archive</a>
    <a href="about.html">About</a>
    <a href="contribute.html">Contribute</a>
    <a href="press.html">Press</a>
  </nav>
</header>
<div class="divider"></div>
<div class="about-body">
  <h1>Press</h1>
  <p class="press-lede">{desc_line}</p>

  <h2>About the project</h2>
  <p>{esc(short_description(all_sites, photos))}</p>

  <h2>Long description</h2>
{long_html}
  <h2 id="fact-sheet">Fact sheet</h2>
  <p class="asof">As of <time datetime="{d}">{long_date(d)}</time></p>
  <table class="facts">
{facts}  </table>
</div>
<div class="about-body press-wide">
  <h2 id="images">Selected images</h2>
  <div class="press-grid">
{grid}  </div>
{zip_link}</div>
<div class="about-body">
  <h2 id="artist">About the artist</h2>
{portrait}  <p>{esc(ARTIST_BIO)}</p>

  <h2 id="credit">Credit and use</h2>
  <p>Every photograph is dedicated to the public domain under <a href="{CC0_URL}" target="_blank" rel="noopener">CC0 1.0</a>. No permission is needed and no credit is required. Suggested credit: {esc(CREDIT_LINE)}.</p>
  <p>Suggested caption format:</p>
  <p class="caption-format">{esc(CAPTION_FORMAT)}</p>
  <p>More on reuse, full-resolution TIFFs, and raw files is on the <a href="use.html">Use page</a>. If you publish an image, please <a href="mailto:{contact_email}?subject=Where%20a%20PLI%20image%20was%20published">email where it appeared</a>.</p>
{coverage_html}
  <h2 id="contact">Contact</h2>
  <p>Press inquiries: {contact_name}, <a href="mailto:{contact_email}">{contact_email}</a>.</p>
</div>
<footer>
  <span>Public Lands Institute · fiscally sponsored by <a href="support/">CENTER</a>, a 501(c)(3)</span>
  <span>CC0 Public Domain</span>
  <span><a href="prospective.html">Prospective sites</a> · <a href="changes.html">Status changes</a> · <a href="contribute.html">Contribute</a> · <a href="use.html">Use</a> · <a href="glossary.html">Glossary</a> · <a href="press.html">Press</a> · <a href="support/">Support</a></span>
</footer>
</div>
</body>
</html>'''


# ── Open data: data/pli-sites.geojson + data/pli-sites.csv ─────────────────────
# Same source as the map (sites.json + sites_meta.json + data/photos.json).

def commons_prefix_url(entries):
    """Commons listing of a site's files: Special:PrefixIndex on the shared
    upload-name prefix ("Public Lands Institute - <Site> - "), taken from the
    exact logged filenames in photos.json. None until a file is uploaded."""
    for e in entries:
        if e.get('c') and ' - ' in (e.get('f') or ''):
            prefix = e['f'].rsplit(' - ', 1)[0] + ' - '
            return ('https://commons.wikimedia.org/wiki/Special:PrefixIndex?prefix='
                    + quote(prefix.replace(' ', '_')) + '&namespace=6')
    return None


def ia_item_url(slug, entries):
    """Internet Archive item page, when photos.json points RAW files at it."""
    if any(f'archive.org/download/pli-{slug}/' in (e.get('r') or '') for e in entries):
        return f'https://archive.org/details/pli-{slug}'
    return None


OPEN_DATA_FIELDS = ['name', 'slug', 'state', 'state_name', 'agency', 'agency_type',
                    'acreage', 'latitude', 'longitude', 'photographs', 'page_url',
                    'commons_url', 'internet_archive_url']


def open_data_rows(all_sites, meta, photos):
    rows = []
    for site in all_sites:
        slug = site['slug']
        m = meta.get(slug, {})
        entries = photos.get(slug, [])
        rows.append({
            'name': site['name'],
            'slug': slug,
            'state': site['state'],
            'state_name': STATE_NAMES.get(site['state'], site['state']),
            'agency': m.get('agency', ''),
            'agency_type': m.get('agency_type', ''),
            'acreage': site.get('acreage_n'),
            'latitude': site.get('lat'),
            'longitude': site.get('lng'),
            'photographs': len({camera_filename(e) for e in entries}),
            'page_url': f'{SITE_URL}/sites/{slug}.html',
            'commons_url': commons_prefix_url(entries),
            'internet_archive_url': ia_item_url(slug, entries),
        })
    return rows


def make_open_data(all_sites, meta, photos):
    """(geojson text, csv text) for the public site index."""
    rows = open_data_rows(all_sites, meta, photos)
    features = []
    for r in rows:
        if r['latitude'] is None or r['longitude'] is None:
            continue
        props = {k: v for k, v in r.items() if k not in ('latitude', 'longitude')}
        features.append({'type': 'Feature',
                         'geometry': {'type': 'Point', 'coordinates': [r['longitude'], r['latitude']]},
                         'properties': props})
    gj = {
        'type': 'FeatureCollection',
        'name': 'Public Lands Institute site index',
        'license': CC0_URL,
        'source': f'{SITE_URL}/',
        'features': features,
    }
    gj_text = json.dumps(gj, ensure_ascii=False, indent=1) + '\n'
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=OPEN_DATA_FIELDS, lineterminator='\n')
    w.writeheader()
    for r in rows:
        w.writerow({k: ('' if r[k] is None else r[k]) for k in OPEN_DATA_FIELDS})
    return gj_text, buf.getvalue()


# ── sitemap.xml ────────────────────────────────────────────────────────────────

BASE_URL = 'https://publiclandsinstitute.net'

# Static pages under support/ (written by hand, not generated). The California
# circuit is built but unpublished, so it stays out of the sitemap until listed here.
SUPPORT_PAGES = ['support/', 'support/ordnance-to-prairie/', 'support/bought-back-and-handed-down/',
                 'support/the-1854-cession/', 'support/front-range-to-the-arkansas/',
                 'support/excised-and-conveyed/', 'support/hill-farms-and-drained-marshes/',
                 'support/central-arizona/', 'support/eastern-ohio/']


def make_sitemap(all_sites, photos=None):
    """URL sitemap with Google image extensions: each site page lists its
    full-size JPEGs as image:image entries (image:loc only; Google ignores the
    other image tags)."""
    photos = photos or {}
    page_images = {f'sites/{s["slug"]}.html': [f'{BASE_URL}/{r["jpg"]}'
                   for r in image_records(s['slug'], photos.get(s['slug'], []))]
                   for s in all_sites}
    entries = [
        (f'{BASE_URL}/', 'index.html'),
        (f'{BASE_URL}/photographs.html', 'photographs.html'),
        (f'{BASE_URL}/archive.html', 'archive.html'),
        (f'{BASE_URL}/about.html', 'about.html'),
        (f'{BASE_URL}/glossary.html', 'glossary.html'),
        (f'{BASE_URL}/contribute.html', 'contribute.html'),
        (f'{BASE_URL}/prospective.html', 'prospective.html'),
        (f'{BASE_URL}/use.html', 'use.html'),
        (f'{BASE_URL}/press.html', 'press.html'),
        (f'{BASE_URL}/changes.html', 'changes.html'),
    ] + [
        (f'{BASE_URL}/{p}', p + 'index.html') for p in SUPPORT_PAGES
    ] + [
        (f'{BASE_URL}/{OPEN_DATA_GEOJSON}', OPEN_DATA_GEOJSON),
        (f'{BASE_URL}/{OPEN_DATA_CSV}', OPEN_DATA_CSV),
    ]
    entries += [(f'{BASE_URL}/sites/{s["slug"]}.html', f'sites/{s["slug"]}.html')
                for s in all_sites]
    out = '<?xml version="1.0" encoding="UTF-8"?>\n'
    out += ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"\n'
            '        xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n')
    for url, path in entries:
        lastmod = datetime.date.fromtimestamp(os.path.getmtime(path)).isoformat()
        imgs = page_images.get(path, [])
        if not imgs:
            out += f'  <url><loc>{url}</loc><lastmod>{lastmod}</lastmod></url>\n'
            continue
        out += f'  <url><loc>{url}</loc><lastmod>{lastmod}</lastmod>\n'
        for u in imgs:
            out += f'    <image:image><image:loc>{esc(u)}</image:loc></image:image>\n'
        out += '  </url>\n'
    out += '</urlset>\n'
    return out


# ── data/sites-map.js + index.html version string ─────────────────────────────

def build_sites_geojson(all_sites, meta):
    features = []
    for site in all_sites:
        slug = site['slug']
        lat = site.get('lat')
        lng = site.get('lng')
        if lat is None or lng is None:
            continue
        m = meta.get(slug, {})
        # primary_nation (dot color): first nation that survives the filter,
        # else first culture, in the canonical spelling used by NATION_COLORS
        kept, _ = site_nations(site, m)
        nations = [cn for cn, _ in kept]
        cultures = []
        for c in m.get('cultures', []):
            cc = NATION_CANON.get(c, c)
            if cc not in cultures:
                cultures.append(cc)
        territory = nations + cultures
        # The map panel is a preview: summary, key facts, and a link to the
        # site page, which carries the full record. The long text fields are
        # deliberately not shipped with the map.
        props = {
            'slug': slug,
            'name': site['name'],
            'state': site['state'],
            'summary': site.get('summary', ''),
            'acreage': site.get('acreage', ''),
            'acreage_n': site.get('acreage_n'),
            'geology': site.get('geological_age', ''),
            'epoch': site.get('epoch', ''),
            'agency': m.get('agency', ''),
            'agency_type': m.get('agency_type', ''),
            'nations': nations,
            'cultures': cultures,
            'primary_nation': territory[0] if territory else '',
        }
        features.append({
            'type': 'Feature',
            'geometry': {'type': 'Point', 'coordinates': [lng, lat]},
            'properties': props,
        })
    return {'type': 'FeatureCollection', 'features': features}


def make_sites_map_js(all_sites, meta, photos, nations_gj):
    def dump(obj):
        return json.dumps(obj, ensure_ascii=False, separators=(',', ':'))

    sites_gj = build_sites_geojson(all_sites, meta)
    # Distinct-site count per nation/culture (the legend shows and sorts by this)
    nation_sites = defaultdict(set)
    for f in nations_gj['features']:
        nation_sites[f['properties']['nation']].add(f['properties']['slug'])
    nation_counts = {n: len(s) for n, s in nation_sites.items()}
    # NATION_COLORS in first-encounter order; NATION_LIST (nations) and
    # CULTURE_LIST (archaeological cultures) sorted by site count descending
    nation_colors, groups = {}, {}
    for f in nations_gj['features']:
        n = f['properties']['nation']
        nation_colors.setdefault(n, f['properties']['color'])
        groups.setdefault(n, f['properties']['group'])
    by_count = lambda n: (-nation_counts.get(n, 0), n)
    nation_list = sorted((n for n in nation_colors if groups[n] == 'nation'), key=by_count)
    culture_list = sorted((n for n in nation_colors if groups[n] == 'culture'), key=by_count)
    return (f'const SITES={dump(sites_gj)};\n'
            f'const NATIONS_GJ={dump(nations_gj)};\n'
            f'const PHOTOS={dump(photos)};\n'
            f'const NATION_COLORS={dump(nation_colors)};\n'
            f'const NATION_LIST={dump(nation_list)};\n'
            f'const CULTURE_LIST={dump(culture_list)};\n'
            f'const NATION_COUNTS={dump(nation_counts)};\n')


MAPJS_SRC_RE = re.compile(r'src="data/sites-map\.js\?v=[0-9a-f]+"')


def write_sites_map_js(all_sites, meta, photos, nations_gj):
    content = make_sites_map_js(all_sites, meta, photos, nations_gj)
    with open('data/sites-map.js', 'w') as f:
        f.write(content)
    version = hashlib.md5(content.encode()).hexdigest()[:10]
    with open('index.html') as f:
        html = f.read()
    new_html, n = MAPJS_SRC_RE.subn(f'src="data/sites-map.js?v={version}"', html)
    if n != 1:
        raise RuntimeError(f'index.html sites-map.js script tag: expected 1 match, found {n}')
    if new_html != html:
        with open('index.html', 'w') as f:
            f.write(new_html)
    return version


# ── prospective.html + data/suggestions-map.js ────────────────────────────────
# Source: submissions/suggestions.json (private; submissions/ is never deployed).
# Only entries with public true and a status other than declined are published,
# and only the fields in SUGGESTION_PUBLIC_FIELDS leave the private file:
# review notes, sources, and anything from submitters stay behind.

SUGGESTIONS_PATH = 'submissions/suggestions.json'
SUGGESTION_PUBLIC_FIELDS = ['id', 'name', 'state', 'agency', 'agency_type', 'designated',
                            'acreage', 'status', 'times_suggested', 'themes', 'note']
SUGGESTION_STATUS_LABELS = {
    'received': 'Under review',
    'researching': 'Researching',
    'pending': 'Seeking funding',
    'planned': 'Planned for fieldwork',
    'documented': 'Documented',
}


def load_public_suggestions():
    if not os.path.exists(SUGGESTIONS_PATH):
        return []
    with open(SUGGESTIONS_PATH) as f:
        allsug = json.load(f)
    out = []
    for s in allsug:
        if not s.get('public') or s.get('status') not in SUGGESTION_STATUS_LABELS:
            continue
        if s.get('lat') is None or s.get('lng') is None:
            continue
        out.append(s)
    return out


def suggestions_geojson(suggestions):
    features = []
    for s in suggestions:
        props = {k: s.get(k, '') for k in SUGGESTION_PUBLIC_FIELDS}
        props['status_label'] = SUGGESTION_STATUS_LABELS[s['status']]
        features.append({'type': 'Feature',
                         'geometry': {'type': 'Point', 'coordinates': [s['lng'], s['lat']]},
                         'properties': props})
    return {'type': 'FeatureCollection', 'features': features}


SUGMAP_SRC_RE = re.compile(r'src="data/suggestions-map\.js\?v=[0-9a-f]+"')


def write_suggestions_map_js(suggestions):
    gj = suggestions_geojson(suggestions)
    content = ('const SUGGESTIONS=' +
               json.dumps(gj, ensure_ascii=False, separators=(',', ':')) + ';\n')
    with open('data/suggestions-map.js', 'w') as f:
        f.write(content)
    version = hashlib.md5(content.encode()).hexdigest()[:10]
    for page in ('index.html', 'prospective.html'):
        if not os.path.exists(page):
            continue
        with open(page) as f:
            html = f.read()
        new_html, n = SUGMAP_SRC_RE.subn(f'src="data/suggestions-map.js?v={version}"', html)
        if n != 1:
            raise RuntimeError(f'{page} suggestions-map.js script tag: expected 1 match, found {n}')
        if new_html != html:
            with open(page, 'w') as f:
                f.write(new_html)
    return version


def esc(text):
    return (str(text).replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;').replace('"', '&quot;'))


def format_designated(date_str):
    try:
        d = datetime.date.fromisoformat(date_str)
    except (TypeError, ValueError):
        return ''
    return f'{d.strftime("%B")} {d.day}, {d.year}'


def make_suggested_page(suggestions):
    order = {'documented': 0, 'planned': 1, 'pending': 2, 'researching': 3, 'received': 4}
    rows = sorted(suggestions, key=lambda s: (order[s['status']], s['name']))
    cards = []
    for s in rows:
        meta = [STATE_NAMES.get(s.get('state', ''), s.get('state', ''))]
        if s.get('agency'):
            meta.append(esc(s['agency']))
        facts = []
        if s.get('designated'):
            facts.append(f'Designated {format_designated(s["designated"])}')
        if s.get('origin') != 'grant':
            n = s.get('times_suggested', 1)
            facts.append(f'Suggested {n} time{"s" if n != 1 else ""}')
        themes = ''.join(f'<span class="sg-theme">{esc(t)}</span>' for t in s.get('themes', []))
        cards.append(f'''  <article class="sg-card" id="{esc(s['id'])}" data-lng="{s['lng']}" data-lat="{s['lat']}">
    <div class="sg-head">
      <h2 class="sg-name">{esc(s['name'])}</h2>
      <span class="sg-status sg-{s['status']}">{SUGGESTION_STATUS_LABELS[s['status']]}</span>
    </div>
    <div class="sg-meta">{' · '.join(meta)}</div>
    <div class="sg-facts">{' · '.join(facts)}</div>
    {f'<div class="sg-themes">{themes}</div>' if themes else ''}
    {f'<p class="sg-note">{esc(s["note"])}</p>' if s.get('note') else ''}
    {'<p class="sg-support"><a href="support/">Support this fieldwork</a></p>' if s['status'] == 'pending' else ''}
  </article>''')
    n_total = len(rows)
    n_states = len({s.get('state') for s in rows if s.get('state')})
    intro = (f'{n_total} site{"s" if n_total != 1 else ""} in {n_states} '
             f'state{"s" if n_states != 1 else ""} under consideration for the index, from visitor '
             f'suggestions and project research, each researched before fieldwork.')
    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<!-- Google tag (gtag.js) -->
<script async src="https://www.googletagmanager.com/gtag/js?id=G-TMR79M95R4"></script>
<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){{dataLayer.push(arguments);}}
  gtag('js', new Date());
  gtag('config', 'G-TMR79M95R4');
</script>
<meta charset="utf-8"/>
<title>Prospective Sites · Public Lands Institute</title>
<meta content="width=device-width, initial-scale=1" name="viewport"/>
<meta content="index, follow" name="robots"/>
<meta content="Public and protected lands under consideration for the Public Lands Institute index, with research notes and fieldwork status." name="description"/>
<meta property="og:title" content="Prospective Sites · Public Lands Institute"/>
<meta property="og:description" content="Public and protected lands under consideration for the Public Lands Institute index, with research notes and fieldwork status."/>
<meta property="og:type" content="website"/>
<meta property="og:url" content="https://publiclandsinstitute.net/prospective.html"/>
<meta property="og:site_name" content="Public Lands Institute"/>
<meta property="og:image" content="https://publiclandsinstitute.net/img/cards/site.jpg"/>
<meta property="og:image:width" content="1200"/>
<meta property="og:image:height" content="630"/>
<meta name="twitter:card" content="summary_large_image"/>
<link href="https://publiclandsinstitute.net/prospective.html" rel="canonical"/>
<link href="/favicon-32.png" rel="icon" sizes="32x32" type="image/png"/>
<link href="/favicon-16.png" rel="icon" sizes="16x16" type="image/png"/>
<link href="/apple-touch-icon.png" rel="apple-touch-icon"/>
{FONT_LINKS}
<link rel="stylesheet" href="vendor/maplibre-gl-4.7.1/maplibre-gl.css">
<style>
{SHARED_CSS}
  .sg-intro {{ font-size: 13px; color: var(--muted); margin-bottom: 18px; max-width: 680px; line-height: 1.6; }}
  .sg-intro a {{ color: var(--fg); border-bottom: 1px solid var(--border); }}
  .sg-intro a:hover {{ text-decoration: none; border-bottom-color: var(--fg); }}
  .sg-legend {{ display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 11px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted); margin-bottom: 10px; }}
  .sg-legend span {{ display: inline-flex; align-items: center; gap: 7px; }}
  #sg-map {{ width: 100%; height: 56vh; min-height: 320px; border: 1px solid var(--border); margin-bottom: 28px; background: #1b1b1b; }}
  .sg-list {{ display: grid; grid-template-columns: 1fr; gap: 0 32px; }}
  @media (min-width: 900px) {{ .sg-list {{ grid-template-columns: 1fr 1fr; }} }}
  .sg-card {{ border-top: 1px solid var(--border); padding: 16px 0 22px; scroll-margin-top: 24px; }}
  .sg-card.focus .sg-name {{ text-decoration: underline; }}
  .sg-head {{ display: flex; justify-content: space-between; align-items: baseline; gap: 12px; flex-wrap: wrap; margin-bottom: 4px; }}
  .sg-name {{ font-size: 16px; font-weight: 400; letter-spacing: 0.01em; cursor: pointer; }}
  .sg-status {{ font-size: 10px; font-weight: 500; letter-spacing: 0.16em; text-transform: uppercase; color: var(--muted); border: 1px solid var(--border); padding: 3px 8px; white-space: nowrap; }}
  .sg-status.sg-planned, .sg-status.sg-documented {{ color: var(--fg); border-color: var(--fg); }}
  .sg-status.sg-pending {{ color: var(--fg); border-style: dashed; border-color: var(--fg); }}
  .sg-meta, .sg-facts {{ font-size: 11px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted); margin-bottom: 4px; }}
  .sg-themes {{ display: flex; flex-wrap: wrap; gap: 6px; margin: 10px 0 2px; }}
  .sg-theme {{ font-size: 11px; color: var(--fg); border: 1px solid var(--border); padding: 2px 8px; }}
  .sg-note {{ font-size: 13.5px; line-height: 1.7; margin-top: 10px; max-width: 680px; }}
  .sg-support {{ margin-top: 10px; font-size: 11px; letter-spacing: 0.12em; text-transform: uppercase; }}
  .sg-support a {{ border-bottom: 1px solid var(--border); }}
  .sg-support a:hover {{ text-decoration: none; border-bottom-color: var(--fg); }}
  .maplibregl-popup-content {{ background: var(--bg); color: var(--fg); font-family: 'Inter', sans-serif; font-size: 12px; font-weight: 300; padding: 8px 12px; border-radius: 0; box-shadow: none; border: 1px solid var(--border); }}
  .maplibregl-popup-tip {{ display: none; }}
  .maplibregl-ctrl-attrib {{ font-size: 9px; opacity: 0.4; }}
</style>
</head>
<body>
<div class="page">
<h1 class="sr-only">Prospective Sites</h1>
<header>
  <div class="logotype"><a href="index.html">Public Lands Institute</a></div>
  <nav class="header-nav">
    <a href="index.html">Map</a>
    <a href="photographs.html">Images</a>
    <a href="archive.html">Archive</a>
    <a href="about.html">About</a>
    <a href="contribute.html">Contribute</a>
    <a href="press.html">Press</a>
  </nav>
</header>
<div class="divider"></div>
<p class="sg-intro">{intro} Know a place that belongs here? <a href="contribute.html#suggest">Suggest a site</a>.</p>
<div class="sg-legend" aria-hidden="true"><span><svg width="14" height="14"><circle cx="7" cy="7" r="5" fill="none" stroke="#e8e8e8" stroke-width="1.5"/></svg>Researching</span><span><svg width="14" height="14"><circle cx="7" cy="7" r="5" fill="none" stroke="#e8e8e8" stroke-width="1.5"/><circle cx="7" cy="7" r="1.8" fill="#e8e8e8"/></svg>Seeking funding</span><span><svg width="14" height="14"><circle cx="7" cy="7" r="5" fill="none" stroke="#e8e8e8" stroke-width="3"/></svg>Planned for fieldwork</span><span><svg width="14" height="14"><circle cx="7" cy="7" r="3.5" fill="#8c8c8c" fill-opacity="0.7"/></svg>Documented site</span></div>
<div id="sg-map" role="region" aria-label="Map of prospective sites"></div>
<div class="sg-list">
{chr(10).join(cards)}
</div>
<footer>
  <span>Public Lands Institute · fiscally sponsored by <a href="support/">CENTER</a>, a 501(c)(3)</span>
  <span>CC0 Public Domain</span>
  <span><a href="prospective.html">Prospective sites</a> · <a href="changes.html">Status changes</a> · <a href="contribute.html">Contribute</a> · <a href="use.html">Use</a> · <a href="glossary.html">Glossary</a> · <a href="press.html">Press</a> · <a href="support/">Support</a></span>
</footer>
</div>
<script src="vendor/maplibre-gl-4.7.1/maplibre-gl.js"></script>
<script src="data/sites-map.js?v=0"></script>
<script src="data/suggestions-map.js?v=0000000000"></script>
<script>
(function () {{
  var feats = SUGGESTIONS.features;
  if (!feats.length) {{ document.getElementById('sg-map').hidden = true; return; }}
  var lngs = feats.map(function (f) {{ return f.geometry.coordinates[0]; }});
  var lats = feats.map(function (f) {{ return f.geometry.coordinates[1]; }});
  var narrow = window.innerWidth < 640;
  var map = new maplibregl.Map({{
    container: 'sg-map',
    style: 'https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json',
    bounds: [[Math.min.apply(null, lngs), Math.min.apply(null, lats)], [Math.max.apply(null, lngs), Math.max.apply(null, lats)]],
    fitBoundsOptions: {{ padding: narrow ? 40 : 80, maxZoom: 7 }},
    minZoom: 2, maxZoom: 14, cooperativeGestures: true
  }});
  map.addControl(new maplibregl.NavigationControl({{ showCompass: false }}), 'top-right');
  // MapLibre can miss a size change that lands right after it is built
  function syncMapSize() {{
    var box = map.getContainer(), canvas = map.getCanvas();
    if (Math.abs(canvas.clientWidth - box.clientWidth) > 1 || Math.abs(canvas.clientHeight - box.clientHeight) > 1) map.resize();
  }}
  if (window.ResizeObserver) new ResizeObserver(syncMapSize).observe(map.getContainer());
  window.addEventListener('resize', syncMapSize);
  window.addEventListener('pageshow', syncMapSize);
  map.once('load', syncMapSize);
  [250, 1000, 3000].forEach(function (ms) {{ setTimeout(syncMapSize, ms); }});
  map.on('load', function () {{
    map.addSource('sites', {{ type: 'geojson', data: SITES }});
    map.addSource('suggestions', {{ type: 'geojson', data: SUGGESTIONS }});
    map.addLayer({{ id: 'sites-dot', type: 'circle', source: 'sites',
      paint: {{ 'circle-radius': ['interpolate', ['linear'], ['zoom'], 3, 2.5, 10, 5],
               'circle-color': '#8c8c8c', 'circle-opacity': 0.7 }} }});
    map.addLayer({{ id: 'sg-hit', type: 'circle', source: 'suggestions',
      paint: {{ 'circle-radius': 16, 'circle-opacity': 0 }} }});
    map.addLayer({{ id: 'sg-ring', type: 'circle', source: 'suggestions',
      paint: {{ 'circle-radius': ['interpolate', ['linear'], ['zoom'], 3, 6, 10, 9],
               'circle-color': 'rgba(0,0,0,0)', 'circle-stroke-color': '#e8e8e8',
               'circle-stroke-width': ['match', ['get', 'status'], 'planned', 3, 1.5] }} }});
    map.addLayer({{ id: 'sg-core', type: 'circle', source: 'suggestions',
      filter: ['==', ['get', 'status'], 'pending'],
      paint: {{ 'circle-radius': ['interpolate', ['linear'], ['zoom'], 3, 1.8, 10, 2.8],
               'circle-color': '#e8e8e8' }} }});
    var popup = new maplibregl.Popup({{ closeButton: false, closeOnClick: false, offset: 12 }});
    function label(p) {{ return '<span style="letter-spacing:.07em">' + p.name + '</span><br><span style="opacity:.6;font-size:10px;letter-spacing:.14em;text-transform:uppercase">' + p.status_label + '</span>'; }}
    map.on('mouseenter', 'sg-hit', function (e) {{
      map.getCanvas().style.cursor = 'pointer';
      popup.setLngLat(e.features[0].geometry.coordinates).setHTML(label(e.features[0].properties)).addTo(map);
    }});
    map.on('mouseleave', 'sg-hit', function () {{ map.getCanvas().style.cursor = ''; popup.remove(); }});
    map.on('click', 'sg-hit', function (e) {{ focus(e.features[0].properties.id, false); }});
    function focus(id, fly) {{
      document.querySelectorAll('.sg-card.focus').forEach(function (c) {{ c.classList.remove('focus'); }});
      var card = document.getElementById(id);
      if (!card) return;
      card.classList.add('focus');
      if (fly) {{
        map.flyTo({{ center: [+card.dataset.lng, +card.dataset.lat], zoom: 7, duration: 900 }});
        document.getElementById('sg-map').scrollIntoView({{ behavior: 'smooth' }});
      }} else {{
        card.scrollIntoView({{ behavior: 'smooth' }});
      }}
    }}
    document.querySelectorAll('.sg-name').forEach(function (n) {{
      n.addEventListener('click', function () {{ focus(n.closest('.sg-card').id, true); }});
    }});
    if (location.hash) focus(location.hash.slice(1), true);
  }});
}})();
</script>
</body>
</html>'''


# ── Main ───────────────────────────────────────────────────────────────────────

ALL_TARGETS = ['sites', 'archive', 'photographs', 'about', 'support', 'intro', 'mapjs',
               'prospective', 'use', 'opendata', 'press', 'changes', 'sitemap']


def main(argv):
    args = [a for a in argv if not a.startswith('--')]
    validate = '--no-validate' not in argv
    targets = args or ALL_TARGETS

    sites, meta, photos, nations_gj = load_data()

    if 'sites' in targets:
        os.makedirs('sites', exist_ok=True)
        for site in sites:
            write_if_changed(f'sites/{site["slug"]}.html', make_site_page(site, sites, photos, meta))
        print(f'sites/ ({len(sites)} pages)')
    if 'archive' in targets:
        write_if_changed('archive.html', make_archive_page(sites, photos))
        print('archive.html')
    if 'photographs' in targets:
        write_if_changed('photographs.html', make_gallery_page(sites, photos, meta))
        print('photographs.html')
    if 'about' in targets:
        changed = update_about_stats(sites, photos)
        changed = update_about_extras(sites, photos) or changed
        print(f'about.html stats, index date, Dataset{"" if changed else " (unchanged)"}')
    if 'support' in targets:
        changed = update_support_counts(sites, photos)
        changed = update_contribute_extras() or changed
        print(f'contribute.html counts line{"" if changed else " (unchanged)"}')
    if 'intro' in targets:
        changed = update_index_intro(sites, photos)
        print(f'index.html intro{"" if changed else " (unchanged)"}')
    if 'mapjs' in targets:
        with open('data/nations.geojson', 'w') as f:
            json.dump(nations_gj, f, ensure_ascii=False, indent=2)
            f.write('\n')
        version = write_sites_map_js(sites, meta, photos, nations_gj)
        print(f'data/sites-map.js (v={version})')
    if 'prospective' in targets:
        suggestions = load_public_suggestions()
        page = make_suggested_page(suggestions)
        with open('data/sites-map.js') as f:
            sites_v = hashlib.md5(f.read().encode()).hexdigest()[:10]
        page = MAPJS_SRC_RE.sub(f'src="data/sites-map.js?v={sites_v}"', page)
        with open('prospective.html', 'w') as f:
            f.write(page)
        version = write_suggestions_map_js(suggestions)
        print(f'prospective.html + data/suggestions-map.js ({len(suggestions)} public, v={version})')
    if 'use' in targets:
        write_if_changed('use.html', make_use_page(sites, photos))
        print('use.html')
        if not FRAME_REQUEST_EMAIL:
            print('  notice: FRAME_REQUEST_EMAIL is empty, so the frame-request sentence is left off use.html')
    if 'opendata' in targets:
        gj_text, csv_text = make_open_data(sites, meta, photos)
        write_if_changed(OPEN_DATA_GEOJSON, gj_text)
        write_if_changed(OPEN_DATA_CSV, csv_text)
        print(f'{OPEN_DATA_GEOJSON} + {OPEN_DATA_CSV}')
    if 'press' in targets:
        press = load_press()
        items = press_items(sites, photos, meta, press)
        for note in make_press_assets(items, press_readme(sites, photos, meta, items),
                                      lambda: make_press_kit(sites, photos, meta, press, items)):
            print(f'  {note}')
        write_if_changed('press.html', make_press_page(sites, photos, meta, press, items))
        print(f'press.html ({len(items)} images{"" if press.get("reviewed") else ", press.json not yet reviewed"})')
    if 'changes' in targets:
        write_if_changed('changes.html', make_changes_page(sites, photos))
        pending = [(s['slug'], e['date']) for s in sites for e in status_entries(s)
                   if not e.get('reviewed')]
        print(f'changes.html ({sum(len(status_entries(s)) for s in sites)} entries)')
        if pending:
            print(f'  notice: {len(pending)} status_changes entries not yet reviewed: '
                  + ', '.join(f'{a} {b}' for a, b in pending))
    if 'sitemap' in targets:
        # Last so lastmod reflects the files written above
        with open('sitemap.xml', 'w') as f:
            f.write(make_sitemap(sites, photos))
        print('sitemap.xml')

    if validate:
        sys.stdout.flush()
        result = subprocess.run([sys.executable, 'tools/validate_pli.py'])
        if result.returncode != 0:
            print('build.py: validation failed', file=sys.stderr)
            sys.exit(result.returncode)


if __name__ == '__main__':
    main(sys.argv[1:])
