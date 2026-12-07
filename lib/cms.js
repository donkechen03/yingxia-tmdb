'use strict';
// TMDB -> 苹果 CMS V10 (MacCMS) provide/vod 适配层。
// 仅提供影视元数据（发现/推荐），不返回任何播放地址。
const { tmdb } = require('./tmdb');

const IMG = 'https://image.tmdb.org/t/p/w500';
const BACKDROP = 'https://image.tmdb.org/t/p/w1280';
const VERSION = '1.1.0';

// 分类定义。日期窗口与排序严格按需求表实现；数字发行使用 TMDB 发行类型 4（Digital），
// 通过 release_date 字段过滤，绝不拿普通上映日期冒充数字发行日期。
const CATEGORIES = [
  { type_id: 1, type_name: '🔥 近期热门电影', kind: 'movie', mode: 'popularRecent', ttl: 3600 },
  { type_id: 2, type_name: '🆕 最新上映电影', kind: 'movie', mode: 'new', ttl: 3600 },
  { type_id: 3, type_name: '💻 近期数字发行', kind: 'movie', mode: 'digital', ttl: 3600 },
  { type_id: 4, type_name: '🎬 即将上映电影', kind: 'movie', mode: 'upcoming', ttl: 10800 },
  { type_id: 5, type_name: '⭐ 年度高分电影', kind: 'movie', mode: 'topYear', ttl: 10800 },
  { type_id: 6, type_name: '📺 最近开播新剧', kind: 'tv', mode: 'recentTv', ttl: 3600 },
  { type_id: 7, type_name: '🔥 热门电视剧', kind: 'tv', mode: 'popularTv', ttl: 3600 },
  { type_id: 8, type_name: '📅 年度电影', kind: 'movie', mode: 'byYear', ttl: 10800 }
];

// 类型筛选（与用户 XPTV 项目 tmdb-v2.1.js 中已验证的 TMDB 类型 ID 保持一致）
const MOVIE_GENRES = [
  ['动作', '28'], ['冒险', '12'], ['动画', '16'], ['喜剧', '35'], ['犯罪', '80'],
  ['纪录', '99'], ['剧情', '18'], ['家庭', '10751'], ['奇幻', '14'], ['历史', '36'],
  ['恐怖', '27'], ['音乐', '10402'], ['悬疑', '9648'], ['爱情', '10749'], ['科幻', '878'],
  ['惊悚', '53'], ['战争', '10752'], ['西部', '37']
];
const TV_GENRES = [
  ['动作冒险', '10759'], ['动画', '16'], ['喜剧', '35'], ['犯罪', '80'], ['纪录', '99'],
  ['剧情', '18'], ['家庭', '10751'], ['儿童', '10762'], ['悬疑', '9648'], ['新闻', '10763'],
  ['真人秀', '10764'], ['科幻奇幻', '10765'], ['肥皂剧', '10766'], ['脱口秀', '10767'],
  ['战争政治', '10768'], ['西部', '37']
];

// 地区/语言筛选：电视剧按出品国家（with_origin_country），电影按原始语言（with_original_language）。
const TV_AREAS = [
  ['美国', 'US'], ['日本', 'JP'], ['韩国', 'KR'], ['中国大陆', 'CN'], ['中国台湾', 'TW'],
  ['中国香港', 'HK'], ['英国', 'GB'], ['泰国', 'TH']
];
const MOVIE_LANGS = [
  ['英语', 'en'], ['中文', 'zh'], ['日语', 'ja'], ['韩语', 'ko'], ['法语', 'fr'],
  ['德语', 'de'], ['西班牙语', 'es'], ['意大利语', 'it']
];
const RATING_OPTIONS = [
  { n: '不限', v: '' }, { n: '6 分以上', v: '6' }, { n: '7 分以上', v: '7' }, { n: '8 分以上', v: '8' }
];
const SORT_OPTIONS = [
  { n: '默认', v: '' }, { n: '热度', v: 'pop' }, { n: '评分', v: 'rating' }, { n: '最新', v: 'date' }
];

