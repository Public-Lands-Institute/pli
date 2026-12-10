# Public Lands Institute

Static photographic index of public lands. CC0 Public Domain.

## Important
Always work directly in the main repo. Never use git worktrees for this project — they drift from main and cause data loss on deploy. If you find yourself in a worktree, sync sites.json, sites_meta.json, and *_cache.json from the main repo before generating or deploying.
Never use preview_start, preview_screenshot, preview_snapshot, or any browser preview tools. They do not work in this environment. Do not attempt browser verification for any change — report what changed and move on.
At the start of every session, read sites.json (first 60 lines), sites_meta.json, shadow_history_bibliography.txt, build.py, data/photos.json (spot-check a slug), and js/lightbox.js before performing any task.
Grant, fellowship, and residency application material (portfolio exports, export scripts, submission folders) lives in the PLI Planning folder (~/Library/CloudStorage/OneDrive-UniversityofCincinnati/Documents/PLI Planning; scripts and their output in Tools/portfolio-scripts), outside this repo. Never create or keep it here: it must not be deployed or pushed (the repo is public). Run those scripts from this folder by full path; their output stays in PLI Planning. The portfolio-builder skill stays in .claude/skills (gitignored, never deployed).
Site: publiclandsinstitute.net
Host: DreamHost (SFTP port 22, credentials in .env)

