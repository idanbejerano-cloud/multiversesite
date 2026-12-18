#!/usr/bin/env python3
"""Static site generator for multiversesite.

    python3 build.py            -> builds the site into _site/

Environment:
    BASE_PATH  path prefix when the site is served from a sub-folder
               (e.g. /multiversesite on github.io). Empty for a custom domain.
    SITE_URL   absolute address used in feeds/sitemap (defaults to site.yml url + BASE_PATH).
"""
import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import sys
from collections import defaultdict
from urllib.parse import quote

import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import embeds  # noqa: E402
OUT = os.path.join(ROOT, '_site')
CFG = yaml.safe_load(open(os.path.join(ROOT, 'site.yml'), encoding='utf-8'))
BASE = os.environ.get('BASE_PATH', '').rstrip('/')
SITE_URL = (os.environ.get('SITE_URL') or (CFG['url'].rstrip('/') + BASE)).rstrip('/')
PER_PAGE = int(CFG.get('per_page', 20))
# Cloudflare Web Analytics: the setting may hold the site token or the whole snippet Cloudflare gives
_cfa = str(CFG.get('cloudflare_analytics') or '').strip()
_m = re.search(r'["\']token["\']\s*:\s*["\']([A-Za-z0-9]+)', _cfa)
CFG['cf_beacon_token'] = _m.group(1) if _m else (_cfa if re.fullmatch(r'[A-Za-z0-9]{16,64}', _cfa) else '')
# GoatCounter: the setting may hold the snippet, the count URL, the dashboard URL or just the site code
_gc = str(CFG.get('goatcounter') or '').strip().lower()
_m = re.search(r'([a-z0-9][a-z0-9-]*)\.goatcounter\.com', _gc)
CFG['goatcounter_code'] = _m.group(1) if _m else (_gc if re.fullmatch(r'[a-z0-9][a-z0-9-]{1,49}', _gc) else '')
FALLBACK = CFG.get('media_fallback') or ''
HEB_MONTHS = ['ינואר', 'פברואר', 'מרץ', 'אפריל', 'מאי', 'יוני', 'יולי', 'אוגוסט', 'ספטמבר', 'אוקטובר',
              'נובמבר', 'דצמבר']


def jload(name):
    with open(os.path.join(ROOT, 'data', name), encoding='utf-8') as f:
        return json.load(f)


AUTHORS = {}   # slug -> name, from data/authors.yml (see load_lists)
CATS = {}      # slug -> {'name', 'parent'}, from data/categories.yml
TAGS = jload('tags.json')
REDIRECTS = jload('redirects.json')
REDIRECTS.update(CFG.get('extra_redirects') or {})
if os.path.exists(os.path.join(ROOT, 'data', 'extra_redirects.json')):
    REDIRECTS.update(jload('extra_redirects.json'))

# ------------------------------------------------------------------ helpers
UPLOADS_DIR = os.path.join(ROOT, 'static', 'wp-content', 'uploads')
LOCAL_UPLOADS = set()
for dp, _, files in os.walk(UPLOADS_DIR):
    for fn in files:
        LOCAL_UPLOADS.add(os.path.relpath(os.path.join(dp, fn), UPLOADS_DIR).replace(os.sep, '/'))
missing_media = set()


def u(path):
    """Site-relative link -> link that works under BASE_PATH."""
    if not path:
        return BASE + '/'
    if path.startswith('/wp-content/uploads/'):
        return media(path)
    return BASE + path if path.startswith('/') and not path.startswith('//') else path


MEDIA_MAP = {}
if os.path.exists(os.path.join(ROOT, 'data', 'media-map.json')):
    MEDIA_MAP = jload('media-map.json')


def media(path):
    """/wp-content/uploads/... -> the optimised local copy, or the old server while it's missing."""
    from urllib.parse import unquote
    rel, _, frag = path[len('/wp-content/uploads/'):].partition('#')
    orig = unquote(rel.split('?')[0])
    dec = MEDIA_MAP.get(orig, orig)
    if dec in LOCAL_UPLOADS or not FALLBACK:
        return BASE + '/wp-content/uploads/' + quote(dec, safe="/-._~!$&'()*+,;=:@")
    missing_media.add(orig)
    return FALLBACK + quote(orig)