function isoOffset(days, now = new Date()) {
  const d = new Date(now);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}
function currentYear(now = new Date()) { return now.getUTCFullYear(); }

function yearOptions() {
  const y = currentYear();
  const out = [];
  for (let i = 0; i <= 12; i++) out.push({ n: String(y - i), v: String(y - i) });
  return out;
}
function genreOptions(kind) {
  const list = kind === 'tv' ? TV_GENRES : MOVIE_GENRES;
  return [{ n: '全部', v: '' }, ...list.map(([n, v]) => ({ n, v }))];
}
// filters 定义（订阅配置与列表响应顶层共用）：映匣把用户选择以 f 参数（JSON）回传，
// 其他 TVBox 客户端常用 ext。筛选维度：类型、地区/语言、年份、评分、排序。
function buildFilters() {
  const filters = {};
  const y = currentYear();
  for (const c of CATEGORIES) {
    const defs = [];
    if (c.mode === 'byYear') {
      // 年度电影：年份是本栏目的核心维度，必选、无「全部」，默认今年。
      defs.push({ key: 'year', name: '年份', init: String(y), value: yearOptions() });
    }
    defs.push({ key: 'genre', name: '类型', init: '', value: genreOptions(c.kind) });
    if (c.kind === 'tv') {
      defs.push({ key: 'origin', name: '地区', init: '', value: [{ n: '全部', v: '' }, ...TV_AREAS.map(([n, v]) => ({ n, v }))] });
    } else {
      defs.push({ key: 'origin', name: '语言', init: '', value: [{ n: '全部', v: '' }, ...MOVIE_LANGS.map(([n, v]) => ({ n, v }))] });
    }
    if (c.mode === 'upcoming') {
      defs.push({ key: 'year', name: '年份', init: '', value: [{ n: '全部', v: '' }, { n: String(y), v: String(y) }, { n: String(y + 1), v: String(y + 1) }] });
    } else if (c.mode !== 'byYear') {
      defs.push({ key: 'year', name: '年份', init: '', value: [{ n: '全部', v: '' }, ...yearOptions()] });
    }
    // 即将上映的片子还没有评分，不给评分筛选。
    if (c.mode !== 'upcoming') {
      defs.push({ key: 'rating', name: '评分', init: '', value: RATING_OPTIONS });
    }
    defs.push({ key: 'sort', name: '排序', init: '', value: SORT_OPTIONS });
    filters[String(c.type_id)] = defs;
  }
  return filters;
}

// 解析 TVBox/CMS 的筛选参数：
// - 映匣（tvbox-silicon）对 type=1 的 CMS 源把所选筛选项以 f 参数回传，值是 JSON 文本（如 {"genre":"28"}）；
// - 其他 TVBox 客户端常用 ext 参数（可能是 base64 编码的 JSON，也可能直接是 JSON）；
// - 同时兼容直接以 genre / year 查询参数传入的情况。
function parseFilters(q) {
  let ext = {};
  const rawF = q.get('f');
  if (rawF) {
    try { const o = JSON.parse(rawF); if (o && typeof o === 'object') ext = o; } catch (_) {}
  }
  const raw = q.get('ext');
  if (raw) {
    const candidates = [raw];
    try { candidates.push(Buffer.from(raw, 'base64').toString('utf8')); } catch (_) {}
    for (const c of candidates) {
      try { const o = JSON.parse(c); if (o && typeof o === 'object') { ext = { ...o, ...ext }; break; } } catch (_) {}
    }
  }
  const out = {};
  const genre = ext.genre ?? q.get('genre');
  const year = ext.year ?? q.get('year');
  if (genre && /^\d+$/.test(String(genre))) out.genre = String(genre);
  if (year && /^\d{4}$/.test(String(year))) out.year = String(year);
  const origin = ext.origin ?? q.get('origin');
  if (origin && /^[A-Za-z]{2}$/.test(String(origin))) out.origin = String(origin);
  const rating = ext.rating ?? q.get('rating');
  if (rating && /^[678]$/.test(String(rating))) out.rating = String(rating);
  const sort = ext.sort ?? q.get('sort');
  if (sort && ['pop', 'rating', 'date'].includes(String(sort))) out.sort = String(sort);
  return out;
}

