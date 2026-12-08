# -*- coding: utf-8 -*-
# 7Movies (7movies.mn) spider for TVBox / Yingxia
# Catalog & search come from 7movies.mn itself (SSR cards + /api/search).
# Playback lines are the same third-party embed players the site offers,
# built from the TMDB id (+ season/episode). VidRift is skipped: it needs a
# token handed to the player iframe via postMessage, which a spider cannot do.
#
# v2: the Cinezo line tries to resolve direct streams using the same JSON
# source APIs the Cinezo web player itself calls (flikhub / yenime /
# punkflix / vidgold), expands HLS master playlists into per-resolution
# options so the user can pick quality manually, and falls back to the
# original parse=1 embed sniffing whenever direct resolution fails.
#
# v2.1: if a master playlist is audio/video-separated (audio lives in its
# own #EXT-X-MEDIA:TYPE=AUDIO rendition), do not hand out bare video
# variant URLs — AVPlayer plays those without sound. Return the master
# playlist itself as the single option and let the player pair the groups.
import json
import re
import sys
from html import unescape
from urllib.parse import quote, urlencode, urljoin
from urllib.request import Request, urlopen

sys.path.append('..')
try:
    from base.spider import Spider as BaseSpider
except Exception:  # fallback so the file also loads standalone (local tests)
    class BaseSpider(object):
        def getName(self):
            return ''

        def init(self, extend=''):
            pass


HOST = 'https://7movies.mn'
UA = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) '
      'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1')

# (line name, url builder) — patterns taken from the site's own player code.
def _cinezo(t, i, s, e):
    if t == 'movie':
        return 'https://player.cinezo.live/embed/movie/%s?autoplay=true' % i
    return 'https://player.cinezo.live/embed/tv/%s/%s/%s?autoplay=true' % (i, s, e)


def _vidqueen(t, i, s, e):
    u = 'https://player.vidqueen.st/embed/%s/%s' % (t, i)
    if t == 'tv':
        u += '/%s/%s' % (s, e)
    return u + '?primarycolor=e8e6e1&autoplay=true'


def _vidy(t, i, s, e):
    u = 'https://www.vidy.st/%s/%s' % (t, i)
    if t == 'tv':
        u += '/%s/%s' % (s, e)
    return u + '?color=e8e6e1&autoplay=true'


def _atlantic(t, i, s, e):
    u = 'https://atlantic.st/embed/%s/%s' % (t, i)
    if t == 'tv':
        u += '/%s/%s' % (s, e)
    return u


def _vidbolt(t, i, s, e):
    if t == 'movie':
        return 'https://vidbolt.xyz/movie/%s?theme=e8e6e1&autoPlay=true' % i
    return 'https://vidbolt.xyz/tv/%s/%s/%s?theme=e8e6e1&autoPlay=true' % (i, s, e)


def _vidly(t, i, s, e):
    u = 'https://vidly.pro/%s/%s' % (t, i)
    if t == 'tv':
        u += '/%s/%s' % (s, e)
    return u


PROVIDERS = [
    ('Cinezo', _cinezo),
    ('VidQueen', _vidqueen),
    ('Vidy', _vidy),
    ('Atlantic', _atlantic),
    ('VidBolt', _vidbolt),
    ('Vidly', _vidly),
]

# ---- Cinezo direct resolution (v2) ----
# The Cinezo web player (player.cinezo.live) is a thin shell: for a given
# TMDB id it queries several JSON "source" endpoints and plays whatever
# stream URL comes back. The builders below mirror its own URL logic
# (function nr() in its app bundle).
CINEZO_EMBED_RE = re.compile(
    r'player\.cinezo\.live/embed/(movie|tv)/(\d+)(?:/(\d+)/(\d+))?')