ATTR_RE = re.compile(r'((?:href|src|poster)=["\'])(/(?!/)[^"\']*)')


def fix_body(h):
    return ATTR_RE.sub(lambda m: m.group(1) + u(m.group(2)), h)


SITE_ORIGIN = SITE_URL[:-len(BASE)] if BASE and SITE_URL.endswith(BASE) else SITE_URL


def absolute(h):
    """Body HTML with absolute links (for the RSS feed)."""
    return re.sub(r'((?:href|src)=["\'])/(?!/)', lambda m: m.group(1) + SITE_ORIGIN + '/', fix_body(h))


def heb_date(d):
    return f'{d.day} ב{HEB_MONTHS[d.month - 1]} {d.year}'


def strip_tags(h):
    h = re.sub(r'<(script|style|iframe|blockquote)[^>]*>.*?</\1>', ' ', h, flags=re.S)
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', h))).strip()


def summary_text(p):
    if p.get('_summary') is None:
        text = p.get('excerpt') or strip_tags(p['teaser'] or p['rest'])
        words = text.split()
        p['_summary'] = ' '.join(words[:40]) + ('&hellip;' if len(words) > 40 else '')
    return p['_summary']


THUMBS_DIR = os.path.join(ROOT, 'static', 'thumbs')
THUMB_SIZE = (480, 266)
_thumb_cache = {}
# which image each saved thumbnail was made from, so a changed featured image gets a new thumbnail
THUMB_SOURCES_PATH = os.path.join(ROOT, 'data', 'thumb_sources.json')
try:
    THUMB_SOURCES = json.load(open(THUMB_SOURCES_PATH, encoding='utf-8'))
except (OSError, ValueError):
    THUMB_SOURCES = {}
_thumb_sources_before = dict(THUMB_SOURCES)


FRAME = 1038 / 576          # the theme's featured-image frame
_ratio_cache = {}


def image_file(p):
    from urllib.parse import unquote
    rel = unquote(p['image'][len('/wp-content/uploads/'):])
    return os.path.join(UPLOADS_DIR, MEDIA_MAP.get(rel, rel))


def contain_image(p):
    """True when the post's image is too tall (or too wide) for the frame to be cropped nicely:
    such images are shown whole on a blurred backdrop instead of being cut."""
    if not p.get('image'):
        return False
    pid = p['id']
    if pid not in _ratio_cache:
        r = None
        src = image_file(p)
        if os.path.exists(src):
            try:
                from PIL import Image
                with Image.open(src) as im:
                    r = im.width / im.height
            except Exception:  # noqa: BLE001
                pass
        _ratio_cache[pid] = r
    r = _ratio_cache[pid]
    return r is not None and abs(r / FRAME - 1) > 0.1