function discoverParams(category, page, filters = {}) {
  const p = { include_adult: 'false', page: String(page) };
  const today = isoOffset(0);
  const year = currentYear();
  switch (category.mode) {
    case 'popularRecent':
      p['primary_release_date.gte'] = isoOffset(-90);
      p['primary_release_date.lte'] = today;
      p.sort_by = 'popularity.desc';
      break;
    case 'new':
      p['primary_release_date.gte'] = isoOffset(-30);
      p['primary_release_date.lte'] = today;
      p.sort_by = 'primary_release_date.desc';
      break;
    case 'digital':
      // 发行类型 4 = Digital；日期用 release_date（与发行类型绑定），不用 primary_release_date。
      p.with_release_type = '4';
      p['release_date.gte'] = isoOffset(-90);
      p['release_date.lte'] = today;
      p.sort_by = 'release_date.desc';
      break;
    case 'upcoming':
      p['primary_release_date.gte'] = isoOffset(1);
      p['primary_release_date.lte'] = isoOffset(90);
      p.sort_by = 'popularity.desc';
      break;
    case 'topYear':
      p['primary_release_date.gte'] = `${year}-01-01`;
      p['primary_release_date.lte'] = today;
      // 最低 200 票，避免少量评分把榜单顶歪（与 XPTV 已验证口径一致）。
      p['vote_count.gte'] = '200';
      p.sort_by = 'vote_average.desc';
      break;
    case 'recentTv':
      p['first_air_date.gte'] = isoOffset(-90);
      p['first_air_date.lte'] = today;
      p.sort_by = 'first_air_date.desc';
      break;
    case 'popularTv':
      p.sort_by = 'popularity.desc';
      break;
    case 'byYear':
      p.primary_release_year = filters.year || String(year);
      p.sort_by = 'popularity.desc';
      break;
  }
  if (filters.genre) p.with_genres = filters.genre;
  // 年份：用户明确选了年份时以年份为准，取代栏目自带的日期窗口（即将上映看的是未来窗口，保留窗口叠加年份）。
  if (filters.year) {
    if (category.kind === 'tv') {
      delete p['first_air_date.gte'];
      delete p['first_air_date.lte'];
      p.first_air_date_year = filters.year;
    } else if (category.mode === 'digital') {
      delete p['release_date.gte'];
      delete p['release_date.lte'];
      p.year = filters.year;
    } else {
      if (category.mode !== 'upcoming') {
        delete p['primary_release_date.gte'];
        delete p['primary_release_date.lte'];
      }
      p.primary_release_year = filters.year;
    }
  }
  // 地区/语言：电视剧按出品国家，电影按原始语言。
  if (filters.origin) {
    if (category.kind === 'tv') p.with_origin_country = filters.origin;
    else p.with_original_language = filters.origin;
  }
  // 评分：同时设最低票数门槛，避免一两票的高分把结果顶歪（年度高分栏目自带的 200 票门槛更高，保留）。
  if (filters.rating) {
    p['vote_average.gte'] = filters.rating;
    const floor = Number.parseInt(p['vote_count.gte'] || '0', 10) || 0;
    p['vote_count.gte'] = String(Math.max(floor, 30));
  }
  // 排序：覆盖栏目默认排序。按评分排时同样设 30 票门槛（与评分筛选一致，
  // 2026-12-07 定稿）：100 票实测太狠，近 90 天日语片会只剩 1 部。
  if (filters.sort) {
    if (filters.sort === 'pop') p.sort_by = 'popularity.desc';
    else if (filters.sort === 'rating') {
      p.sort_by = 'vote_average.desc';
      const floor = Number.parseInt(p['vote_count.gte'] || '0', 10) || 0;
      p['vote_count.gte'] = String(Math.max(floor, 30));
    }
    else if (filters.sort === 'date') {
      p.sort_by = category.mode === 'digital' ? 'release_date.desc'
        : category.kind === 'tv' ? 'first_air_date.desc' : 'primary_release_date.desc';
    }
  }
  return p;
}