CINEZO_REFERER = 'https://player.cinezo.live/'
# (source id, display label) in the web player's own order
CINEZO_SOURCES = [
    ('jennifer', 'Jennifer 4K'),
    ('anne', 'Anne'),
    ('scarlet', 'Scarlet'),
    ('zendaya', 'Zendaya'),
    ('berlin', 'Berlin'),
    ('sadie', 'Sadie'),
]


def _cinezo_api_url(source_id, mtype, mid, season, episode):
    if source_id == 'anne':
        if mtype == 'tv':
            return ('https://q.vidgold.vip/tv?id=%s&season=%s&episode=%s'
                    '&mode=json&sources=s1' % (mid, season, episode))
        return 'https://q.vidgold.vip/movie?id=%s&mode=json&sources=s1' % mid
    if source_id == 'jennifer':
        if mtype == 'tv':
            return 'https://punkflix.net/tv/%s/%s/%s.json' % (mid, season, episode)
        return 'https://punkflix.net/movie/%s.json' % mid
    if source_id in ('scarlet', 'zendaya'):
        extra = 'scarlet' if source_id == 'scarlet' else 'zendaya&hevc=1'
        if mtype == 'tv':
            return ('https://proxy.yenime.net/tv?id=%s&season=%s&episode=%s'
                    '&mode=json&sources=%s' % (mid, season, episode, extra))
        return ('https://proxy.yenime.net/movie?id=%s&mode=json&sources=%s'
                % (mid, extra))
    # berlin / sadie are served by the flikhub proxy
    if mtype == 'tv':
        return ('https://proxy1.flikhub.net/tv?id=%s&season=%s&episode=%s'
                '&mode=json&sources=%s&hevc=1' % (mid, season, episode, source_id))
    return ('https://proxy1.flikhub.net/movie?id=%s&mode=json&sources=%s&hevc=1'
            % (mid, source_id))


def _classify_stream(url):
    """Same classification the web player applies to a resolved URL."""
    u = url.lower()
    if '.mpd' in u or '/manifest.mpd' in u:
        return 'dash'
    if '.m3u8' in u or '/hls' in u or '/api?url=' in u or 'playlist' in u:
        return 'hls'
    return 'file'


def _height_label(height):
    if not height:
        return ''
    if height >= 2000:
        return '4K'
    return '%dP' % height


