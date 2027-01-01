#!/usr/bin/env python3
"""Add a post to the site from a Facebook group post (used by the scheduled group agent).

Usage:
    python3 tools/add_post.py post.json

post.json:
{
  "fb_id": "1234567890",                 # the Facebook post id (used to avoid duplicates)
  "fb_url": "https://www.facebook.com/groups/.../posts/1234567890/",
  "author": "שם הכותב כפי שמופיע בפייסבוק",
  "date": "2026-11-01 14:05:00",         # local Israel time of the Facebook post
  "title": "optional title",             # default: first line of the text
  "text": "the post text, as plain text (line breaks kept)",
  "images": ["/path/to/img1.jpg", ...],  # local files, optional
  "categories": ["ביקורות-קולנוע"],      # optional, slugs from data/categories.yml
  "force": true,                         # optional: import even if older than after_id
  "tags": ["מארוול", "ספיידר-מן"],       # optional: existing tag slugs from data/tags.json
  "group": "ComicFansIsrael"             # optional: key of a group in "source_groups" in
                                         # data/facebook.json; default = the main group (אולם ומלואו)
}

Prints the new post's URL, or "SKIP <reason>" when the post was already added
or its author isn't on the list in data/facebook.json.
"""
import datetime as dt
import html
import json
import os
import re
import sys

import yaml
from PIL import Image, ImageOps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import embeds  # noqa: E402

CONFIG = os.path.join(ROOT, 'data', 'facebook.json')
SEEN = os.path.join(ROOT, 'data', 'facebook_seen.json')


def load(path, default):
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    return default


def norm_name(s):
    return re.sub(r'\s+', ' ', s or '').strip().casefold()


def text_to_html(text, flags):
    out = []
    for block in re.split(r'\n\s*\n', text.strip()):
        lines = [l.strip() for l in block.split('\n') if l.strip()]
        if len(lines) == 1 and re.fullmatch(r'https?://\S+', lines[0]):
            e = embeds.embed_html(lines[0], flags)
            if e:
                out.append(e)
                continue
        parts = []
        for line in lines:
            esc = html.escape(line, quote=False)
            esc = re.sub(r'(https?://[^\s<]+)', lambda m: f'<a href="{m.group(1)}">{m.group(1)}</a>', esc)
            parts.append(esc)
        out.append('<p>' + '<br />\n'.join(parts) + '</p>')
    return out