function titleOf(item, kind) {
  const name = kind === 'movie' ? item.title : item.name;
  const original = kind === 'movie' ? item.original_title : item.original_name;
  // TMDB 在 zh-CN 下无中文名时本身会回退到原始语言标题；再兜底原名，保证不编造。
  return name || original || '';
}
function dateOf(item, kind) {
  return (kind === 'movie' ? item.release_date : item.first_air_date) || '';
}

function toVod(item, kind, ctx = {}) {
  const date = dateOf(item, kind);
  const hasVotes = typeof item.vote_count === 'number' && item.vote_count > 0;
  return {
    vod_id: `${kind === 'movie' ? 'm' : 't'}${item.id}`,
    vod_name: titleOf(item, kind) || '未命名作品',
    vod_en: (kind === 'movie' ? item.original_title : item.original_name) || '',
    vod_pic: item.poster_path ? IMG + item.poster_path : '',
    vod_year: date ? date.slice(0, 4) : '',
    vod_remarks: date || '待定',
    vod_time: date,
    vod_score: hasVotes && typeof item.vote_average === 'number' ? item.vote_average.toFixed(1) : '',
    vod_content: item.overview || '',
    type_id: ctx.type_id ?? (kind === 'movie' ? 1 : 7),
    type_name: ctx.type_name ?? (kind === 'movie' ? '电影' : '电视剧')
  };
}

// 详情页简介多语言回退：简体中文 -> 繁体中文 -> 英文，全部取自 TMDB translations，不编造。
function pickOverview(data) {
  if (data.overview) return data.overview;
  const list = (data.translations && data.translations.translations) || [];
  const find = (lang, country) => {
    const t = list.find(x => x.iso_639_1 === lang && (!country || x.iso_3166_1 === country));
    return t && t.data && t.data.overview ? t.data.overview : '';
  };
  return find('zh', 'TW') || find('zh', 'HK') || find('zh') || find('en', 'US') || find('en') || '';
}

function toVodDetail(data, kind) {
  const v = toVod(data, kind);
  const credits = data.credits || {};
  const cast = (credits.cast || []).slice(0, 12).map(x => x.name).filter(Boolean);
  let directors = [];
  if (kind === 'movie') {
    directors = (credits.crew || []).filter(x => x.job === 'Director').map(x => x.name);
  } else {
    directors = (data.created_by || []).map(x => x.name);
  }
  v.vod_actor = cast.join(',');
  v.vod_director = directors.filter(Boolean).join(',');
  v.vod_class = (data.genres || []).map(g => g.name).join(',');
  v.vod_area = (data.production_countries || []).map(c => c.name).join(',')
    || (data.origin_country || []).join(',');
  v.vod_lang = data.original_language || '';
  const runtime = kind === 'movie' ? data.runtime : (data.episode_run_time || [])[0];
  v.vod_duration = runtime ? String(runtime) : '';
  v.vod_pic_slide = data.backdrop_path ? BACKDROP + data.backdrop_path : '';
  v.vod_content = pickOverview(data);
  // 本项目只做影视发现：明确不提供播放线路/地址，不伪造。
  v.vod_play_from = '';
  v.vod_play_url = '';
  return v;
}

