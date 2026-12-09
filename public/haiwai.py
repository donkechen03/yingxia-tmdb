# -*- coding: utf-8 -*-
# 🌏 海外聚合 (Movy) spider for TVBox / Yingxia
#
# Catalog / search / detail metadata come from our own TMDB CMS service
# (Chinese metadata; the spider runs on the user's phone and holds no TMDB
# key — season/episode structure comes from the server's /api/haiwai slim
# endpoint, with the public TMDB mirror used by Movy itself as fallback).
#
# Playback: a single line, Movy, keyed by TMDB id. (v1 also carried a
# Catflix line; it was removed in v2 — the current catflix.mov gates its
# sources API behind a browser attestation system (Cap: hashwx WASM
# proof-of-work + instrumentation) that a Python spider cannot solve,
# so the line only ever produced failures.)
#   - First choice is our server-side playlist relay (/api/movy-play):
#     Movy's signed playlists are bound to the resolving egress IP, so
#     the server resolves and fetches the playlists in one call and the
#     phone pulls the unsigned segments directly. The relay call is
#     retried once before falling back: its failures are usually
#     transient (seed issuance is rate-limited per egress and recovers
#     in seconds), while the local chain's streams too often sit on
#     CDNs that block the phone's proxy exit.
#   - Fallback is the local chain — seed + mvm1 decryption + the site's
#     own server walk over its main server registry (ported from
#     the reference resolver in phuanh004/direct-streams-providers),
#     sharing one seed across the whole walk (see _movy_ask). v2.1:
#     delhi/cancun joined the main walk (delhi returns language-named
#     track variants on some titles — English presented as the
#     original track, other languages labelled as dubs); munich/paris
#     are dub lanes asked only when the main registry has nothing,
#     their options labelled accordingly.
#   - There is deliberately NO sniffing fallback: when both chains
#     fail, playerContent returns an explicit empty parse=0 result so
#     the app shows its ordinary failure message. Opening the Movy
#     watch page in the app's sniffer only ever produced the site's
#     anti-VPN "Connection blocked" page rendered as if it were a
#     video.
#
# Subtitles: subtitles.vidy.st (the same OpenSubtitles-backed index
# Movy uses), verified track by track, up to one track per language —
# Simplified Chinese, Traditional Chinese, English — attached via the
# playerContent "subs" list (plus "subt" carrying the first track).
#
# HLS rules carried over from the 7movies source: master playlists are
# expanded into per-resolution options; a master with a separate
# #EXT-X-MEDIA audio rendition is returned whole (splitting it would
# play silently); DASH is skipped (AVPlayer cannot play it).
import json
import re
import sys
import time
from urllib.error import HTTPError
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


CMS_BASE = 'https://yingxia-tmdb-donkechen03s-projects.vercel.app/api.php/provide/vod/'
HAIWAI_API = 'https://yingxia-tmdb-donkechen03s-projects.vercel.app/api/haiwai'
# Server-side playlist relay: Movy's signed playlists are bound to the
# resolving egress IP, so URLs resolved on the phone die whenever the
# phone's proxy exit shifts mid-chain. The relay resolves AND fetches
# the playlists server-side in one call and serves their content; the
# phone then pulls the (unsigned) media segments straight from the CDN.
MOVY_PLAY_API = 'https://yingxia-tmdb-donkechen03s-projects.vercel.app/api/movy-play'
TMDB_MIRROR = 'https://db.wecollege.net/3'

BROWSER_UA = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) '
              'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 '
              'Mobile/15E148 Safari/604.1')
DESKTOP_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36')

# ---------------- Movy ----------------
MOVY_SITE = 'https://www.movy.sx'
MOVY_API = 'https://api.wecollege.net'
MOVY_API_HEADERS = {'User-Agent': DESKTOP_UA, 'Origin': MOVY_SITE,
                    'Referer': MOVY_SITE + '/'}
MOVY_STREAM_HEADERS = {'User-Agent': 'okhttp/4.12.0', 'Referer': MOVY_SITE + '/',
                       'Origin': MOVY_SITE}
# The site's main server registry: the 13 original-audio lanes in the
# site's own order, with delhi/cancun inserted after boise (v2.1 —
# same placement and reasoning as the server chain in lib/movy.js:
# popular titles hit miami/boise first and are unaffected; the two
# added lanes have top-tier hit rates and surface better sources for
# titles the original registry only carries late, e.g. delhi's
# tiered 1080p for Ramayana vs seattle's single adaptive list).
MOVY_SERVERS = ['miami', 'boise', 'delhi', 'cancun', 'nashville',
                'chicago', 'vegas', 'reno', 'oakland', 'seattle',
                'phoenix', 'atlanta', 'portland', 'austin', 'dallas']
