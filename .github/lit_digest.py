"""Daily digest of new journal articles on eighteenth-century literature and the environment.

Reads its settings from .github/lit-digest.toml (journals, keywords, people to follow), asks Crossref
(https://api.crossref.org, the DOI registry) for new articles, keeps a year of them in
ecolit-7huueqp0sf/items.json, and writes the unlisted page ecolit-7huueqp0sf/index.html.
Every run re-scores everything it has kept, so edits to the settings apply to the whole page.

Run:  python .github/lit_digest.py                 (normal run, needs internet)
      python .github/lit_digest.py fixture.json    (offline test: Crossref-style items from a file)
"""
import datetime as dt
import hashlib
import html
import json
import pathlib
import re
import sys
import time
import tomllib
import unicodedata
import urllib.parse
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
CONFIG = HERE / 'lit-digest.toml'
OUT = HERE.parent / 'ecolit-7huueqp0sf'
FIRST_RUN_DAYS = 120          # how far back the very first run looks
LOOKBACK_DAYS = 45            # later runs look this far back (articles already kept are not added twice)
UA = 'robertcrumplin.com literature digest (https://robertcrumplin.com; daily)'
FIELDS = 'DOI,title,subtitle,author,abstract,created,container-title,volume,issue,page,URL,type'


# ------------------------------------------------------------------------------------------------
# Text and keywords

def plain(s):
    """Lower case, no accents, straight quotes, hyphens and dashes as spaces, single spaces."""
    s = unicodedata.normalize('NFKD', s or '')
    s = ''.join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace('’', "'").replace('‘', "'").replace('`', "'")
    s = re.sub(r'[-‐‑‒–—]', ' ', s)
    return ' '.join(s.split())


def compile_keywords(table):
    """{"phrase*": weight} -> [(regex, weight, label)], one entry per distinct phrase."""
    best = {}
    for phrase, weight in table.items():
        key = plain(phrase)
        if key and (key not in best or weight > best[key][0]):
            best[key] = (weight, phrase.rstrip('*'))
    out = []
    for key, (weight, label) in best.items():
        stem = key.rstrip('*')
        body = r'\s+'.join(re.escape(w) for w in stem.split())
        tail = r"[a-z0-9']*" if key.endswith('*') else r'(?![a-z0-9])'
        out.append((re.compile(r'(?<![a-z0-9])' + body + tail), weight, label))
    return out


def score(title, abstract, keywords):
    """Sum of weights of the keywords found (double in the title); and the labels found."""
    t, a = plain(title), plain(abstract)
    total, tags = 0, []
    for rx, weight, label in keywords:
        m = rx.search(t)
        if m:
            total += 2 * weight
        else:
            m = rx.search(a)
            if m:
                total += weight
        if m and m.group(0) not in tags:
            tags.append(m.group(0))      # the word as it appears, e.g. "ecological" for "ecolog*"
    return total, tags


def years_in_range(title, abstract, lo, hi):
    return any(lo <= int(y) <= hi for y in re.findall(r'(?<!\d)(1[5-9]\d\d)(?!\d)', f'{title} {abstract}'))


REVIEW = re.compile(r'\(review\)\s*$|^(book )?reviews?\b|^reviewed work|^review of\b|^review essay', re.I)
NOT_AN_ARTICLE = re.compile(r'^(front|back) matter$|^(index|contents|table of contents|issue information|notes on contributors|'
                            r'contributors|books received|errat(um|a)|corrigend(um|a)|correction|masthead)\b', re.I)


# ------------------------------------------------------------------------------------------------
# Crossref