class Spider(BaseSpider):
    def getName(self):
        return '7Movies'

    def init(self, extend=''):
        pass

    # ---------- http ----------
    def _get(self, url):
        req = Request(url, headers={'User-Agent': UA, 'Referer': HOST + '/'})
        with urlopen(req, timeout=25) as resp:
            return resp.read().decode('utf-8', 'replace')

    def _get_json(self, url):
        return json.loads(self._get(url))

    # ---------- parsing ----------
    def _parse_cards(self, html_text, type_filter=None):
        """Parse the site's SSR media cards into vod dicts."""
        vods, seen = [], set()
        for m in re.finditer(r'data-navigation-href="/(movie|tv)/(\d+)"', html_text):
            mtype, mid = m.group(1), m.group(2)
            key = (mtype, mid)
            if key in seen or (type_filter and mtype != type_filter):
                continue
            seen.add(key)
            back = html_text[max(0, m.start() - 300):m.start()]
            name = ''
            labels = re.findall(r'aria-label="([^"]*)"', back)
            if labels:
                name = unescape(labels[-1])
            fwd = html_text[m.end():m.end() + 1800]
            pic = ''
            pm = re.search(r'src="(https://image\.tmdb\.org/[^"]+)"', fwd)
            if pm:
                pic = pm.group(1)
            remarks = ''
            rm = re.search(r'<b>([\d.]+)</b>\s*·\s*(?:<!--\s*-->)?(\d{4})', fwd)
            if rm:
                remarks = '★%s · %s' % (rm.group(1), rm.group(2))
            if not name:
                continue
            vods.append({
                'vod_id': '%s/%s' % (mtype, mid),
                'vod_name': name,
                'vod_pic': pic,
                'vod_remarks': remarks,
            })
        return vods

    def _classes(self):
        return [
            {'type_id': 'movie', 'type_name': '电影'},
            {'type_id': 'tv', 'type_name': '剧集'},
        ]

    # ---------- TVBox API ----------
    def homeContent(self, filter):
        result = {'class': self._classes()}
        try:
            result['list'] = self._parse_cards(self._get(HOST + '/'))[:40]
        except Exception:
            result['list'] = []
        return result

    def homeVideoContent(self):
        try:
            return {'list': self._parse_cards(self._get(HOST + '/'))[:20]}
        except Exception:
            return {'list': []}

    def categoryContent(self, tid, pg, filter, extend):
        # The site's /movies and /tv pages are server-rendered rails; the
        # ?page= parameter is ignored by the SSR output (verified), so there
        # is exactly one page of cards per category.
        if str(pg) != '1':
            return {'list': [], 'page': int(pg), 'pagecount': 1, 'limit': 0, 'total': 0}
        path = '/movies' if tid == 'movie' else '/tv'
        try:
            vods = self._parse_cards(self._get(HOST + path), type_filter=tid)
        except Exception:
            vods = []
        return {'list': vods, 'page': 1, 'pagecount': 1,
                'limit': len(vods), 'total': len(vods)}

    def searchContent(self, key, quick, pg='1'):
        if str(pg) != '1':
            return {'list': []}
        vods = []
        try:
            data = self._get_json(HOST + '/api/search?' + urlencode({'q': key}))
            for r in data.get('results', []):
                mtype = r.get('mediaType')
                if mtype not in ('movie', 'tv') or not r.get('id'):
                    continue
                remarks = ''
                if r.get('rating'):
                    remarks = '★%s' % r['rating']
                if r.get('year'):
                    remarks = (remarks + ' · ' + str(r['year'])).strip(' ·')
                vods.append({
                    'vod_id': '%s/%s' % (mtype, r['id']),
                    'vod_name': r.get('title', ''),
                    'vod_pic': r.get('poster', ''),
                    'vod_year': str(r.get('year', '')),
                    'vod_remarks': remarks,
                    'vod_content': r.get('description', ''),
                })
        except Exception:
            pass
        return {'list': vods}

    def detailContent(self, ids):
        if not ids:
            return {'list': []}
        vod_id = ids[0]
        try:
            mtype, mid = vod_id.split('/', 1)
        except ValueError:
            return {'list': []}
        vod = {'vod_id': vod_id, 'type_name': '电影' if mtype == 'movie' else '剧集'}
        # Metadata from the site's detail page OpenGraph tags.
        try:
            page = self._get('%s/%s/%s' % (HOST, mtype, mid))
        except Exception:
            page = ''
        title = re.search(r'property="og:title" content="([^"]*)"', page)
        if title:
            t = unescape(title.group(1))
            t = re.sub(r'\s*—\s*Watch on 7Movies\s*$', '', t)
            ym = re.search(r'\((\d{4})\)\s*$', t)
            if ym:
                vod['vod_year'] = ym.group(1)
                t = t[:ym.start()].strip()
            vod['vod_name'] = t
        desc = re.search(r'property="og:description" content="([^"]*)"', page)
        if desc:
            vod['vod_content'] = unescape(desc.group(1))
        img = re.search(r'property="og:image" content="([^"]*)"', page)
        if img:
            vod['vod_pic'] = img.group(1)

        play_from, play_url = [], []
        if mtype == 'movie':
            for name, build in PROVIDERS:
                play_from.append(name)
                play_url.append('正片$' + build('movie', mid, None, None))
        else:
            seasons = self._parse_seasons(page)
            # episode lists are shared by every line; fetch once per season
            season_eps = {}
            for sn in seasons:
                try:
                    data = self._get_json('%s/api/tv/%s/season/%s' % (HOST, mid, sn))
                    eps = [e for e in data.get('episodes', []) if e.get('episode_number')]
                except Exception:
                    eps = []
                if eps:
                    season_eps[sn] = sorted(eps, key=lambda x: x['episode_number'])
            for name, build in PROVIDERS:
                chunks = []
                for sn in seasons:
                    for ep in season_eps.get(sn, []):
                        en = ep['episode_number']
                        label = 'S%sE%s' % (sn, en)
                        if ep.get('name'):
                            label += ' ' + ep['name']
                        chunks.append('%s$%s' % (label, build('tv', mid, sn, en)))
                if chunks:
                    play_from.append(name)
                    play_url.append('#'.join(chunks))
        vod['vod_play_from'] = '$$$'.join(play_from)
        vod['vod_play_url'] = '$$$'.join(play_url)
        return {'list': [vod]}

    def _parse_seasons(self, page):
        """Extract season numbers (>=1) from the TMDB payload embedded in the
        TV detail page's RSC stream."""
        if not page:
            return [1]
        flat = page.replace('\\"', '"')
        i = flat.find('"seasons":[')
        if i < 0:
            return [1]
        j = flat.find('],"spoken_languages"', i)
        region = flat[i:j if j > i else i + 40000]
        counts = re.findall(r'"episode_count":(\d+)', region)
        numbers = re.findall(r'"season_number":(\d+)', region)
        seasons = []
        for cnt, num in zip(counts, numbers):
            n = int(num)
            if n >= 1 and int(cnt) > 0 and n not in seasons:
                seasons.append(n)
        return seasons or [1]

    # ---------- Cinezo direct resolution (v2) ----------
    def _cz_fetch(self, url, timeout=6):
        req = Request(url, headers={'User-Agent': UA,
                                     'Referer': CINEZO_REFERER,
                                     'Accept': '*/*'})
        with urlopen(req, timeout=timeout) as resp:
            return resp.read().decode('utf-8', 'replace')

    def _cz_fetch_json(self, url, timeout=6):
        return json.loads(self._cz_fetch(url, timeout))

    def _cz_candidates(self, source_id, label, data):
        """Extract raw stream candidates from one source's JSON answer.
        Returns a list of {'label', 'url', 'height'} dicts (unclassified)."""
        out = []
        if not isinstance(data, dict):
            return out
        if source_id == 'jennifer':
            stream = data.get('stream') or {}
            height = None
            res = (data.get('quality') or {}).get('resolution') or ''
            m = re.match(r'(\d+)x(\d+)', res)
            if m:
                height = int(m.group(2))
            for key in ('hls', 'remux', 'original'):
                u = stream.get(key)
                if u and _classify_stream(u) in ('hls', 'file'):
                    out.append({'label': label, 'url': u, 'height': height})
                    break
            if not out and data.get('url'):
                out.append({'label': label, 'url': data['url'], 'height': height})
            return out
        src = data.get('source') or {}
        if source_id == 'scarlet':
            qualities = src.get('qualities') or {}
            seen = set()
            for key in ('4k', '1080', '720', '480', '360'):
                entry = qualities.get(key) or {}
                u = entry.get('url') if isinstance(entry, dict) else None
                if u and u not in seen:
                    seen.add(u)
                    out.append({'label': label, 'url': u,
                                'height': 2160 if key == '4k' else int(key)})
            u = src.get('url')
            if u and u not in seen:
                out.append({'label': label, 'url': u, 'height': None})
            return out
        u = src.get('url')
        if u:
            out.append({'label': label, 'url': u, 'height': None})
        return out

    def _cz_expand_hls(self, cand):
        """Turn one HLS candidate into playback options: expand a master
        playlist into one option per variant; a media playlist (or an
        unfetchable master) stays a single option."""
        single = [{'label': cand['label'], 'url': cand['url'],
                   'height': cand.get('height')}]
        try:
            text = self._cz_fetch(cand['url'], timeout=5)
        except Exception:
            return single
        if '#EXTM3U' not in text[:64]:
            return single
        variants, pending = [], None
        for raw in text.splitlines():
            line = raw.strip()
            if line.startswith('#EXT-X-STREAM-INF'):
                attrs = dict(re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line))
                height = None
                res = (attrs.get('RESOLUTION') or '').strip('"')
                m = re.match(r'(\d+)x(\d+)', res)
                if m:
                    height = int(m.group(2))
                bw = attrs.get('BANDWIDTH') or ''
                pending = {'height': height,
                           'bandwidth': int(bw) if bw.isdigit() else 0}
            elif line and not line.startswith('#') and pending is not None:
                variants.append({'label': cand['label'],
                                 'url': urljoin(cand['url'], line),
                                 'height': pending['height'],
                                 'bandwidth': pending['bandwidth']})
                pending = None
        # Audio/video-separated master: the audio track is a separate
        # #EXT-X-MEDIA rendition, so a bare video variant URL would play
        # silently in AVPlayer. Return the master playlist itself as the
        # single option (keeping the best known height for the label) and
        # let the player pair the audio and video groups.
        if re.search(r'#EXT-X-MEDIA:[^\n]*\bTYPE=AUDIO\b', text):
            height = cand.get('height')
            for v in variants:
                if v['height'] and (height is None or v['height'] > height):
                    height = v['height']
            return [{'label': cand['label'], 'url': cand['url'],
                     'height': height}]
        if not variants:
            return single
        # drop likely audio-only renditions when real video variants exist
        video = [v for v in variants if v['height']]
        if video and len(video) < len(variants):
            variants = video
        variants.sort(key=lambda v: (-(v['height'] or 0), -v['bandwidth']))
        return variants

    def _cz_direct(self, embed_url):
        """Resolve a Cinezo embed URL to direct playback options.
        Returns a playerContent dict, or None to fall back to sniffing."""
        m = CINEZO_EMBED_RE.search(embed_url or '')
        if not m:
            return None
        mtype, mid = m.group(1), m.group(2)
        season, episode = m.group(3), m.group(4)
        if mtype == 'tv' and (season is None or episode is None):
            return None
        options, seen = [], set()
        for source_id, label in CINEZO_SOURCES:
            try:
                data = self._cz_fetch_json(
                    _cinezo_api_url(source_id, mtype, mid, season, episode))
            except Exception:
                continue
            for cand in self._cz_candidates(source_id, label, data):
                kind = _classify_stream(cand['url'])
                if kind == 'dash':
                    continue  # AVPlayer cannot play DASH
                if kind == 'hls':
                    expanded = self._cz_expand_hls(cand)
                else:
                    expanded = [cand]
                for opt in expanded:
                    if opt['url'] in seen:
                        continue
                    seen.add(opt['url'])
                    hl = _height_label(opt.get('height'))
                    opt['name'] = ('%s %s' % (opt['label'], hl)).strip()
                    options.append(opt)
        if not options:
            return None
        options.sort(key=lambda o: -(o.get('height') or 0))
        header = {'User-Agent': UA, 'Referer': CINEZO_REFERER}
        if len(options) == 1:
            return {'parse': 0, 'playUrl': '', 'url': options[0]['url'],
                    'header': header}
        flat = []
        for opt in options:
            flat += [opt['name'], opt['url']]
        return {'parse': 0, 'playUrl': '', 'url': flat, 'header': header}

    def playerContent(self, flag, id, vipFlags):
        if flag == 'Cinezo':
            try:
                resolved = self._cz_direct(id)
            except Exception:
                resolved = None
            if resolved is not None:
                return resolved
        return {
            'parse': 1,
            'playUrl': '',
            'url': id,
            'header': {'User-Agent': UA, 'Referer': HOST + '/'},
        }

    def isVideoFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def destroy(self):
        pass