# Dub lanes, asked only when the main registry has no sources at all:
# (server id, dub language label used in option names). Munich serves
# German dubs, paris French dubs (verified in the warehouse check);
# both lanes' segments sit on workers.dev and rank last anyway.
MOVY_DUB_SERVERS = [('munich', '德语'), ('paris', '法语')]
# Delhi-style track variants: the sources' quality field carries a
# language name instead of a resolution. Lowercase name ->
# (code, Chinese label).
TRACK_LANGS = {
    'english': ('en', '英语'), 'hindi': ('hi', '印地语'),
    'german': ('de', '德语'), 'french': ('fr', '法语'),
    'spanish': ('es', '西班牙语'), 'ukrainian': ('uk', '乌克兰语'),
    'russian': ('ru', '俄语'), 'italian': ('it', '意大利语'),
    'portuguese': ('pt', '葡萄牙语'), 'arabic': ('ar', '阿拉伯语'),
    'turkish': ('tr', '土耳其语'), 'korean': ('ko', '韩语'),
    'japanese': ('ja', '日语'), 'tamil': ('ta', '泰米尔语'),
    'telugu': ('te', '泰卢固语'), 'malayalam': ('ml', '马拉雅拉姆语'),
    'kannada': ('kn', '卡纳达语'), 'bengali': ('bn', '孟加拉语'),
    'punjabi': ('pa', '旁遮普语'), 'marathi': ('mr', '马拉地语'),
}
MOVY_BUDGET_S = 45
MOVY_SEED_WINDOW_S = 7


def _track_lang(quality):
    return TRACK_LANGS.get(str(quality or '').strip().lower())

# ---------------- Subtitles ----------------
SUBS_API = 'https://subtitles.vidy.st/search'
# Language groups for multi-track subtitles: (output code, index codes
# in lookup order, display name). Simplified Chinese accepts both the
# 'zh' and 'zc' codes the index uses.
SUB_TRACK_DEFS = [
    ('zh', ('zh', 'zc'), '简体中文'),
    ('zt', ('zt',), '繁體中文'),
    ('en', ('en',), 'English'),
]


def _sub_track_label(lang):
    for code, _codes, label in SUB_TRACK_DEFS:
        if code == lang:
            return label
    return '字幕'

# Our 4 slim categories -> the CMS service's category ids.
CLASSES = [
    {'type_id': 'movie_hot', 'type_name': '🔥 热门电影', 'cms_t': '1'},
    {'type_id': 'movie_new', 'type_name': '🎬 最新电影', 'cms_t': '2'},
    {'type_id': 'tv_new', 'type_name': '📅 最新剧集', 'cms_t': '6'},
    {'type_id': 'tv_hot', 'type_name': '📺 热门电视剧', 'cms_t': '7'},
]
CLASS_BY_ID = {c['type_id']: c for c in CLASSES}


def _enc(v):
    """encodeURIComponent equivalent."""
    return quote(str(v), safe="-_.!~*'()")


def _build_query(params):
    return '&'.join('%s=%s' % (_enc(k), _enc(v)) for k, v in params.items()
                    if v is not None and v != '')


def _height_label(height):
    if not height:
        return ''
    if height >= 2000:
        return '4K'
    return '%dP' % height


def _classify_stream(url):
    u = (url or '').lower()
    if '.mpd' in u:
        return 'dash'
    if '.m3u8' in u or 'playlist' in u or '/hls' in u:
        return 'hls'
    return 'file'


# ---------------- mvm1 codec (port of the reference JS implementation) ----
_M32 = 0xFFFFFFFF
_MVM1_MAGIC = b'mvm1'
_GOLDEN = 2654435769


def _mix(e):
    e &= _M32
    e ^= e >> 16
    e = (e * 2246822507) & _M32
    e ^= e >> 13
    e = (e * 3266489909) & _M32
    return (e ^ (e >> 16)) & _M32


def _rotl(e, a):
    e &= _M32
    a &= 31
    if a == 0:
        return e
    return ((e << a) | (e >> (32 - a))) & _M32


def _b64decode_lenient(s):
    chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
    lookup = {c: i for i, c in enumerate(chars)}
    lookup['-'] = 62
    lookup['_'] = 63
    out = bytearray()
    buf = 0
    bits = 0
    for ch in str(s or ''):
        v = lookup.get(ch, -1)
        if v < 0:
            continue
        buf = (buf << 6) | v
        bits += 6
        if bits >= 8:
            bits -= 8
            out.append((buf >> bits) & 0xFF)
            buf &= (1 << bits) - 1
    return bytes(out)