function envelope(extra = {}) {
  return {
    code: 1,
    msg: 'success',
    page: 1,
    pagecount: 1,
    limit: 20,
    total: 0,
    list: [],
    class: CATEGORIES.map(({ type_id, type_name }) => ({ type_id, type_name })),
    // 映匣从首页/分类响应（home answer）的顶层 filters 字段读取每个栏目的筛选项
    // （见 tvbox-silicon 的 CategoryFilter 解析），订阅配置里的 filters 它不用于 type=1 源。
    filters: buildFilters(),
    ...extra
  };
}

function parseVodId(s) {
  const m = /^([mt])(\d{1,12})$/.exec(String(s || '').trim());
  return m ? { kind: m[1] === 'm' ? 'movie' : 'tv', id: m[2] } : null;
}

async function handleCms(q) {
  const idsRaw = (q.get('ids') || '').trim();
  // 详情：只要带 ids 就按详情处理（TVBox 与 CMS 客户端均以 ids 取详情）。
  if (idsRaw) {
    const ids = idsRaw.split(',').slice(0, 10).map(parseVodId).filter(Boolean);
    if (!ids.length) return { body: envelope(), cacheSeconds: 60 };
    const list = await Promise.all(ids.map(async ({ kind, id }) => {
      const data = await tmdb(`/${kind}/${id}`, { append_to_response: 'credits,translations' }, 43200);
      return toVodDetail(data, kind);
    }));
    return { body: envelope({ list, limit: list.length, total: list.length }), cacheSeconds: 43200 };
  }

  const page = Math.min(500, Math.max(1, Number.parseInt(q.get('pg') || '1', 10) || 1));
  const wd = (q.get('wd') || '').trim().slice(0, 100);

  // 搜索：电影与电视剧一起搜（TMDB /search/multi），保持 TMDB 相关性顺序。
  if (wd) {
    const data = await tmdb('/search/multi', { query: wd, page: String(page), include_adult: 'false' }, 600);
    const list = (data.results || [])
      .filter(x => x.media_type === 'movie' || x.media_type === 'tv')
      .map(x => toVod(x, x.media_type));
    return {
      body: envelope({
        page,
        pagecount: Math.min(data.total_pages || 1, 500),
        limit: list.length,
        total: data.total_results || list.length,
        list
      }),
      cacheSeconds: 600
    };
  }

  // 分类列表（ac=list 首页与 ac=detail&t= 分类页共用此逻辑）。
  const category = CATEGORIES.find(c => String(c.type_id) === (q.get('t') || '')) || CATEGORIES[0];
  const filters = parseFilters(q);
  const params = discoverParams(category, page, filters);
  const data = await tmdb(`/discover/${category.kind}`, params, category.ttl);
  const list = (data.results || []).map(item =>
    toVod(item, category.kind, { type_id: category.type_id, type_name: category.type_name }));
  return {
    body: envelope({
      page,
      pagecount: Math.min(data.total_pages || 1, 500),
      limit: list.length,
      total: data.total_results || 0,
      list
    }),
    cacheSeconds: category.ttl
  };
}

function buildTvbox(origin) {
  return {
    sites: [
      {
        key: 'yingxia_tmdb',
        name: '🎬 TMDB 影视发现',
        type: 1,
        api: `${origin}/api.php/provide/vod/`,
        searchable: 1,
        quickSearch: 1,
        filterable: 1,
        filters: buildFilters()
      }
    ]
  };
}

function health() {
  return {
    status: 'ok',
    service: 'yingxia-tmdb',
    version: VERSION,
    tmdbConfigured: Boolean(process.env.TMDB_API_KEY),
    serverTime: new Date().toISOString()
  };
}

module.exports = {
  CATEGORIES, MOVIE_GENRES, TV_GENRES, VERSION,
  discoverParams, parseFilters, toVod, toVodDetail, pickOverview,
  parseVodId, handleCms, buildTvbox, buildFilters, health
};