def thumb(p):
    """Small cropped copy of a post's image for list pages (made once, kept in static/thumbs)."""
    if not p.get('image'):
        return None
    pid = p['id']
    if pid in _thumb_cache:
        return _thumb_cache[pid]
    whole = contain_image(p)
    name = f'{pid}-w.webp' if whole else f'{pid}.webp'
    dst = os.path.join(THUMBS_DIR, name)
    made_from = THUMB_SOURCES.get(name)
    if os.path.exists(dst) and made_from is not None and made_from != p['image']:
        os.remove(dst)          # the post's image was changed since this thumbnail was made
    if not os.path.exists(dst):
        src = image_file(p)
        if os.path.exists(src):
            try:
                from PIL import Image, ImageOps, ImageFilter, ImageEnhance
                os.makedirs(THUMBS_DIR, exist_ok=True)
                with Image.open(src) as im:
                    im = im.convert('RGB')
                    if whole:   # whole image on a blurred, darkened copy of itself
                        bg = ImageOps.fit(im, THUMB_SIZE, Image.LANCZOS).filter(ImageFilter.GaussianBlur(14))
                        bg = ImageEnhance.Brightness(bg).enhance(0.55)
                        fg = im.copy()
                        fg.thumbnail(THUMB_SIZE, Image.LANCZOS)
                        bg.paste(fg, ((THUMB_SIZE[0] - fg.width) // 2, (THUMB_SIZE[1] - fg.height) // 2))
                        bg.save(dst, 'WEBP', quality=74, method=4)
                    else:
                        ImageOps.fit(im, THUMB_SIZE, Image.LANCZOS).save(dst, 'WEBP', quality=72, method=4)
            except Exception as e:  # noqa: BLE001
                print('thumb failed', src, e, file=sys.stderr)
    if os.path.exists(dst):
        THUMB_SOURCES[name] = p['image']
    url = f'{BASE}/thumbs/{name}' if os.path.exists(dst) else media(p['image'])
    _thumb_cache[pid] = url
    return url


SHARE_DIR = os.path.join(ROOT, 'static', 'og')
SHARE_SIZE = (1200, 630)      # what Facebook shows as a large link-preview image
_share_cache = {}


def share_image(p):
    """(address, width, height) of the image link previews (Facebook, WhatsApp) show for a post.
    A tall or square featured image would be shown by Facebook only as a small thumbnail beside the
    link, so those get a wide 1200x630 copy (the whole image on a blurred backdrop), made once and kept
    in static/og. Wide images are used as they are."""
    if not p.get('image'):
        return None
    pid = p['id']
    if pid in _share_cache:
        return _share_cache[pid]
    src = image_file(p)
    dims = None
    if os.path.exists(src):
        try:
            from PIL import Image
            with Image.open(src) as im:
                dims = im.size
        except Exception:  # noqa: BLE001
            pass
    url = media(p['image'])
    url = url if url.startswith('http') else SITE_URL + p['image']
    res = (url, dims[0], dims[1]) if dims else (url, None, None)
    if dims and dims[0] / dims[1] < 1.3:
        name = f'{pid}.jpg'
        key = f'og/{name}'
        dst = os.path.join(SHARE_DIR, name)
        if os.path.exists(dst) and THUMB_SOURCES.get(key) not in (None, p['image']):
            os.remove(dst)      # the post's image was changed since this copy was made
        if not os.path.exists(dst):
            try:
                from PIL import Image, ImageOps, ImageFilter, ImageEnhance
                os.makedirs(SHARE_DIR, exist_ok=True)
                with Image.open(src) as im:
                    im = im.convert('RGB')
                    bg = ImageOps.fit(im, SHARE_SIZE, Image.LANCZOS).filter(ImageFilter.GaussianBlur(24))
                    bg = ImageEnhance.Brightness(bg).enhance(0.5)
                    fg = im.copy()
                    fg.thumbnail(SHARE_SIZE, Image.LANCZOS)
                    bg.paste(fg, ((SHARE_SIZE[0] - fg.width) // 2, (SHARE_SIZE[1] - fg.height) // 2))
                    bg.save(dst, 'JPEG', quality=84, optimize=True, progressive=True)
            except Exception as e:  # noqa: BLE001
                print('share image failed', src, e, file=sys.stderr)
        if os.path.exists(dst):
            THUMB_SOURCES[key] = p['image']
            res = (f'{SITE_URL}/og/{name}', *SHARE_SIZE)
    _share_cache[pid] = res
    return res


def share_text(p, words=35):
    """Plain-text opening of a post for meta descriptions and link previews."""
    text = p.get('description') or p.get('excerpt') or strip_tags(p['teaser'] or p['rest'])
    w = text.split()
    return ' '.join(w[:words]) + ('…' if len(w) > words else '')


def cat_chain(slug):
    chain = []
    while slug and slug in CATS and slug not in chain:
        chain.insert(0, slug)
        slug = CATS[slug].get('parent')
    return chain


def cat_url(slug):
    return '/category/' + '/'.join(cat_chain(slug) or [slug]) + '/'


def tag_url(slug):
    return f'/tag/{slug}/'


def author_url(login):
    return f'/author/{login}/'


# ------------------------------------------------------------------ content
FM_RE = re.compile(r'^---\n(.*?)\n---\n?(.*)$', re.S)

# A link that sits alone on its line (YouTube, X/Twitter, Facebook, Instagram, Vimeo, an .mp3 …)
# becomes an embedded player, like WordPress does. Posts keep just the link, so they stay easy to edit.
_URL = r'https?://[^\s<>"\']+'
AUTO_RE = re.compile(r'(^|<p[^>]*>|<br\s*/?>|</p>|<div[^>]*>|</div>|</figure>|</blockquote>|</h[1-6]>|</ul>|</ol>)'
                     r'([ \t]*\n?[ \t]*)(' + _URL + r')(?=\s*(?:<br\s*/?>|</p>|</div>|<p[\s>]|<div[\s>]|<figure|<h[1-6]|$))',
                     re.M)
AUTO_LINK_RE = re.compile(r'<p>\s*<a href="(' + _URL + r')"[^>]*>\s*\1\s*</a>\s*</p>')


def autoembed(h, flags):
    def one(m):
        e = embeds.embed_html(html.unescape(m.group(3)), flags)
        return m.group(1) + m.group(2) + e if e else m.group(0)

    def link(m):
        e = embeds.embed_html(html.unescape(m.group(1)), flags)
        return e or m.group(0)
    return AUTO_RE.sub(one, AUTO_LINK_RE.sub(link, h))


def slugify(text):
    text = re.sub(r'[\s_/]+', '-', str(text).strip().lower())
    return re.sub(r'[^\w\-א-ת]', '', text).strip('-') or 'post'


def load_lists():
    """Writers and categories, edited in Pages CMS ("כותבים", "קטגוריות"). Entries that are not active
    are only hidden from the editor's choices; they still name the older posts."""
    def items(name, key):
        data = yaml.safe_load(open(os.path.join(ROOT, 'data', name), encoding='utf-8')) or {}
        return data.get(key) or []
    for a in items('authors.yml', 'authors'):
        name = str(a.get('name') or '').strip()
        if name:
            AUTHORS[str(a.get('slug') or '').strip() or slugify(name)] = name
    for c in items('categories.yml', 'categories'):
        name = str(c.get('name') or '').strip()
        if name:
            parent = str(c.get('parent') or '').strip()
            CATS[str(c.get('slug') or '').strip() or slugify(name)] = {'name': name, 'parent': slugify(parent) if parent else None}


load_lists()


def parse_date(v):
    v = str(v).replace('T', ' ').strip()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return dt.datetime.strptime(v[:len(dt.datetime(2000, 1, 1).strftime(fmt))], fmt)
        except ValueError:
            pass
    raise ValueError(f'bad date: {v}')


class Post(dict):
    __getattr__ = dict.get


def load_items(kind):
    items = []
    base = os.path.join(ROOT, 'content', kind)
    for dp, _, files in os.walk(base):
        for fn in sorted(files):
            if not fn.endswith('.html'):
                continue
            text = open(os.path.join(dp, fn), encoding='utf-8').read()
            m = FM_RE.match(text)
            if not m:
                print('skipping (no front matter):', fn, file=sys.stderr)
                continue
            p = Post(yaml.safe_load(m.group(1)) or {})
            if p.get('draft') is True:          # saved in the editor but not published yet
                continue
            body = (m.group(2) or p.pop('body', '') or '').strip()
            if '<!--more-->' in body:
                teaser, rest = body.split('<!--more-->', 1)
                p['has_more'] = True
            else:
                teaser, rest = body, ''
                p['has_more'] = False
            flags = set(p.get('embeds') or [])
            p['teaser'] = autoembed(teaser.strip(), flags)
            p['rest'] = autoembed(rest.strip(), flags)
            p['embeds'] = sorted(flags)
            p['dt'] = parse_date(p.get('date') or dt.datetime.fromtimestamp(os.path.getmtime(os.path.join(dp, fn))))
            p['kind'] = kind
            stem = re.sub(r'^\d{4}-\d\d-\d\d-', '', fn[:-5])
            if not p.get('id'):   # posts made in the editor: a stable number from the file name
                p['id'] = 500000000 + int(hashlib.md5(fn.encode()).hexdigest()[:7], 16)
            if not p.get('url'):
                slug = slugify(p.get('slug') or p.get('title') or stem)
                p['url'] = (f'/{p["dt"]:%Y/%m/%d}/{slug}/' if kind == 'posts' else f'/{slug}/')
            if p.get('author_name'):          # a writer who isn't on the list yet
                p['author'] = slugify(p['author_name'])
                AUTHORS.setdefault(p['author'], p['author_name'])
            if not p.get('author'):
                p['author'] = CFG.get('default_author', 'idanb')
            p['categories'] = [c for c in (p.get('categories') or []) if c] or (['כללי'] if kind == 'posts' else [])
            tags = []
            for t in p.get('tags') or []:          # tags may be slugs (old posts) or plain names (new posts)
                t = str(t).strip()
                if not t:
                    continue
                if t not in TAGS:
                    sl = slugify(t)
                    TAGS.setdefault(sl, t)
                    t = sl
                tags.append(t)
            p['tags'] = tags
            if p.get('image') and not str(p['image']).startswith('/'):
                p['image'] = '/' + str(p['image'])
            p['comments'] = int(p.get('comments') or 0)
            items.append(p)
    return items


NEW_COMMENTS = defaultdict(list)   # post id -> approved comments sent through the site's form
_new_dir = os.path.join(ROOT, 'content', 'comments', 'new')
if os.path.isdir(_new_dir):
    for _fn in sorted(os.listdir(_new_dir)):
        if not _fn.endswith(('.yml', '.yaml')):
            continue
        try:
            _c = yaml.safe_load(open(os.path.join(_new_dir, _fn), encoding='utf-8')) or {}
        except Exception as e:  # noqa: BLE001
            print('bad comment file', _fn, e, file=sys.stderr)
            continue
        if not _c.get('approved') or not _c.get('post_id') or not str(_c.get('text') or '').strip():
            continue
        _paras = [p.strip() for p in re.split(r'\n\s*\n', str(_c['text']).strip()) if p.strip()]
        _html = ''.join('<p>' + re.sub(r'(https?://[^\s<]+)', r'<a href="\1" rel="nofollow ugc noopener" target="_blank">\1</a>',
                                       html.escape(p)).replace('\n', '<br>\n') + '</p>' for p in _paras)
        NEW_COMMENTS[int(_c['post_id'])].append({
            'id': int(_c.get('id') or 0), 'parent': int(_c.get('parent') or 0), 'author': str(_c.get('author') or 'אנונימי'),
            'url': '', 'date': str(_c.get('date') or '')[:19].replace('T', ' '), 'html': _html})


def comments_for(pid):
    path = os.path.join(ROOT, 'content', 'comments', f'{pid}.json')
    flat = json.load(open(path, encoding='utf-8')) if os.path.exists(path) else []
    flat = flat + [dict(c) for c in NEW_COMMENTS.get(pid, [])]
    if not flat:
        return []
    by_parent = defaultdict(list)
    ids = {c['id'] for c in flat}
    for c in flat:
        c['dt'] = dt.datetime.strptime(c['date'][:19], '%Y-%m-%d %H:%M:%S')
        c['html'] = Markup(fix_body(c['html']))
        by_parent[c['parent'] if c['parent'] in ids else 0].append(c)

    def tree(parent):
        out = []
        for c in by_parent.get(parent, []):
            c['children'] = tree(c['id'])
            out.append(c)
        return out
    return tree(0)


# ------------------------------------------------------------------ render
env = Environment(loader=FileSystemLoader(os.path.join(ROOT, 'templates')),
                  autoescape=select_autoescape(['html', 'xml']), trim_blocks=True, lstrip_blocks=True)
env.globals.update(u=u, media=media, summary_text=summary_text, thumb=thumb, share_image=share_image, share_text=share_text, contain_image=contain_image, heb_date=heb_date, cat_url=cat_url, tag_url=tag_url,
                   author_url=author_url, CATS=CATS, TAGS=TAGS, AUTHORS=AUTHORS, cfg=CFG, BASE=BASE,
                   SITE_URL=SITE_URL)
env.filters['body'] = lambda h: Markup(fix_body(h))
written = 0


def out_path(url):
    url = url.split('#')[0]
    p = os.path.join(OUT, url.strip('/'))
    if url.endswith('/') or url == '':
        p = os.path.join(p, 'index.html')
    return p


def write(url, content):
    global written
    p = out_path(url)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(content)
    written += 1


def paginate_links(cur, total, base_url):
    def page_url(n):
        return base_url if n == 1 else f'{base_url}page/{n}/'
    links = []
    if cur > 1:
        links.append(('prev', page_url(cur - 1), '→ הקודם'))
    dots = False
    for n in range(1, total + 1):
        if n == cur:
            links.append(('current', None, str(n)))
            dots = True
        elif n <= 1 or n > total - 1 or abs(n - cur) <= 1:
            links.append(('num', page_url(n), str(n)))
            dots = True
        elif dots:
            links.append(('dots', None, '…'))
            dots = False
    if cur < total:
        links.append(('next', page_url(cur + 1), 'הבא ←'))
    return links


def render_list(base_url, posts, title=None, kind='home', description=None, body_class='home blog', summary=False):
    tpl = env.get_template('list.html')
    total = max(1, (len(posts) + PER_PAGE - 1) // PER_PAGE)
    for n in range(1, total + 1):
        chunk = posts[(n - 1) * PER_PAGE:n * PER_PAGE]
        flags = set()
        for p in chunk:
            flags.update(p.get('embeds') or [])
        url = base_url if n == 1 else f'{base_url}page/{n}/'
        page_title = title or ''
        if n > 1:
            page_title = (page_title + ' | ' if page_title else '') + f'עמוד {n}'
        write(url, tpl.render(posts=chunk, archive_title=title, archive_description=description,
                              page_title=page_title, pagination=paginate_links(n, total, base_url) if total > 1 else [],
                              embeds=set(), body_class=body_class, canonical=url, page_num=n,
                              is_list=True,
                              summary=summary))


def main():
    t0 = dt.datetime.now()
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)

    posts = sorted(load_items('posts'), key=lambda p: (p['dt'], p['id']), reverse=True)
    for p in posts:
        p['comments'] = int(p.get('comments') or 0) + len(NEW_COMMENTS.get(p['id'], []))
    pages = load_items('pages')
    by_url = {p['url']: p for p in posts + pages}

    # taxonomies
    cat_posts, tag_posts, auth_posts = defaultdict(list), defaultdict(list), defaultdict(list)
    month_posts, year_posts = defaultdict(list), defaultdict(list)
    for p in posts:
        seen = set()
        for c in p['categories']:
            for anc in cat_chain(c) or [c]:
                if anc not in seen:
                    cat_posts[anc].append(p)
                    seen.add(anc)
        for tg in p['tags']:
            tag_posts[tg].append(p)
        auth_posts[p['author']].append(p)
        month_posts[(p['dt'].year, p['dt'].month)].append(p)
        year_posts[p['dt'].year].append(p)

    # sidebar & header are the same on every page: render once
    def norm_link(link):
        """'https://multiversesite.com/2016/05/06/x/' or '/multiversesite/2016/…' -> '/2016/05/06/x/'"""
        from urllib.parse import unquote, urlparse
        link = str(link or '').strip()
        if not link:
            return ''
        pu = urlparse(link)
        if pu.scheme and pu.netloc and not re.search(r'multiversesite|github\.io', pu.netloc):
            return link                       # an outside address: keep as is
        path = unquote(pu.path or '/')
        if BASE and path.startswith(BASE + '/'):
            path = path[len(BASE):]
        path = re.sub(r'^/multiversesite(?=/)', '', path) if 'github.io' in pu.netloc else path
        if not path.endswith('/') and '.' not in path.rsplit('/', 1)[-1]:
            path += '/'
        return path

    top = []
    thumbs_dir = os.path.join(OUT, 'assets', 'thumbs')
    os.makedirs(thumbs_dir, exist_ok=True)
    # the most-viewed list is refreshed from the site statistics (tools/top_posts.py); the list in
    # site.yml is used until there are statistics
    top_urls = CFG.get('top_posts') or []
    try:
        auto = json.load(open(os.path.join(ROOT, 'data', 'top_posts.json'), encoding='utf-8'))
        auto_urls = [u for u in auto.get('posts') or [] if by_url.get(norm_link(u))]
        if len(auto_urls) >= 4:
            top_urls = auto_urls[:int(CFG.get('top_posts_count') or 8)]
    except (OSError, ValueError):
        pass
    for url in top_urls:
        p = by_url.get(norm_link(url))
        if not p:
            print('top_posts: no post at', url, file=sys.stderr)
            continue
        img = media(p['image']) if p.get('image') else None
        if p.get('image'):
            src = image_file(p)
            if os.path.exists(src):
                try:
                    from PIL import Image, ImageOps
                    im = ImageOps.fit(Image.open(src).convert('RGB'), (200, 200))
                    name = f'{p["id"]}.jpg'
                    im.save(os.path.join(thumbs_dir, name), quality=82, optimize=True, progressive=True)
                    img = f'{BASE}/assets/thumbs/{name}'
                except Exception as e:  # noqa: BLE001
                    print('thumb failed', src, e, file=sys.stderr)
        top.append({'url': p['url'], 'title': p['title'], 'img': img})
    months = [{'y': y, 'm': m, 'name': f'{HEB_MONTHS[m - 1]} {y}', 'count': len(v), 'url': f'/{y}/{m:02d}/'}
              for (y, m), v in sorted(month_posts.items(), reverse=True)]

    def entry(it):
        it = it or {}
        if it.get('cat'):
            return {'title': it.get('title') or CATS.get(it['cat'], {}).get('name', it['cat']), 'url': cat_url(it['cat'])}
        return {'title': it.get('title') or '', 'url': norm_link(it.get('link') or it.get('page') or '/')}
    menu = []
    for item in CFG.get('menu') or []:
        e = entry(item)
        e['children'] = [entry(c) for c in (item or {}).get('children') or []]
        menu.append(e)
    widgets = CFG.get('sidebar') or [{'type': t} for t in ('top_posts', 'facebook', 'rss', 'recent', 'archives')]
    cats_list = sorted(((CATS.get(c, {}).get('name', c), cat_url(c), len(v)) for c, v in cat_posts.items()
                        if not CATS.get(c, {}).get('parent')), key=lambda x: -x[2])
    env.globals['sidebar'] = Markup(env.get_template('_sidebar.html').render(
        widgets=widgets, top=top, posts=posts, months=months, cats_list=cats_list))
    env.globals['menu'] = menu

    # singles
    single = env.get_template('single.html')
    for i, p in enumerate(posts):
        prev_p = posts[i + 1] if i + 1 < len(posts) else None
        next_p = posts[i - 1] if i > 0 else None
        write(p['url'], single.render(post=p, prev=prev_p, next=next_p, comments=comments_for(p['id']),
                                      embeds=set(p.get('embeds') or []), page_title=p['title'],
                                      body_class='single single-post', canonical=p['url'], is_singular=True))
    for p in pages:
        write(p['url'], single.render(post=p, comments=[], embeds=set(p.get('embeds') or []), page_title=p['title'],
                                      body_class='page', canonical=p['url'], is_page=True, is_singular=True))

    # lists
    render_list('/', posts)
    for slug, lst in cat_posts.items():
        name = CATS.get(slug, {}).get('name', slug)
        render_list(cat_url(slug), lst, title=f'ארכיון קטגוריה: {name}', body_class='archive category')
    for slug, lst in tag_posts.items():
        render_list(tag_url(slug), lst, title=f'ארכיון תגית: {TAGS.get(slug, slug)}', body_class='archive tag', summary=True)
    for login, lst in auth_posts.items():
        render_list(author_url(login), lst, title=f'כל הפוסטים של {AUTHORS.get(login, login)}',
                    body_class='archive author', summary=True)
    for (y, m), lst in month_posts.items():
        render_list(f'/{y}/{m:02d}/', lst, title=f'ארכיון חודשי: {HEB_MONTHS[m - 1]} {y}', body_class='archive date', summary=True)
    for y, lst in year_posts.items():
        render_list(f'/{y}/', lst, title=f'ארכיון שנתי: {y}', body_class='archive date', summary=True)

    # search index
    idx = []
    for p in posts:
        text = p.get('excerpt') or strip_tags(p['teaser'] or p['rest'])
        idx.append({'t': p['title'], 'u': p['url'], 'd': p['dt'].strftime('%Y-%m-%d'),
                    'x': text[:180], 'c': ' '.join(CATS.get(c, {}).get('name', c) for c in p['categories']),
                    'g': ' '.join(TAGS.get(t, t) for t in p['tags']),
                    'i': p.get('image') and media(p['image'])})
    with open(os.path.join(OUT, 'search-index.json'), 'w', encoding='utf-8') as f:
        json.dump(idx, f, ensure_ascii=False, separators=(',', ':'))
    write('/search/', env.get_template('search.html').render(page_title='חיפוש', body_class='search', canonical='/search/', is_list=True))
    write('/404.html', env.get_template('404.html').render(page_title='הדף לא נמצא', body_class='error404'))

    # redirects
    redir = env.get_template('redirect.html')
    for src, dst in REDIRECTS.items():
        if os.path.exists(out_path(src)):
            continue
        write(src if src.endswith('/') else src + '/', redir.render(target=u(dst)))

    # feed + sitemap + robots
    # email-friendly feed: a JPEG copy of each featured image (enclosure) and a plain-text summary
    from zoneinfo import ZoneInfo
    tz = ZoneInfo('Asia/Jerusalem')
    feed_dir = os.path.join(OUT, 'assets', 'feed')
    os.makedirs(feed_dir, exist_ok=True)
    feed_items = []
    for p in posts[:20]:
        enc = None
        if p.get('image') and os.path.exists(image_file(p)):
            try:
                from PIL import Image
                with Image.open(image_file(p)) as im:
                    im = im.convert('RGB')
                    if im.width > 600:
                        im = im.resize((600, round(im.height * 600 / im.width)), Image.LANCZOS)
                    dst = os.path.join(feed_dir, f'{p["id"]}.jpg')
                    im.save(dst, 'JPEG', quality=82, optimize=True, progressive=True)
                enc = {'url': f'{SITE_ORIGIN}{BASE}/assets/feed/{p["id"]}.jpg', 'length': os.path.getsize(dst)}
            except Exception as e:  # noqa: BLE001
                print('feed image failed', p['id'], e, file=sys.stderr)
        words = (p.get('excerpt') or strip_tags(p['teaser'] or p['rest'])).split()
        summary = ' '.join(words[:45]) + ('…' if len(words) > 45 else '')
        feed_items.append({'p': p, 'enc': enc, 'summary': summary,
                           'link': SITE_URL + quote(p['url']),
                           'date': p['dt'].replace(tzinfo=tz).strftime('%a, %d %b %Y %H:%M:%S %z')})
    feed = env.get_template('feed.xml').render(items=feed_items, absolute=absolute, now=dt.datetime.now(dt.timezone.utc))
    write('/feed/', feed)
    write('/feed.xml', feed)
    sm = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
          f'<url><loc>{SITE_URL}/</loc></url>']
    for p in pages + posts:
        sm.append(f'<url><loc>{html.escape(SITE_URL + quote(p["url"]))}</loc><lastmod>{p["dt"]:%Y-%m-%d}</lastmod></url>')
    for slug in cat_posts:
        sm.append(f'<url><loc>{html.escape(SITE_URL + quote(cat_url(slug)))}</loc></url>')
    sm.append('</urlset>')
    write('/sitemap.xml', '\n'.join(sm))
    write('/robots.txt', f'User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n')
    write('/.nojekyll', '')
    if os.environ.get('CNAME'):
        write('/CNAME', os.environ['CNAME'].strip() + '\n')

    # static files (hard-link when possible, it's fast and saves space)
    src_static = os.path.join(ROOT, 'static')
    for dp, _, files in os.walk(src_static):
        rel = os.path.relpath(dp, src_static)
        dst_dir = os.path.join(OUT, rel)
        os.makedirs(dst_dir, exist_ok=True)
        for fn in files:
            s, d = os.path.join(dp, fn), os.path.join(dst_dir, fn)
            try:
                os.link(s, d)
            except OSError:
                shutil.copy2(s, d)

    if THUMB_SOURCES != _thumb_sources_before:
        with open(THUMB_SOURCES_PATH, 'w', encoding='utf-8') as f:
            json.dump(THUMB_SOURCES, f, ensure_ascii=False, indent=0, sort_keys=True)
    print(f'Built {written} pages, {len(posts)} posts, {len(pages)} pages in '
          f'{(dt.datetime.now() - t0).total_seconds():.1f}s; images loaded from old server: {len(missing_media)}')


if __name__ == '__main__':
    main()