def get_json(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as err:
            if err.code == 404:
                raise
            if i == tries - 1:
                raise
        except Exception:
            if i == tries - 1:
                raise
        time.sleep(3 * (i + 1))


def crossref_items(base, params):
    """All items for a Crossref query, following its cursor."""
    items, cursor = [], '*'
    while True:
        q = dict(params, rows=200, cursor=cursor, select=FIELDS)
        msg = get_json(base + '?' + urllib.parse.urlencode(q))['message']
        got = msg.get('items', [])
        items += got
        cursor = msg.get('next-cursor')
        if len(got) < 200 or not cursor or len(items) > 2000:
            return items
        time.sleep(1)


def strip_tags(s):
    s = re.sub(r'<[^>]+>', ' ', s or '')
    return ' '.join(html.unescape(s).split())


def to_item(w, journal, kind):
    title = ' '.join(w.get('title') or [''])
    if w.get('subtitle'):
        title = f'{title}: {" ".join(w["subtitle"])}'
    title = strip_tags(title)
    authors = []
    for a in w.get('author') or []:
        name = ' '.join(x for x in (a.get('given'), a.get('family')) if x) or a.get('name', '')
        if name:
            authors.append(name)
    created = (w.get('created') or {}).get('date-time', '')[:10] or dt.date.today().isoformat()
    return {
        'doi': w['DOI'].lower(), 'title': title, 'authors': authors,
        'journal': journal or ' '.join(w.get('container-title') or ['']),
        'volume': w.get('volume', ''), 'issue': w.get('issue', ''), 'created': created,
        'abstract': strip_tags(w.get('abstract', ''))[:1500], 'kind': kind,
    }


# ------------------------------------------------------------------------------------------------
# Page

def render(cfg, picked, journals, problems, changed):
    e = html.escape
    months = {}
    for p in picked:
        months.setdefault(p['created'][:7], []).append(p)
    out = []
    for month in sorted(months, reverse=True):
        heading = dt.date.fromisoformat(month + '-01').strftime('%B %Y')
        out.append(f'<section><h2>{e(heading)}</h2>')
        for p in months[month]:
            who = ', '.join(f'<b>{e(a)}</b>' if a in p['people'] else e(a) for a in p['authors'])
            vol = p['volume'] + (f'.{p["issue"]}' if p['issue'] else '')
            meta = ' · '.join(x for x in (f'<i>{e(p["journal"])}</i>' if p['journal'] else '', e(vol),
                                          e(dt.date.fromisoformat(p['created']).strftime('%-d %b %Y'))) if x)
            tags = ' '.join(f'<span class="tag">{e(t)}</span>' for t in p['tags'])
            follow = '<span class="follow">followed</span> ' if p['people'] else ''
            snippet = p['abstract'][:420].rsplit(' ', 1)[0] + '…' if len(p['abstract']) > 420 else p['abstract']
            out.append(f'''<article>
  <h3><a href="https://doi.org/{e(p['doi'])}">{e(p['title'])}</a></h3>
  <p class="who">{follow}{who}</p>
  <p class="meta">{meta}</p>
  {f'<p class="abs">{e(snippet)}</p>' if snippet else ''}
  <p class="tags">{tags}</p>
</article>''')
        out.append('</section>')
    body = '\n'.join(out) or '<p class="none">Nothing yet: articles will appear here as the journals publish them.</p>'
    trouble = (f'<p class="trouble">Couldn’t read from Crossref on the last run: {e(", ".join(problems))}. '
               'If this persists, check the ISSN in the settings.</p>') if problems else ''
    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>Eighteenth-century literature and the environment</title>
<style>
  :root {{ --paper: #fbfaf6; --ink: #1c1c1e; --muted: #7a787d; --rule: #dcd8cf; --accent: #3f6e4a;
          --serif: "STIX Two Text", "Latin Modern Roman", "Cambria", "Georgia", "Times New Roman", serif; }}
  @media (prefers-color-scheme: dark) {{ :root {{ --paper: #151517; --ink: #ebe9e4; --muted: #9a989d; --rule: #34333a; --accent: #8fc39b; }} }}
  html, body {{ margin: 0; background: var(--paper); color: var(--ink); font-family: var(--serif); }}
  main {{ max-width: 46rem; margin: 0 auto; padding: 2.5rem 1.5rem 4rem; line-height: 1.55; }}
  h1 {{ font-weight: 400; font-size: 1.9rem; margin: 0; }}
  .lede {{ color: var(--muted); margin: .3rem 0 0; font-size: .95rem; }}
  h2 {{ font-weight: 400; font-size: 1.25rem; margin: 2.4rem 0 .8rem; padding-top: 1rem; border-top: 1px solid var(--rule); }}
  article {{ margin: 0 0 1.5rem; }}
  h3 {{ font-weight: 400; font-size: 1.12rem; margin: 0; }}
  h3 a {{ color: inherit; text-decoration-color: var(--rule); text-underline-offset: 3px; }}
  h3 a:hover {{ color: var(--accent); }}
  .who {{ margin: .15rem 0 0; }}
  .who b {{ font-weight: 600; color: var(--accent); }}
  .follow {{ font-size: .78rem; color: var(--accent); border: 1px solid var(--accent); border-radius: 999px; padding: 0 .45rem; margin-right: .2rem; }}
  .meta {{ margin: .1rem 0 0; color: var(--muted); font-size: .9rem; }}
  .abs {{ margin: .4rem 0 0; font-size: .98rem; }}
  .tags {{ margin: .3rem 0 0; }}
  .tag {{ display: inline-block; font-size: .8rem; color: var(--muted); border: 1px solid var(--rule); border-radius: 999px; padding: 0 .55rem; margin: 0 .25rem .25rem 0; }}
  .none, .trouble {{ color: var(--muted); font-style: italic; }}
  .trouble {{ margin-top: 3rem; font-size: .9rem; }}
</style>
</head>
<body>
<main>
<h1>Eighteenth-century literature and the environment</h1>
<p class="lede">New articles from {len(journals)} journals, picked by keyword and checked daily. Newest first, going back
{cfg['settings'].get('keep_days', 365)} days. Last changed {e(changed)}.</p>
{body}
{trouble}
</main>
</body>
</html>
'''


# ------------------------------------------------------------------------------------------------

def main():
    cfg = tomllib.loads(CONFIG.read_text(encoding='utf-8'))
    s = cfg.get('settings', {})
    env_kw = compile_keywords(cfg.get('environment', {}))
    per_kw = compile_keywords(cfg.get('period', {}))
    env_needed, per_needed = s.get('environment_needed', 3), s.get('period_needed', 3)
    lo, hi = s.get('period_years', [1660, 1830])
    year_weight = s.get('period_year_weight', 3)
    keep = s.get('keep_days', 365)
    people = [n for n in cfg.get('people', {}).get('names', []) if n.strip()]
    people_keys = {plain(n): n for n in people}
    journals = {}          # name -> ([ISSNs], kind)
    for kind in ('period', 'environment', 'general'):
        for name, issns in cfg.get(f'{kind}_journals', {}).items():
            journals[name] = ([x.strip().upper() for x in issns.split(',') if x.strip()], kind)
    by_issn = {i: (name, kind) for name, (issns, kind) in journals.items() for i in issns}

    OUT.mkdir(parents=True, exist_ok=True)
    store_path = OUT / 'items.json'
    store = json.loads(store_path.read_text(encoding='utf-8')) if store_path.exists() else {'items': {}}
    today = dt.date.today()
    problems = []
    since = (today - dt.timedelta(days=LOOKBACK_DAYS if store['items'] else FIRST_RUN_DAYS)).isoformat()

    def add(it):
        old = store['items'].get(it['doi'])
        if old and old['kind'] != 'person' and it['kind'] == 'person':
            return
        store['items'][it['doi']] = it

    if len(sys.argv) > 1:   # offline test
        for w in json.loads(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')):
            issn = (w.get('ISSN') or [''])[0].upper()
            name, kind = by_issn.get(issn, ('', 'person'))
            add(to_item(w, name, kind))
    else:
        for name, (issns, kind) in journals.items():
            found, worked = {}, False
            for issn in issns:     # Crossref files some journals' articles under only one of their ISSNs
                try:
                    for w in crossref_items(f'https://api.crossref.org/journals/{issn}/works',
                                            {'filter': f'from-created-date:{since},type:journal-article'}):
                        found[w['DOI'].lower()] = w
                    worked = True
                except Exception as err:
                    print(f'{name} ({issn}): {err}')
                time.sleep(.5)
            for w in found.values():
                add(to_item(w, name, kind))
            print(f'{name}: {len(found)} items since {since}')
            if not worked:
                problems.append(name)
                print(f'::warning::Could not read {name} from Crossref')
        for person in people:
            try:
                ws = crossref_items('https://api.crossref.org/works',
                                    {'query.author': person, 'filter': f'from-created-date:{since},type:journal-article'})
                mine = [w for w in ws if any(plain(' '.join(x for x in (a.get('given'), a.get('family')) if x)) == plain(person)
                                             for a in w.get('author') or [])]
                for w in mine:
                    add(to_item(w, '', 'person'))
                print(f'{person}: {len(mine)} articles')
            except Exception as err:
                problems.append(person)
                print(f'::warning::{person}: {err}')
            time.sleep(.5)

    # forget what is too old
    cutoff = (today - dt.timedelta(days=keep)).isoformat()
    store['items'] = {k: v for k, v in store['items'].items() if v['created'] >= cutoff}

    # score everything kept, with the current settings
    picked, titles = [], set()
    for it in sorted(store['items'].values(), key=lambda x: x['created'], reverse=True):
        same = (plain(it['title']), plain(it['journal']))     # one article registered under two DOIs
        if same in titles:
            continue
        titles.add(same)
        if NOT_AN_ARTICLE.search(it['title'].strip()) or (s.get('skip_book_reviews', True) and REVIEW.search(it['title'].strip())):
            continue
        es, etags = score(it['title'], it['abstract'], env_kw)
        ps, ptags = score(it['title'], it['abstract'], per_kw)
        if years_in_range(it['title'], it['abstract'], lo, hi):
            ps += year_weight
        followed = [a for a in it['authors'] if plain(a) in people_keys]
        ok = {'period': es >= env_needed, 'environment': ps >= per_needed,
              'general': es >= env_needed and ps >= per_needed, 'person': False}[it['kind']]
        if ok or followed:
            picked.append({**it, 'people': followed, 'tags': (etags + ptags)[:6], 'score': es + ps})
    picked.sort(key=lambda p: (p['created'], bool(p['people']), p['score']), reverse=True)

    # write the page only when what it shows has changed
    shown = json.dumps([[p['doi'], p['tags'], p['people']] for p in picked] + [problems, cfg['settings']], sort_keys=True)
    digest = hashlib.sha256(shown.encode()).hexdigest()
    if digest != store.get('page') or not (OUT / 'index.html').exists():
        store['page'] = digest
        store['changed'] = dt.datetime.now(dt.timezone.utc).strftime('%-d %B %Y')
        (OUT / 'index.html').write_text(render(cfg, picked, journals, problems, store['changed']), encoding='utf-8')
        print(f'Page updated: {len(picked)} articles listed.')
    else:
        print(f'Page unchanged: {len(picked)} articles listed.')
    store_path.write_text(json.dumps(store, ensure_ascii=False, indent=0, sort_keys=True), encoding='utf-8')


if __name__ == '__main__':
    main()