def _mvm1_init_state(seed, media_id):
    fnv = 2166136261
    for ch in seed:
        fnv = ((fnv ^ ord(ch)) * 16777619) & _M32
    S = [0] * 61
    used = [0] * 61
    n = _mix((_mix(fnv) ^ _mix(((int(media_id) & _M32) ^ _GOLDEN) & _M32)) & _M32)
    for e in range(8):
        a = n % 61
        n = _rotl((n + _GOLDEN) & _M32, 7 + (7 & e))
        S[a] = (n ^ _mix(n)) & _M32
        used[a] = 1
        n = _mix((n + a) & _M32)
    acc = _mix((2779096485 ^ n) & _M32)
    return S, used, acc


def _mvm1_decrypt(payload_text, seed, media_id):
    data = bytearray(_b64decode_lenient(payload_text))
    if len(data) < len(_MVM1_MAGIC):
        raise ValueError('mvm1 payload too short')
    S, used, acc = _mvm1_init_state(seed, media_id)
    counter = 0
    e = 0
    length = len(data)
    while e < length:
        dd = acc % 61
        r = S[dd]
        cc = (_GOLDEN * (counter + 1)) & _M32
        nn = (r ^ cc) & _M32
        b = (((acc ^ nn) & _M32) | ((acc & nn) if used[dd] else 0)) & _M32
        b = (_rotl((b + acc) & _M32, dd & 31) ^ _rotl(acc, (dd * 7) & 31)) & _M32
        acc = _mix((b + _GOLDEN) & _M32)
        S[dd] = acc
        used[dd] = 1
        word = acc
        counter += 1
        for shift in (0, 8, 16, 24):
            if e < length:
                data[e] ^= (word >> shift) & 0xFF
                e += 1
        if counter == 1 and bytes(data[:4]) != _MVM1_MAGIC:
            raise ValueError('mvm1 magic mismatch')
    return bytes(data[len(_MVM1_MAGIC):]).decode('utf-8', 'replace')