def save_image(src, rel_base):
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert('RGB')
        if im.width > 1200:
            im = im.resize((1200, round(im.height * 1200 / im.width)), Image.LANCZOS)
        rel = rel_base + '.webp'
        dst = os.path.join(ROOT, 'static', 'wp-content', 'uploads', rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        im.save(dst, 'WEBP', quality=78, method=4)
        return rel, im.width, im.height


def mark(ids, reason):
    """Record Facebook post ids as handled (e.g. skipped as off-topic) so later runs ignore them."""
    seen = load(SEEN, {})
    for i in ids:
        seen.setdefault(str(i), reason)
    with open(SEEN, 'w', encoding='utf-8') as f:
        json.dump(seen, f, ensure_ascii=False, indent=1, sort_keys=True)


def site_share_reason(fb_id, text):
    """Why this group post is a share of a post that is already on the site, or '' if it isn't.
    Such posts must not come back to the site as new posts (see tools/fb/site_to_group.py)."""
    shared = (load(os.path.join(ROOT, 'data', 'facebook_shared.json'), {}) or {}).get('posts') or {}
    if any(f'/posts/{fb_id}/' in str(v.get('facebook_url') or '') for v in shared.values()):
        return 'פוסט מהאתר ששותף בקבוצה'
    if 'multiversesite.com' in text.lower():
        return 'קישור לכתבה מהאתר'
    norm = lambda t: re.sub(r'\s+', ' ', re.sub(r'[\u05f3’`]', "'", re.sub(r'[\u05f4“”]', '"', str(t)))).strip()
    body = norm(text)
    recent = (dt.date.today() - dt.timedelta(days=120)).isoformat()
    fm_re = re.compile(r'\A---\r?\n(.*?\r?\n)---\r?\n', re.S)
    for dp, _, files in os.walk(os.path.join(ROOT, 'content', 'posts')):
        for fn in files:
            if not fn.endswith('.html') or fn[:10] < recent[:4]:
                continue
            m = fm_re.match(open(os.path.join(dp, fn), encoding='utf-8').read())
            fm = (yaml.safe_load(m.group(1)) or {}) if m else {}
            if fm.get('source') == 'facebook' or str(fm.get('date') or '')[:10] < recent:
                continue
            title = norm(fm.get('title') or '')
            if len(title) >= 15 and title in body:
                return f'שיתוף של הכתבה מהאתר "{title[:60]}"'
    return ''


def group_config(cfg, key):
    """Settings of the group a post comes from. The main group (אולם ומלואו) keeps its settings at the
    top level of data/facebook.json; every other group is an entry in "source_groups"."""
    if not key or key == cfg.get('main_group_key', 'ulammale'):
        return None, cfg
    for g in cfg.get('source_groups') or []:
        if str(g.get('key')) == key:
            return g, g
    raise SystemExit(f'unknown group "{key}" (not in source_groups in data/facebook.json)')


def set_after(key, fb_id):
    """add_post.py --set-after <group key> <id>: move a group's starting point forward (never back)."""
    cfg = load(CONFIG, {})
    _, g = group_config(cfg, key)
    if not g.get('after_id') or int(fb_id) > int(g['after_id']):
        g['after_id'] = str(fb_id)
        with open(CONFIG, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
            f.write('\n')
    print(key, 'after_id =', g.get('after_id'))


def plain(t):
    t = re.sub(r'<[^>]+>', ' ', str(t))
    t = html.unescape(t)
    t = re.sub(r'[\u05f4“”]', '"', t)
    t = re.sub(r'[\u05f3’`]', "'", t)
    return re.sub(r'\s+', ' ', t).strip()


def cross_post_reason(group_key, text):
    """The same writing posted in two of the groups comes to the site once: if a post imported from
    another group has the same opening, this one is skipped."""
    body = plain(text)
    head = body[:120]
    if len(head) < 40:
        return ''
    recent = (dt.date.today() - dt.timedelta(days=60)).isoformat()
    fm_re = re.compile(r'\A---\r?\n(.*?\r?\n)---\r?\n(.*)\Z', re.S)
    for dp, _, files in os.walk(os.path.join(ROOT, 'content', 'posts')):
        for fn in files:
            if not fn.endswith('.html') or fn[:10] < recent:
                continue
            m = fm_re.match(open(os.path.join(dp, fn), encoding='utf-8').read())
            if not m:
                continue
            fm = yaml.safe_load(m.group(1)) or {}
            if fm.get('source') != 'facebook' or (fm.get('fb_group') or 'ulammale') == (group_key or 'ulammale'):
                continue
            other = plain(str(fm.get('title') or '') + ' ' + re.sub(r'<p class="fb-source">.*', '', m.group(2), flags=re.S))
            if head in other or other[:120] in body:
                return f'אותו פוסט כבר עלה לאתר מקבוצה אחרת ({fm.get("url")})'
    return ''


def main(path):
    with open(path, encoding='utf-8') as f:
        post = json.load(f)
    cfg = load(CONFIG, {})
    seen = load(SEEN, {})
    fb_id = str(post['fb_id']).strip()
    group_key = str(post.get('group') or '').strip()
    extra, gcfg = group_config(cfg, group_key)
    if gcfg.get('after_id') and int(fb_id) <= int(gcfg['after_id']) and not post.get('force'):
        print('SKIP older than the starting point (after_id)')
        return
    if fb_id in seen:
        print('SKIP already added', seen[fb_id])
        return
    why = site_share_reason(fb_id, post.get('text') or '') or cross_post_reason(group_key, post.get('text') or '')
    if why:                                  # a group post that only passes on an article from the site
        seen[fb_id] = f'skipped: {why}'
        with open(SEEN, 'w', encoding='utf-8') as f:
            json.dump(seen, f, ensure_ascii=False, indent=1, sort_keys=True)
        print('SKIP', why)
        return

    people = {}
    for p in cfg.get('authors', []):
        for name in [p['facebook_name']] + p.get('aliases', []):
            people[norm_name(name)] = p
    person = people.get(norm_name(post.get('author')))
    if person and extra is not None and extra.get('authors') is not None \
            and person['facebook_name'] not in extra['authors']:
        person = None                        # this group only takes posts by the authors listed for it
    if not person:
        print('SKIP author not on the list:', post.get('author'))
        return
    login = person.get('site_author') or re.sub(r'[^a-z0-9]', '', fb_id)[:12]
    authors_path = os.path.join(ROOT, 'data', 'authors.yml')
    authors_doc = yaml.safe_load(open(authors_path, encoding='utf-8')) or {}
    authors_doc.setdefault('authors', [])
    if not any(str(a.get('slug')) == login for a in authors_doc['authors']):
        authors_doc['authors'].append({'name': person.get('display_name') or post['author'], 'slug': login,
                                       'active': True})
        with open(authors_path, 'w', encoding='utf-8') as f:
            yaml.safe_dump(authors_doc, f, allow_unicode=True, sort_keys=False, width=10000)

    date = dt.datetime.strptime(post['date'][:19], '%Y-%m-%d %H:%M:%S')
    if gcfg.get('start_date') and post['date'][:10] < gcfg['start_date']:
        print('SKIP posted before start_date', post['date'])
        return
    text = post.get('text', '').strip()
    first = next((l.strip() for l in text.split('\n') if l.strip()), '')
    title = (post.get('title') or first or 'פוסט מהקבוצה').strip()
    if len(title) > 90:
        title = title[:87].rsplit(' ', 1)[0] + '…'
    body_text = text
    if not post.get('title') and first and len(first) <= 90:
        body_text = text.split(first, 1)[1]   # first line became the title

    flags = set()
    blocks = text_to_html(body_text, flags) if body_text.strip() else []
    imgs = []
    for n, src in enumerate(post.get('images') or [], 1):
        rel, w, h = save_image(src, f'{date:%Y/%m}/fb-{fb_id}-{n}')
        imgs.append((rel, w, h))
    figures = [f'<figure class="wp-block-image aligncenter size-large"><img loading="lazy" decoding="async" '
               f'src="/wp-content/uploads/{rel}" width="{w}" height="{h}" alt=""></figure>' for rel, w, h in imgs[1:]]
    if not blocks and imgs:
        blocks = []
    teaser = blocks[:1]
    rest = blocks[1:] + figures
    body = '\n'.join(teaser)
    if rest:
        body += '\n\n<!--more-->\n\n' + '\n'.join(rest)
    if post.get('fb_url') and cfg.get('link_back', True):
        where = f' "{html.escape(extra["name"], quote=False)}"' if extra is not None and extra.get('name') else ''
        body += (f'\n<p class="fb-source"><a href="{html.escape(post["fb_url"], quote=True)}" target="_blank" '
                 f'rel="noopener">לפוסט המקורי בקבוצת הפייסבוק{where}</a></p>')

    known_cats = {str(c.get('slug')) for c in (yaml.safe_load(open(os.path.join(ROOT, 'data', 'categories.yml'),
                  encoding='utf-8')) or {}).get('categories') or []}
    cats = [c for c in (post.get('categories') or []) if c in known_cats] or gcfg.get('categories') \
        or cfg.get('categories') or ['כללי']
    pid = 900000 + len(seen) + 1
    while any(os.path.exists(os.path.join(ROOT, 'content', 'posts', str(y), f'{date:%Y-%m-%d}-{pid}.html'))
              for y in (date.year,)):
        pid += 1
    url = f'/{date:%Y/%m/%d}/fb-{fb_id}/'
    tags = []
    for t in list(gcfg.get('tags') or cfg.get('tags') or []) + list(post.get('tags') or []):
        t = str(t).strip()
        if t and t not in tags:
            tags.append(t)
    fm = {'id': pid, 'draft': False, 'title': title, 'date': date.strftime('%Y-%m-%d %H:%M:%S'), 'url': url, 'author': login,
          'categories': cats, 'tags': tags}
    if imgs:
        fm['image'] = f'/wp-content/uploads/{imgs[0][0]}'
    if flags:
        fm['embeds'] = sorted(flags)
    fm['source'] = 'facebook'
    fm['fb_id'] = fb_id
    if extra is not None:
        fm['fb_group'] = group_key

    out_dir = os.path.join(ROOT, 'content', 'posts', str(date.year))
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, f'{date:%Y-%m-%d}-{pid}.html'), 'w', encoding='utf-8') as f:
        f.write('---\n' + yaml.safe_dump(fm, allow_unicode=True, sort_keys=False, width=10000) + '---\n' + body + '\n')
    seen[fb_id] = url
    with open(SEEN, 'w', encoding='utf-8') as f:
        json.dump(seen, f, ensure_ascii=False, indent=1, sort_keys=True)
    print(url)


if __name__ == '__main__':
    if sys.argv[1] == '--skip':          # add_post.py --skip <reason> <id> [<id> ...]
        mark(sys.argv[3:], 'skipped: ' + sys.argv[2])
    elif sys.argv[1] == '--set-after':   # add_post.py --set-after <group key> <id>
        set_after(sys.argv[2], sys.argv[3])
    else:
        main(sys.argv[1])