## Key files
- build.py — master generator, run with: python3 build.py. Writes sites/*.html, archive.html, photographs.html, the About stats sentence, sitemap.xml, and data/sites-map.js (loaded by index.html with a ?v= content hash), then runs tools/validate_pli.py and exits nonzero if validation fails
- data/photos.json — single source of truth for images (per-slug entries: f, d, thumb, large, t, r, x, c, commons_n, optional desc: a short plain description of what the frame shows, used in alt text and image search data). build.py does NOT scan image folders; new images must get entries here (tools/sync_photos.py does this)
- data/nations.geojson — per-(site, nation) features for the map's Indigenous territories layer
- sites.json — location metadata (includes lat/lng/inat_radius_km, acreage_n)
- sites_meta.json — agency, agency_type, territory data used by the map index (index.html)
- index.html, glossary.html, about.html — hand-maintained (build.py only updates the About stats sentence and the sites-map.js version string in index.html)
- tools/ — validate_pli.py (data/page checks), sync_photos.py (append photos.json entries for new images), make_cards.py (og social cards in img/cards/), cleanup_sites.py, add_site_og.py
- generate_sites.py — REMOVED from the repo 2026-11-16 (legacy generator, superseded by build.py July 2026). A local copy sits in _to_delete/legacy-2026-11-16/ and it remains in git history, as reference for the iNat/native-land fetchers and the glossary builder. Never run it
- inaturalist_cache.json — iNat API cache, safe to delete entries to force refresh
- img/jpg/<slug>/ — JPEG images; thumbs/<slug>/ — gallery thumbnails; img/RAW/<slug>/ — RAW+XMP (per-site since July 2026), upload source for the Internet Archive pipeline, NOT deployed to DreamHost; img/cards/ — 1200x630 social cards
- img/full/<slug>/ — TIFF masters (upload to Commons only, never to DreamHost)
- .env — DreamHost credentials (never commit this file)

## Deploying
Install sshpass once: brew install sshpass
**Always run all 3 phases below — never construct a custom rsync command. Phase 3 (chmod) is mandatory after every deploy; rsync --chmod only applies to files transferred in that run, not existing files.**
Before deploying, archive the current generated files (timestamp includes H-M so multiple deploys per day are preserved):
  STAMP=$(date +%Y-%m-%d_%H-%M)
  mkdir -p Archive/$STAMP/sites
  cp *.html Archive/$STAMP/ 2>/dev/null || true
  cp sites/*.html Archive/$STAMP/sites/ 2>/dev/null || true
  cp sites.json sites_meta.json nativeland_cache.json shadow_history_bibliography.txt shadow_history_methodology.txt Archive/$STAMP/ 2>/dev/null || true
  # Prune archives older than 30 days, but always keep the two most recent
  python3 -c "
import os, shutil
from datetime import datetime, timedelta
arc = 'Archive'
entries = sorted([e for e in os.listdir(arc) if os.path.isdir(os.path.join(arc, e)) and e[0].isdigit()])
cutoff = datetime.now() - timedelta(days=30)
for e in entries[:-2]:
    try:
        dt = datetime.strptime(e[:10], '%Y-%m-%d')
        if dt < cutoff:
            shutil.rmtree(os.path.join(arc, e))
            print(f'Pruned {e}')
    except ValueError:
        pass
"
Then deploy (two-phase — image uploads are handled separately by the "update" workflow; note the image workflow must also ship img/cards/. RAW is no longer deployed to DreamHost: RAW/XMP now live on the Internet Archive (item pli-<slug>) and are uploaded via the pli-archive pipeline, not rsync. Old RAW copies remain on the server under the flat and per-site img/RAW layouts until cleaned up, mapping in data/raw-redirects.txt):
  source .env
  # Phase 2: HTML/JS/JSON/text files — checksum-accurate, deletes removed files, skips images
  sshpass -p "$DREAMHOST_PASS" rsync -avz --checksum --delete \
    --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
    --exclude '.git/' --exclude '.env' --exclude '.claude/' \
    --exclude 'Archive/' --exclude '__pycache__/' --exclude '*.pyc' \
    --exclude '*.py' --exclude 'img/' \
    --exclude 'CLAUDE.md' --exclude 'PLI-*' --exclude '*.bak*' \
    --exclude '*.docx' --exclude 'banner.html' --exclude 'index2.html' \
    --exclude 'archive2.html' --exclude 'Draft*' --exclude 'Database Style/' \
    --exclude 'no image/' --exclude 'single image/' --exclude 'deploy.sh' \
    --exclude '.gitignore' --exclude '.DS_Store' --exclude 'submissions/' --exclude '_review_sheets/' --exclude '_to_delete/' \
    --exclude 'portfolio/' --exclude '*portfolio*' --exclude '*_submission/' \
    --exclude 'nativeland_cache.json' --exclude 'inaturalist_cache.json' --exclude 'black-hills-commons-deletion-request.txt' \
    -e "ssh -o StrictHostKeyChecking=no -o PubkeyAuthentication=no -o ControlMaster=auto -o ControlPath=/tmp/pli_ssh_mux -o ControlPersist=300 -o ServerAliveInterval=60 -o ServerAliveCountMax=3" \
    . "$DREAMHOST_USER@$DREAMHOST_HOST:$DREAMHOST_REMOTE_PATH/"
  # Phase 3: Fix permissions on existing files — rsync --chmod only applies to files transferred in that run
  # Use + (not \;) to batch chmod calls — much faster on large image libraries
  sshpass -p "$DREAMHOST_PASS" ssh \
    -o StrictHostKeyChecking=no -o PubkeyAuthentication=no -o ControlMaster=auto -o ControlPath=/tmp/pli_ssh_mux -o ControlPersist=300 -o ServerAliveInterval=60 -o ServerAliveCountMax=3 \
    "$DREAMHOST_USER@$DREAMHOST_HOST" \
    "find $DREAMHOST_REMOTE_PATH -type d -exec chmod 755 {} + && find $DREAMHOST_REMOTE_PATH -type f -exec chmod 644 {} +"

## Field order in sites.json
summary (one plain sentence shown in the map panel and used as the site page meta description and printed under the site name at the top of the site page (since 2026-12-10): what the place is plus its central documented fact, drawn only from the record; written for every site), then: geological_age, epoch, native_lands, displacement_tenure, shadow_history, ecology, hydrology, acreage, gps
conservation_status and endangered_species are displayed on site pages after hydrology (since 2026-11-16) and in the map panel.
status_changes (optional, placed after conservation_status, added 2026-12-09): dated, sourced actions since 2025 that changed or propose to change a site's designation, boundary or management. Each entry: date (YYYY-MM-DD), stage (enacted | litigation | proposed), action (one plain sentence, house rules), source (citation), url, reviewed (true once Jordan has checked it). Documented actions only, never forecasts. Shown on the site page after Conservation Status and on changes.html; build.py fails on a malformed entry and lists unreviewed ones. (plus lat, lng, inat_radius_km: kept in JSON, not displayed)

## shadow_history field
Documented but underreported history: industrial contamination, forced residential removal, segregated CCC labor, archaeological extraction, institutional labor. Displayed on individual site pages and in the map index panel, positioned between displacement_tenure and ecology. Sources tracked in shadow_history_bibliography.txt (archived with each deploy).

## Observations schema (optional per-site field)
Add an `observations` array to group images by visit date:
```json
"observations": [
  { "date": "2026-03", "notes": "Early spring, dormant forest floor.", "image_list": ["_DSF1130.jpg"] }
]
```
- date: YYYY-MM
- notes: free text, displayed above that visit's images
- image_list: filenames only (files must exist in img/jpg/<slug>/)
If omitted, build.py groups consecutive data/photos.json entries by capture month (the d field, filled from EXIF by tools/sync_photos.py).

## research_pli_metadata.py
Populates native_lands and displacement_tenure using native-land.ca territories + treaties APIs and Claude.
Run: python3 research_pli_metadata.py
Flags: --site <slug> to process one site, --dry-run to preview, --force-native / --force-tenure to re-research.
Safe to re-run; skips already-populated entries. Complex sites (Mammoth Cave, etc.) are guarded against overwrite.

## Writing rules
- Never use em dashes or en dashes anywhere in output or field values
- Never add an "images" count field to sites.json
- Plain numeric captions (1, 2, 3...), not roman numerals
- Always run python3 build.py after any change and confirm output (including the validator result) before finishing
- Always deploy after generating unless told otherwise

## inat_radius_km defaults
- 5km: standard preserves and state parks
- 8km: large state parks, wilderness areas, multi-tract preserves
- 10km: national parks, national wildlife refuges

---

## ADDING A NEW LOCATION

When the user says "add [location name]", follow this protocol exactly:

### Step 1: Research

Use web search to find the following for the named location. Search specifically for each field — do not guess or approximate.

- **geological_age**: Age in millions of years and rock type. Format: "~450 Mya Ordovician limestone"
- **epoch**: Geologic epoch or period name. Format: "Late Ordovician" or "Mississippian"
- **native_lands**: Indigenous nations with historical presence. Use the native-land.ca API (nativeland_cache.json) for territory names as a starting point, then web search for historical context. See native lands style guide below.
- **ecology**: Dominant plant communities, notable species, habitat type. 1-2 sentences max.
- **hydrology**: Watershed, named rivers or streams, any notable hydrological features (springs, karst, etc.)
- **acreage**: Total acreage of the protected area. Use the official figure from NPS, state DNR, or managing agency.
- **displacement_tenure**: Land cession and tenure history. Run research_pli_metadata.py after adding to sites.json, or manually research treaties. Format: "Cession N: Full Treaty Name (YYYY); [qualitative context]." For Kentucky, Tennessee, and other non-federal-domain states, document the colonial-era dispossession chain instead (no Royce cession applies). Complex cases (enslaved labor, litigation) require manual narrative.
- **shadow_history**: Documented but underreported history. Research via EPA records, NPS administrative histories, CCC camp rosters, archaeological site files, court records. Add to shadow_history_bibliography.txt. Leave empty if nothing significant found.
- **conservation_status**: Official federal or state designations. Displayed on the site page.
- **endangered_species**: Federally listed T&E species. Displayed on the site page.
- **gps**: Decimal degrees of the park/preserve center or main entrance. Format: "XX.XXXX° N, XX.XXXX° W"
- **lat** / **lng**: Numeric values parsed from GPS above (e.g. 39.7993 and -83.8328)
- **inat_radius_km**: Choose based on size using the defaults above.
- **slug**: lowercase, hyphenated version of the full official name (e.g. "shawnee-national-forest")
- **state**: Two-letter state abbreviation (e.g. "IL")

### Step 2: Confirm before writing

Present all researched fields to the user in a readable summary and ask: "Does this look right? I'll add it to sites.json."

Wait for confirmation before proceeding.

### Step 3: Add to sites.json

Insert the new entry at the **top** of sites.json (position 0 in the array). New sites always go at the top. Use this exact JSON structure:

```json
{
  "slug": "example-site-name",
  "name": "Example Site Name",
  "state": "OH",
  "geological_age": "~445 Mya Silurian dolomite",
  "epoch": "Late Silurian",
  "native_lands": "Shawnee, Miami, Adena",
  "displacement_tenure": "",
  "ecology": "Description of plant communities and notable species.",
  "hydrology": "Watershed and water features.",
  "acreage": "1,234",
  "conservation_status": "Ohio State Nature Preserve; National Natural Landmark",
  "endangered_species": "none documented",
  "gps": "39.7993° N, 83.8328° W",
  "lat": 39.7993,
  "lng": -83.8328,
  "inat_radius_km": 5
}
```

### Step 3b: Add to sites_meta.json

Add an entry to sites_meta.json with the new slug as key:
```json
"slug": {
  "agency": "Managing agency name",
  "agency_type": "State park | NPS | USFWS | Municipal park | Private preserve | etc.",
  "nations": ["Nation1", "Nation2"],
  "cultures": ["Hopewell"]
}
```
nations = nations documented at the site in its record; cultures = archaeological designations (Adena, Hopewell, Fort Ancient culture, Ancestral Puebloan, Fremont, Paleoindian). Then run `python3 tools/nativeland_territories.py` to add nations_nld (Native Land point-in-polygon result) and nld_retrieved. The map shows the union of nations and nations_nld; build.py regenerates data/nations.geojson from these fields.

### Step 3c: Update shadow_history_bibliography.txt

If shadow_history is non-empty, add a new section at the top of shadow_history_bibliography.txt (after the header lines) listing each source consulted. Use the same format as existing sections. Update the "Generated" date to today.

### Step 4: Generate and deploy

Output the following terminal block for the user to paste and run themselves. Do not run it:

```bash
cd "/Users/jordan/Library/CloudStorage/OneDrive-UniversityofCincinnati/pli"
python3 tools/sync_photos.py
python3 tools/make_cards.py
python3 build.py
STAMP=$(date +%Y-%m-%d_%H-%M)
mkdir -p Archive/$STAMP/sites
cp *.html Archive/$STAMP/ 2>/dev/null || true
cp sites/*.html Archive/$STAMP/sites/ 2>/dev/null || true
cp sites.json sites_meta.json nativeland_cache.json shadow_history_bibliography.txt shadow_history_methodology.txt Archive/$STAMP/ 2>/dev/null || true
source .env
sshpass -p "$DREAMHOST_PASS" rsync -avz --checksum --delete \
  --chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r \
  --exclude '.git/' --exclude '.env' --exclude '.claude/' \
  --exclude 'Archive/' --exclude '__pycache__/' --exclude '*.pyc' \
  --exclude '*.py' --exclude 'img/' \
  --exclude 'CLAUDE.md' --exclude 'PLI-*' --exclude '*.bak*' \
  --exclude '*.docx' --exclude 'banner.html' --exclude 'index2.html' \
  --exclude 'archive2.html' --exclude 'Draft*' --exclude 'Database Style/' \
  --exclude 'no image/' --exclude 'single image/' --exclude 'deploy.sh' \
  --exclude '.gitignore' --exclude '.DS_Store' --exclude 'submissions/' --exclude '_review_sheets/' --exclude '_to_delete/' \
  --exclude 'portfolio/' --exclude '*portfolio*' --exclude '*_submission/' \
  --exclude 'nativeland_cache.json' --exclude 'inaturalist_cache.json' --exclude 'black-hills-commons-deletion-request.txt' \
  -e "ssh -o StrictHostKeyChecking=no -o PubkeyAuthentication=no -o ControlMaster=auto -o ControlPath=/tmp/pli_ssh_mux -o ControlPersist=300 -o ServerAliveInterval=60 -o ServerAliveCountMax=3" \
  . "$DREAMHOST_USER@$DREAMHOST_HOST:$DREAMHOST_REMOTE_PATH/"
sshpass -p "$DREAMHOST_PASS" ssh \
  -o StrictHostKeyChecking=no -o PubkeyAuthentication=no -o ControlMaster=auto -o ControlPath=/tmp/pli_ssh_mux -o ControlPersist=300 -o ServerAliveInterval=60 -o ServerAliveCountMax=3 \
  "$DREAMHOST_USER@$DREAMHOST_HOST" \
  "find $DREAMHOST_REMOTE_PATH -type d -exec chmod 755 {} + && find $DREAMHOST_REMOTE_PATH -type f -exec chmod 644 {} +"
```

### Step 5: Generate metrics and archive metadata

Output the following terminal block for the user to paste and run themselves. Do not run it:

```bash
cd "/Users/jordan/Library/CloudStorage/OneDrive-UniversityofCincinnati/pli"
python3 generate_metrics.py
python3 generate_metadata.py
```

generate_metrics.py overwrites PLI-Project-Metrics.txt with current counts: total sites, total images, states represented, total acreage, and managing agencies.
generate_metadata.py overwrites archive-metadata/archive.csv with a full metadata export for archival use.

---

## NATIVE LANDS FIELD STYLE GUIDE

Write as a flowing series of facts separated by semicolons. Include: nation names with indigenous-language names in parentheses where known, territorial context, specific historical events (battles, treaties) with dates, and forced removal or reservation outcome. The native-land.ca API results (nativeland_cache.json) give territory names as a starting point — use web search to fill in the historical narrative.

**Model entry:**
> Shawnee (Shawanwaki) · Miami · Adena and Hopewell cultures; Little Miami River a major Shawnee territory; Shawnee ceded Ohio lands via Treaty of Greene Ville 1795

Do not write generic statements. Be specific about which nations, which events, which dates.

---

## Lightbox and site page layout
Site pages mirror the map panel: the record column (geology block with era
swatch and timeline bar, then uppercase-labeled sections) flows with the page,
beside a sticky photo pane (height 100vh minus margins) holding a single-column
image scroll (.photo-scroll) with a "View all N images" viewer button pinned
beneath it (.photo-foot). Images are full pane width at natural aspect and load
the full img/jpg files directly (lazy loaded); thumbs/ are used only by the map
index panel. RAW/XMP sidecar paths ride on the figure as data-raw / data-xmp.
If a map thumbnail is missing, generate it from the JPG with PIL (400px q82
thumb, 1200px q88 lg_ prefix) into thumbs/<slug>/ before generating.

Site pages load js/lightbox.js at the bottom of <body>. It is the same viewer
design as the map index lightbox (counter top center, close top right, side
arrows, bottom meta bar) with Download TIFF / RAW File / XML actions reading the
figure hrefs and data attributes. It intercepts clicks on figure download links;
lightbox.js reads .caption-title and .caption-filename from the hidden figcaption
and prefers img data-full for the viewer image. Do not add onclick handlers or
image interaction logic to the page template. No changes to sites.json needed.

Wikimedia Commons is the canonical source for TIFF downloads. tools/sync_photos.py
reads ../pli-commons/upload_log.json when creating data/photos.json entries and
fills t (Special:FilePath URL), c (file page URL), and commons_n from the exact
logged filename; build.py renders those links. Images not yet uploaded show a
bordered "Uploading" cell in the archive and hide the TIFF/Commons actions until
sync_photos runs again after upload. RAW and XMP (.xmp sidecar) downloads are
served from the Internet Archive item pli-<slug> (URLs of the form
https://archive.org/download/pli-<slug>/<file>); sync_photos writes those URLs
into r/x, gated on the local img/RAW/<slug>/ source existing, which is also the
upload source for the pli-archive pipeline. RAW is no longer deployed to
DreamHost. The archive page lists Commons, Download RAW, and XMP per image.

On mobile (max-width: 719px), CSS order places the photo grid above the record
column. The desktop two-column layout (min-width: 720px) is unaffected.

---

## PROSPECTIVE SITES (Suggest a Site pipeline)

Visitors suggest sites with the short form on contribute.html (site name required; note and email optional). suggest.php appends each one to ../pli-inbox/suggestions.jsonl on DreamHost, outside the web root so rsync --delete never removes it, and emails it if .suggest.ini sets a recipient.
- python3 tools/pull_suggestions.py fetches the inbox, saves raw lines to submissions/inbox.jsonl (gitignored: it holds messages and emails), and merges them into submissions/suggestions.json (a repeat site gets times_suggested + 1; a new one gets status "received", public false). It also writes submissions/suggestions.csv.
- submissions/suggestions.json is gitignored since 2026-11-13 (its review notes name the grant applications and the GitHub repo is public), so it lives only in OneDrive: keep dated copies (submissions/suggestions.backup-YYYY-MM-DD.json) before large edits. submissions/ is never deployed. build.py publishes only entries with public true and a status of received, researching, planned, or documented, and only the public fields (id, name, state, agency, agency_type, designated, acreage, status, times_suggested, themes, note). review and sources stay private.
- Research happens here with Claude, not with the submitter: fill in state, agency, coordinates, acreage, themes, a short public note (house writing rules apply), plus review notes and sources. Set public true only when the user approves. Sites proposed in grant applications use status "pending" (shown as "Seeking funding", with a "Support this fieldwork" link to contribute.html on the card) and origin "grant"; never name the funder publicly. Visitor suggestions use origin "visitor".
- Outputs: prospective.html (map and list; renamed from suggested.html 2026-11-12 before launch) and data/suggestions-map.js, which also drives the "Prospective Sites" toggle on the index map. Map markers by status: hollow ring = researching, ring with center dot = pending (legend "Seeking funding"), heavier ring = planned.