class Spider(BaseSpider):
    def getName(self):
        return '🌏 海外聚合'

    def init(self, extend=''):
        self._seed_cache = {}   # mediaId -> (seed, expires_at)
        self._meta_cache = {}   # (mtype, id) -> movy meta dict

    # ---------- generic http ----------
    def _fetch(self, url, headers=None, timeout=10):
        req = Request(url, headers=headers or {'User-Agent': BROWSER_UA})
        with urlopen(req, timeout=timeout) as resp:
            return resp.read().decode('utf-8', 'replace')

    def _fetch_json(self, url, headers=None, timeout=10):
        return json.loads(self._fetch(url, headers, timeout))

    # ---------- CMS metadata ----------
    def _cms(self, params, timeout=12):
        url = CMS_BASE + '?' + urlencode(params)
        return self._fetch_json(url, {'User-Agent': BROWSER_UA}, timeout)

    def _map_list(self, items):
        out = []
        for it in items or []:
            out.append({
                'vod_id': it.get('vod_id', ''),
                'vod_name': it.get('vod_name', ''),
                'vod_pic': it.get('vod_pic', ''),
                'vod_year': it.get('vod_year', ''),
                'vod_remarks': it.get('vod_remarks', ''),
                'vod_score': it.get('vod_score', ''),
                'vod_content': it.get('vod_content', ''),
            })
        return out

    def _cms_detail(self, vod_id):
        try:
            data = self._cms({'ac': 'detail', 'ids': vod_id})
            lst = data.get('list') or []
            return lst[0] if lst else {}
        except Exception:
            return {}

    # ---------- TVBox API: catalog ----------
    def homeContent(self, filter):
        result = {'class': [{'type_id': c['type_id'], 'type_name': c['type_name']}
                            for c in CLASSES]}
        try:
            data = self._cms({'ac': 'detail', 't': '1', 'pg': '1'})
            result['list'] = self._map_list(data.get('list'))
        except Exception:
            result['list'] = []
        return result

    def homeVideoContent(self):
        try:
            data = self._cms({'ac': 'detail', 't': '1', 'pg': '1'})
            return {'list': self._map_list(data.get('list'))[:20]}
        except Exception:
            return {'list': []}

    def categoryContent(self, tid, pg, filter, extend):
        cls = CLASS_BY_ID.get(str(tid)) or CLASSES[0]
        page = max(1, int(pg or 1))
        try:
            data = self._cms({'ac': 'detail', 't': cls['cms_t'], 'pg': str(page)})
            vods = self._map_list(data.get('list'))
            return {'list': vods, 'page': page,
                    'pagecount': data.get('pagecount', page),
                    'limit': len(vods), 'total': data.get('total', len(vods))}
        except Exception:
            return {'list': [], 'page': page, 'pagecount': page, 'limit': 0, 'total': 0}

    def searchContent(self, key, quick, pg='1'):
        page = max(1, int(pg or 1))
        try:
            data = self._cms({'ac': 'detail', 'wd': key, 'pg': str(page)})
            return {'list': self._map_list(data.get('list')),
                    'page': page, 'pagecount': data.get('pagecount', page)}
        except Exception:
            return {'list': []}

    # ---------- TVBox API: detail ----------
    def _tv_episodes(self, mid):
        """[(season, episode, name)] for a show: our /api/haiwai first,
        the public TMDB mirror as fallback."""
        try:
            data = self._fetch_json('%s?id=%s' % (HAIWAI_API, mid),
                                    {'User-Agent': BROWSER_UA}, timeout=20)
            eps = []
            for season in data.get('seasons') or []:
                sn = season.get('season_number')
                for ep in season.get('episodes') or []:
                    en = ep.get('episode_number')
                    if sn and en:
                        eps.append((int(sn), int(en), ep.get('name') or ''))
            if eps:
                return eps
        except Exception:
            pass
        eps = []
        try:
            show = self._fetch_json('%s/tv/%s' % (TMDB_MIRROR, mid),
                                    {'User-Agent': DESKTOP_UA}, timeout=8)
            for season in show.get('seasons') or []:
                sn = season.get('season_number') or 0
                count = season.get('episode_count') or 0
                if sn < 1 or count < 1:
                    continue
                names = {}
                try:
                    sd = self._fetch_json('%s/tv/%s/season/%s' % (TMDB_MIRROR, mid, sn),
                                          {'User-Agent': DESKTOP_UA}, timeout=8)
                    for ep in sd.get('episodes') or []:
                        names[ep.get('episode_number')] = ep.get('name') or ''
                except Exception:
                    pass
                for en in range(1, count + 1):
                    eps.append((sn, en, names.get(en, '')))
        except Exception:
            pass
        return eps

    def detailContent(self, ids):
        if not ids:
            return {'list': []}
        vod_id = str(ids[0])
        m = re.match(r'^([mt])(\d+)$', vod_id)
        if not m:
            return {'list': []}
        mtype = 'movie' if m.group(1) == 'm' else 'tv'
        mid = m.group(2)
        base = self._cms_detail(vod_id)
        vod = {
            'vod_id': vod_id,
            'vod_name': base.get('vod_name', ''),
            'vod_pic': base.get('vod_pic', ''),
            'vod_year': base.get('vod_year', ''),
            'vod_remarks': base.get('vod_remarks', ''),
            'vod_score': base.get('vod_score', ''),
            'vod_content': base.get('vod_content', ''),
            'vod_actor': base.get('vod_actor', ''),
            'vod_director': base.get('vod_director', ''),
            'vod_class': base.get('vod_class', ''),
            'vod_area': base.get('vod_area', ''),
            'type_name': '电影' if mtype == 'movie' else '剧集',
        }
        mv_eps = []
        if mtype == 'movie':
            mv_eps.append('正片$mv:movie:%s' % mid)
        else:
            for (sn, en, name) in self._tv_episodes(mid):
                label = 'S%s 第%s集' % (sn, en)
                if name:
                    label += ' ' + name
                mv_eps.append('%s$mv:tv:%s:%s:%s' % (label, mid, sn, en))
        vod['vod_play_from'] = 'Movy'
        vod['vod_play_url'] = '#'.join(mv_eps)
        return {'list': [vod]}

    # ---------- subtitles ----------
    def _subtitle_downloadable(self, url):
        """Some vidy.st entries are broken server-side (HTTP 500); verify
        a candidate actually serves subtitle text before attaching it."""
        try:
            body = self._fetch(url, {'User-Agent': DESKTOP_UA}, timeout=4)
        except Exception:
            return False
        return '-->' in body[:200000]

    def _find_subtitles(self, mtype, mid, season=None, episode=None, extra_lists=None):
        """Verified subtitle tracks from subtitles.vidy.st (plus any
        subtitle lists embedded in a resolver payload): up to one
        track per language group — Simplified Chinese, Traditional
        Chinese, English — Simplified first, each as
        {'name', 'url', 'lang'}. Per group: trusted entries first
        (API order otherwise), candidates verified by actually
        downloading them; unverified tracks are never attached just
        to fill the list. Only when NO group yields a verified track
        does the best unverified candidate come back as a single
        fallback track (the subtitle host being unreachable should
        not mean no subtitles at all)."""
        candidates = []
        try:
            url = '%s?id=%s' % (SUBS_API, mid)
            if mtype == 'tv':
                url += '&season=%s&episode=%s' % (season or 1, episode or 1)
            data = self._fetch_json(url, {'User-Agent': DESKTOP_UA}, timeout=4)
            if isinstance(data, list):
                candidates.extend(data)
        except Exception:
            pass
        for lst in extra_lists or []:
            if isinstance(lst, list):
                candidates.extend(lst)
        by_lang = {}
        for item in candidates:
            if not isinstance(item, dict):
                continue
            u = item.get('url') or item.get('file')
            lang = item.get('language') or item.get('lang') or ''
            if not u or not lang:
                continue
            by_lang.setdefault(lang, []).append(item)
        tracks = []
        fallback = None
        attempts = 0
        for code, codes, label in SUB_TRACK_DEFS:
            picked = None
            for lang_code in codes:
                items = by_lang.get(lang_code)
                if not items:
                    continue
                items = sorted(items,
                               key=lambda it: 0 if it.get('isTrusted') else 1)
                for item in items[:3]:
                    u = item.get('url') or item.get('file')
                    if fallback is None:
                        fallback = {'name': label, 'url': u, 'lang': code}
                    if picked:
                        break
                    if attempts:
                        time.sleep(0.8)  # the download host dislikes bursts
                    attempts += 1
                    if self._subtitle_downloadable(u):
                        picked = {'name': label, 'url': u, 'lang': code}
                if picked:
                    break
            if picked:
                tracks.append(picked)
        if not tracks and fallback is not None:
            tracks.append(fallback)
        return tracks

    # ---------- shared HLS handling ----------
    def _expand_hls(self, label, url, headers, height_hint=None, timeout=4,
                    keep_master=False, probe_hls=False):
        """One stream URL -> playback options. A master playlist is split
        into per-resolution options; a master with a separate audio
        rendition is returned whole; anything else stays a single option.
        keep_master=True (the sites' "Auto" entries) always returns the
        master itself as one adaptive option, per the design.
        probe_hls=True (delhi-style short links with no .m3u8 suffix):
        fetch the URL anyway and let the #EXTM3U check decide whether
        it is a playlist."""
        single = [{'name': label, 'url': url, 'height': height_hint}]
        if _classify_stream(url) != 'hls' and not probe_hls:
            return single
        try:
            text = self._fetch(url, headers, timeout=timeout)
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
                mm = re.match(r'(\d+)x(\d+)', res)
                if mm:
                    height = int(mm.group(2))
                bw = attrs.get('BANDWIDTH') or ''
                pending = {'height': height,
                           'bandwidth': int(bw) if bw.isdigit() else 0}
            elif line and not line.startswith('#') and pending is not None:
                variants.append({'url': urljoin(url, line),
                                 'height': pending['height'],
                                 'bandwidth': pending['bandwidth']})
                pending = None
        if keep_master:
            height = height_hint
            for v in variants:
                if v['height'] and (height is None or v['height'] > height):
                    height = v['height']
            name = label
            if height:
                name = '%s 自适应·最高%s' % (label, _height_label(height))
            return [{'name': name, 'url': url, 'height': height}]
        base = re.sub(r'\s*\d{3,4}P$|\s*4K$', '', label).strip()
        if re.search(r'#EXT-X-MEDIA:[^\n]*\bTYPE=AUDIO\b', text):
            height = height_hint
            for v in variants:
                if v['height'] and (height is None or v['height'] > height):
                    height = v['height']
            name = ('%s %s' % (base, _height_label(height))).strip()
            return [{'name': name or label, 'url': url, 'height': height}]
        if len(variants) <= 1:
            return single
        video = [v for v in variants if v['height']]
        if video and len(video) < len(variants):
            variants = video
        variants.sort(key=lambda v: (-(v['height'] or 0), -v['bandwidth']))
        out = []
        for v in variants:
            name = ('%s %s' % (base, _height_label(v['height']))).strip()
            out.append({'name': name or label, 'url': v['url'],
                        'height': v['height']})
        return out or single

    def _options_result(self, options, headers, subts=None):
        seen, uniq = set(), []
        for opt in options:
            if opt['url'] in seen:
                continue
            seen.add(opt['url'])
            uniq.append(opt)
        if not uniq:
            return None
        # Original-audio options before dubs, height descending within
        # each group (mirrors the server chain's ranking).
        uniq.sort(key=lambda o: (1 if o.get('dub') else 0,
                                 -(o.get('height') or 0)))
        result = {'parse': 0, 'playUrl': '', 'header': headers}
        if len(uniq) == 1:
            result['url'] = uniq[0]['url']
        else:
            flat = []
            for opt in uniq:
                flat += [opt['name'], opt['url']]
            result['url'] = flat
        if subts:
            # Yingxia reads the track list from "subs"
            # ([{name, url, lang, format}]); "subt" keeps the first
            # track for players that only know the single-track field.
            result['subs'] = subts
            result['subt'] = subts[0]['url']
        return result

    # ---------- Movy line ----------
    def _movy_seed(self, mid, force=False):
        now = time.time()
        if not force:
            hit = self._seed_cache.get(mid)
            if hit and hit[1] > now:
                return hit[0]
        data = self._fetch_json('%s/seed?mediaId=%s' % (MOVY_API, mid),
                                MOVY_API_HEADERS, timeout=5)
        seed = data.get('seed')
        if not seed:
            raise ValueError('movy seed missing')
        ttl_ms = data.get('ttlMs') or 30000
        self._seed_cache[mid] = (seed, now + max(5.0, ttl_ms / 1000.0 - 5.0))
        return seed

    def _movy_meta(self, mtype, mid):
        key = (mtype, mid)
        if key in self._meta_cache:
            return self._meta_cache[key]
        meta = {}
        try:
            d = self._fetch_json('%s/%s/%s?append_to_response=external_ids'
                                 % (TMDB_MIRROR, mtype, mid),
                                 {'User-Agent': DESKTOP_UA, 'Accept': 'application/json'},
                                 timeout=4)
            if isinstance(d, dict):
                raw_title = (d.get('name') or d.get('original_name')) if mtype == 'tv' \
                    else (d.get('title') or d.get('original_title'))
                date_str = str((d.get('first_air_date') if mtype == 'tv'
                                else d.get('release_date')) or '')
                ym = re.match(r'(\d{4})', date_str)
                imdb = ((d.get('external_ids') or {}).get('imdb_id')
                        or d.get('imdb_id') or '')
                meta = {
                    'title': raw_title or '',
                    'year': int(ym.group(1)) if ym else None,
                    'imdbId': imdb if re.match(r'^tt\d+$', str(imdb)) else '',
                    'totalSeasons': d.get('number_of_seasons') if mtype == 'tv' else 0,
                }
        except Exception:
            meta = {}
        if not meta.get('title'):
            base = self._cms_detail(('m' if mtype == 'movie' else 't') + mid)
            meta = {
                'title': base.get('vod_en') or base.get('vod_name') or '',
                'year': int(base['vod_year']) if str(base.get('vod_year') or '').isdigit() else None,
                'imdbId': '',
                'totalSeasons': 0,
            }
        self._meta_cache[key] = meta
        return meta

    def _movy_server_sources(self, server, params, mid, seed):
        """-> ('ok', data) | ('empty', None) | ('stale', None) |
        ('ratelimit', None) | ('fail', None)"""
        url = '%s/%s/sources?%s' % (MOVY_API, server, _build_query(params))
        try:
            text = self._fetch(url, MOVY_API_HEADERS, timeout=5)
        except HTTPError as e:
            if e.code == 401:
                return 'stale', None
            if e.code == 429:
                return 'ratelimit', None
            return 'fail', None
        except Exception:
            return 'fail', None
        try:
            data = json.loads(_mvm1_decrypt(text, seed, int(mid)))
        except Exception:
            return 'fail', None
        sources = data.get('sources') if isinstance(data, dict) else None
        if (isinstance(sources, list) and sources) or (isinstance(data, dict) and data.get('playlist')):
            return 'ok', data
        return 'empty', data

    def _movy_ask(self, server, params, mid):
        """Ask one server with the walk's shared seed (see _movy_resolve).
        Seed facts observed live: switching a seed to a new server
        usually 401s (STREAMCRYPTO_SEED_INVALID) on the first poll and
        answers a couple of seconds later, so each server needs a real
        polling window; a minority of seeds are dead (401 on every
        server for minutes); a verified seed (one that has answered
        any server) must not be discarded over one server's silence;
        failed (500) calls do not spend a seed, only a successful one
        does; and the seed issuer rate-limits per egress, so issuing a
        fresh seed per server (the old behaviour) starves the walk —
        after ~7 rapid issuances no more seeds are issued and the late
        servers, often the only carriers of a niche title, are never
        honestly asked. Strategy: share one seed across the walk; an
        unverified seed that stays silent for a full window on two
        consecutive servers is declared dead, replaced, and the
        current server re-asked (at most 2 replacements)."""
        st = getattr(self, '_walk_seed', None)
        if not st or st.get('mid') != mid:
            st = {'mid': mid, 'seed': None, 'answered': False, 'streak': 0}
            self._walk_seed = st
        for _attempt in range(3):
            if not st.get('seed'):
                try:
                    st['seed'] = self._movy_seed(mid, force=True)
                except Exception:
                    return 'fail', None
                st['answered'] = False
                st['streak'] = 0
            p = dict(params)
            p['seed'] = st['seed']
            deadline = time.time() + MOVY_SEED_WINDOW_S
            while True:
                outcome, data = self._movy_server_sources(server, p, mid,
                                                          st['seed'])
                if outcome != 'stale':
                    st['answered'] = True
                    st['streak'] = 0
                    return outcome, data
                if time.time() >= deadline:
                    break
                time.sleep(1.2)
            if st.get('answered'):
                return 'stale', None
            st['streak'] = st.get('streak', 0) + 1
            if st['streak'] < 2:
                return 'stale', None
            self._seed_cache.pop(mid, None)
            st['seed'] = None
            st['streak'] = 0
        return 'stale', None

    def _movy_build_options(self, server, data, lane_dub=None):
        """One server's decrypted payload -> playback options
        [{'name', 'url', 'height', 'dub'}]. Mirrors buildOptions in
        lib/movy.js: delhi-style language variants (quality field is
        a language name) get a primary-track rule — English is the
        primary track when present; a single language is the primary
        (usually the original, e.g. Hindi for a Hindi film); several
        non-English languages with no English means no primary and
        all are labelled dubs. Non-primary variants are named with a
        「（<语言>配音）」 suffix and flagged dub. lane_dub (the
        munich/paris fallback lanes) marks every option of the lane
        as a dub of that language. Language-variant URLs are usually
        extensionless short links, so they are expanded with
        probe_hls=True."""
        server_label = server.capitalize()
        jobs = []  # (label, url, kwargs, suffix, dub)
        playlist = data.get('playlist')
        if playlist and _classify_stream(playlist) != 'dash':
            jobs.append(('%s Auto' % server_label, playlist,
                         {'keep_master': True}, '', False))
        srcs = [s for s in (data.get('sources') or [])
                if isinstance(s, dict) and s.get('url')
                and _classify_stream(s.get('url')) != 'dash']
        langs = [_track_lang(s.get('quality')) for s in srcs]
        codes = set(tl[0] for tl in langs if tl)
        if 'en' in codes:
            primary = {'en'}
        elif len(codes) == 1:
            primary = set(codes)
        else:
            primary = set()
        for src, tl in zip(srcs, langs):
            u = src.get('url')
            suffix, dub = '', False
            if tl and tl[0] not in primary:
                suffix, dub = '（%s配音）' % tl[1], True
            q_raw = str(src.get('quality') or '')
            kwargs = {'probe_hls': bool(tl)}
            if re.match(r'^\s*auto\s*$', q_raw, re.I):
                jobs.append(('%s Auto' % server_label, u,
                             dict(kwargs, keep_master=True), suffix, dub))
                continue
            qm = re.search(r'(\d{3,4})', q_raw)
            if qm and not tl:
                height = int(qm.group(1))
                label = '%s %s' % (server_label, _height_label(height))
                jobs.append((label, u, dict(kwargs, height_hint=height),
                             suffix, dub))
            elif re.search(r'4k|uhd', q_raw, re.I) and not tl:
                jobs.append(('%s 4K' % server_label, u,
                             dict(kwargs, height_hint=2160), suffix, dub))
            else:
                jobs.append((server_label, u, kwargs, suffix, dub))
        options = []
        for label, u, kwargs, suffix, dub in jobs:
            for o in self._expand_hls(label, u, MOVY_STREAM_HEADERS,
                                      **kwargs):
                name = o['name']
                if suffix and not name.endswith(suffix):
                    name += suffix
                options.append({'name': name, 'url': o['url'],
                                'height': o.get('height'), 'dub': dub})
        if lane_dub:
            suffix = '（%s配音）' % lane_dub
            for o in options:
                if not o['name'].endswith(suffix):
                    o['name'] += suffix
                o['dub'] = True
        return options

    def _movy_resolve(self, mtype, mid, season, episode):
        """-> (options, payload_subtitles) ; options empty on total failure."""
        started = time.time()
        meta = self._movy_meta(mtype, mid)
        is_tv = mtype == 'tv'
        params = {
            # the site sends the title already percent-encoded and its
            # query builder encodes it again; mirror that exactly.
            'title': _enc(meta.get('title') or ''),
            'mediaType': mtype,
            'year': meta.get('year'),
            'totalSeasons': meta.get('totalSeasons') if is_tv else 0,
            'episodeId': episode if is_tv else 1,
            'seasonId': season if is_tv else 1,
            'tmdbId': int(mid),
            'imdbId': meta.get('imdbId') or '',
            'enc': '2',
        }
        # Fresh shared-seed state for this walk (see _movy_ask).
        self._walk_seed = {'mid': mid, 'seed': None, 'answered': False,
                           'streak': 0}
        chosen = None       # (options, data) with a non-dub option
        dub_entry = None    # first all-dub (options, data), fallback
        subs_data = None    # first payload carrying subtitles
        rate_limited = False

        def note_subs(data):
            nonlocal subs_data
            if (subs_data is None and isinstance(data, dict)
                    and data.get('subtitles')):
                subs_data = data

        for server in MOVY_SERVERS:
            if time.time() - started > MOVY_BUDGET_S:
                break
            outcome, data = self._movy_ask(server, params, mid)
            if outcome == 'ratelimit':
                rate_limited = True
                break
            note_subs(data)
            if outcome != 'ok':
                continue
            options = self._movy_build_options(server, data)
            if not options:
                continue
            if any(not o.get('dub') for o in options):
                chosen = (options, data)
                break
            if dub_entry is None:
                dub_entry = (options, data)
        if chosen is None and dub_entry is None and not rate_limited:
            # Dub lanes last: only when the main registry has nothing.
            for server, lang in MOVY_DUB_SERVERS:
                if time.time() - started > MOVY_BUDGET_S:
                    break
                outcome, data = self._movy_ask(server, params, mid)
                if outcome == 'ratelimit':
                    break
                note_subs(data)
                if outcome != 'ok':
                    continue
                options = self._movy_build_options(server, data,
                                                   lane_dub=lang)
                if options:
                    dub_entry = (options, data)
                    break
        entry = chosen or dub_entry
        if entry is not None:
            win_data = entry[1]
            payload_subs = (win_data.get('subtitles')
                            if isinstance(win_data, dict) else None)
            if payload_subs is None:
                payload_subs = (subs_data or {}).get('subtitles') or []
            return entry[0], payload_subs
        return [], (subs_data or {}).get('subtitles') or []

    def _movy_relay(self, mtype, mid, season, episode):
        """Preferred Movy path: ask our server to resolve and relay the
        playlists (see MOVY_PLAY_API). -> (options, subts) on success,
        (None, None) when both attempts fail so the caller falls back
        to the local resolution below. Two attempts with a short
        backoff: relay failures are usually transient (the server's
        seed issuance is rate-limited per egress and recovers within
        seconds, and a cold function instance warms up), and dropping
        to the local chain too eagerly lands on streams whose CDNs
        block the phone's proxy exit. The returned subtitle tracks
        were already verified server-side, so no local subtitle
        search is needed on this path."""
        for attempt in range(2):
            if attempt:
                time.sleep(2)
            try:
                url = '%s?type=%s&id=%s&s=%s&e=%s' % (MOVY_PLAY_API, mtype, mid,
                                                      season, episode)
                data = self._fetch_json(url, {'User-Agent': BROWSER_UA},
                                        timeout=40)
            except Exception:
                continue
            if not isinstance(data, dict) or not data.get('ok'):
                continue
            options = []
            for opt in data.get('options') or []:
                if isinstance(opt, dict) and opt.get('url'):
                    options.append({'name': opt.get('name') or 'Movy',
                                    'url': opt['url'],
                                    'height': opt.get('height'),
                                    'dub': bool(opt.get('dub'))})
            if not options:
                continue
            subts = []
            for t in data.get('subts') or []:
                if isinstance(t, dict) and t.get('url'):
                    lang = t.get('lang') or ''
                    subts.append({'name': t.get('name') or _sub_track_label(lang),
                                  'url': t['url'], 'lang': lang})
            if not subts and data.get('subt'):
                lang = data.get('subtLang') or ''
                subts = [{'name': _sub_track_label(lang), 'url': data['subt'],
                          'lang': lang}]
            return options, subts
        return None, None

    # ---------- TVBox API: playback ----------
    def playerContent(self, flag, id, vipFlags):
        parts = str(id).split(':')
        kind = parts[0] if parts else ''
        mtype = parts[1] if len(parts) > 1 else 'movie'
        mid = parts[2] if len(parts) > 2 else ''
        season = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
        episode = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 1
        # Explicit failure: an empty parse=0 result makes the app show
        # its ordinary "no playable address" message. Nothing here ever
        # returns a web page for sniffing (see the header comment).
        fail = {'parse': 0, 'playUrl': '', 'url': ''}
        if kind != 'mv' or not mid.isdigit():
            return fail
        # Relay first (with its own retry), local resolution last.
        options, subts = self._movy_relay(mtype, mid, season, episode)
        if options:
            result = self._options_result(options, MOVY_STREAM_HEADERS, subts)
            if result:
                return result
        try:
            options, payload_subs = self._movy_resolve(mtype, mid, season, episode)
        except Exception:
            options, payload_subs = [], []
        if options:
            subts = self._find_subtitles(
                mtype, mid, season, episode,
                extra_lists=[payload_subs] if payload_subs else None)
            result = self._options_result(options, MOVY_STREAM_HEADERS, subts)
            if result:
                return result
        return fail

    def isVideoFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def destroy(self):
        pass
