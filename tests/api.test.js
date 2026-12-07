'use strict';
// 离线测试：用假的 fetch 拦截 TMDB 请求，不访问真实 API、不需要真实密钥。
const test = require('node:test');
const assert = require('node:assert/strict');

process.env.TMDB_API_KEY = 'TEST_KEY_DO_NOT_LEAK';

const requestedUrls = [];
const movieItem = {
  id: 603, title: '测试电影', original_title: 'Test Movie',
  release_date: '2026-11-20', poster_path: '/abc.jpg', backdrop_path: '/bg.jpg',
  vote_average: 8.66, vote_count: 1234, overview: '中文简介', genre_ids: [28]
};
const tvItem = {
  id: 100, name: '测试剧集', original_name: 'Test Show',
  first_air_date: '2026-11-01', poster_path: '/tv.jpg',
  vote_average: 7.5, vote_count: 88, overview: '剧集简介'
};
const movieDetail = {
  ...movieItem, overview: '', runtime: 136,
  genres: [{ id: 28, name: '动作' }],
  production_countries: [{ name: '美国' }], original_language: 'en',
  credits: {
    cast: [{ name: '演员甲' }, { name: '演员乙' }],
    crew: [{ name: '导演甲', job: 'Director' }, { name: '制片人', job: 'Producer' }]
  },
  translations: { translations: [
    { iso_639_1: 'zh', iso_3166_1: 'TW', data: { overview: '繁體簡介' } },
    { iso_639_1: 'en', iso_3166_1: 'US', data: { overview: 'English overview' } }
  ] }
};

global.fetch = async (url) => {
  const u = new URL(String(url));
  requestedUrls.push(u);
  let body;
  if (u.pathname === '/3/discover/movie' || u.pathname === '/3/discover/tv') {
    body = { page: 1, total_pages: 7, total_results: 123, results: [u.pathname.endsWith('/tv') ? tvItem : movieItem] };
  } else if (u.pathname === '/3/search/multi') {
    body = { page: 1, total_pages: 1, total_results: 3, results: [
      { ...movieItem, media_type: 'movie' }, { ...tvItem, media_type: 'tv' }, { id: 999, media_type: 'person', name: '某人' }
    ] };
  } else if (u.pathname === '/3/movie/603') {
    body = movieDetail;
  } else {
    return { ok: false, status: 404, json: async () => ({ status_message: 'not found' }) };
  }
  return { ok: true, status: 200, json: async () => body };
};

const { route } = require('../lib/app');
const headers = { host: 'example.vercel.app' };
async function get(path) {
  const r = await route('GET', path, headers);
  return r.body;
}
function lastUrl(pathname) {
  return requestedUrls.filter(u => u.pathname === pathname).pop();
}

test('health: 状态正常且不泄露密钥', async () => {
  const body = await get('/api/health');
  assert.equal(body.status, 'ok');
  assert.equal(body.tmdbConfigured, true);
  assert.ok(body.serverTime);
  assert.ok(!JSON.stringify(body).includes('TEST_KEY_DO_NOT_LEAK'));
});

test('tvbox: 订阅结构完整', async () => {
  const body = await get('/api/tvbox');
  assert.equal(body.sites.length, 1);
  const s = body.sites[0];
  assert.equal(s.type, 1);
  assert.equal(s.api, 'https://example.vercel.app/api.php/provide/vod/');
  assert.equal(s.searchable, 1);
  assert.equal(s.quickSearch, 1);
  assert.equal(s.filterable, 1);
  assert.ok(s.key && s.name);
  assert.ok(s.filters['8'], '年度电影应有年份筛选');
  assert.ok(s.filters['8'].some(f => f.key === 'year'));
});

test('ac=list: 返回 8 个分类和默认列表', async () => {
  const body = await get('/api.php/provide/vod/?ac=list');
  assert.equal(body.code, 1);
  assert.equal(body.class.length, 8);
  // 映匣从响应顶层 filters 读取栏目筛选项（tvbox-silicon 的 home answer 解析）。
  assert.ok(body.filters['7'].some(f => f.key === 'genre'), '热门电视剧应有类型筛选');
  assert.ok(body.filters['8'].some(f => f.key === 'year'), '年度电影应有年份筛选');
  assert.equal(body.list.length, 1);
  assert.equal(body.list[0].vod_id, 'm603');
  assert.equal(body.list[0].vod_pic, 'https://image.tmdb.org/t/p/w500/abc.jpg');
  assert.equal(body.list[0].vod_score, '8.7');
  assert.equal(body.pagecount, 7);
});

test('数字发行分类: 使用发行类型 4 和 release_date', async () => {
  requestedUrls.length = 0;
  const body = await get('/api.php/provide/vod/?ac=detail&t=3&pg=1');
  assert.equal(body.list.length, 1);
  const u = lastUrl('/3/discover/movie');
  assert.equal(u.searchParams.get('with_release_type'), '4');
  assert.ok(u.searchParams.get('release_date.gte'));
  assert.equal(u.searchParams.get('primary_release_date.gte'), null);
  assert.equal(u.searchParams.get('sort_by'), 'release_date.desc');
});

test('年度高分分类: 最低票数 200 且按评分排序', async () => {
  requestedUrls.length = 0;
  await get('/api.php/provide/vod/?ac=detail&t=5&pg=2');
  const u = lastUrl('/3/discover/movie');
  assert.equal(u.searchParams.get('vote_count.gte'), '200');
  assert.equal(u.searchParams.get('sort_by'), 'vote_average.desc');
  assert.equal(u.searchParams.get('page'), '2');
});

test('年度电影分类: ext 年份筛选生效', async () => {
  requestedUrls.length = 0;
  const ext = Buffer.from(JSON.stringify({ year: '2024', genre: '28' })).toString('base64');
  await get(`/api.php/provide/vod/?ac=detail&t=8&pg=1&ext=${encodeURIComponent(ext)}`);
  const u = lastUrl('/3/discover/movie');
  assert.equal(u.searchParams.get('primary_release_year'), '2024');
  assert.equal(u.searchParams.get('with_genres'), '28');
});

test('电视剧分类: 映匣 f 参数类型筛选生效', async () => {
  requestedUrls.length = 0;
  const f = encodeURIComponent(JSON.stringify({ genre: '10765' }));
  await get(`/api.php/provide/vod/?ac=detail&t=7&pg=1&f=${f}`);
  const u = lastUrl('/3/discover/tv');
  assert.equal(u.searchParams.get('with_genres'), '10765');
});

test('丰富筛选: 电视剧地区/年份/评分与电影语言/排序', async () => {
  requestedUrls.length = 0;
  const f1 = encodeURIComponent(JSON.stringify({ origin: 'JP', year: '2023', rating: '8' }));
  await get(`/api.php/provide/vod/?ac=detail&t=6&pg=1&f=${f1}`);
  const u1 = lastUrl('/3/discover/tv');
  assert.equal(u1.searchParams.get('with_origin_country'), 'JP');
  assert.equal(u1.searchParams.get('first_air_date_year'), '2023');
  assert.equal(u1.searchParams.get('first_air_date.gte'), null);
  assert.equal(u1.searchParams.get('vote_average.gte'), '8');
  assert.equal(u1.searchParams.get('vote_count.gte'), '30');

  requestedUrls.length = 0;
  const f2 = encodeURIComponent(JSON.stringify({ origin: 'ja', sort: 'rating', year: '2020' }));
  await get(`/api.php/provide/vod/?ac=detail&t=1&pg=1&f=${f2}`);
  const u2 = lastUrl('/3/discover/movie');
  assert.equal(u2.searchParams.get('with_original_language'), 'ja');
  assert.equal(u2.searchParams.get('sort_by'), 'vote_average.desc');
  assert.equal(u2.searchParams.get('vote_count.gte'), '100');
  assert.equal(u2.searchParams.get('primary_release_year'), '2020');
  assert.equal(u2.searchParams.get('primary_release_date.gte'), null);
});

test('搜索: 电影电视剧合并且过滤人物', async () => {
  const body = await get('/api.php/provide/vod/?ac=detail&wd=' + encodeURIComponent('沙丘'));
  assert.equal(body.list.length, 2);
  assert.deepEqual(body.list.map(x => x.vod_id), ['m603', 't100']);
});

test('详情: 字段完整、无播放地址、简介繁体回退', async () => {
  const body = await get('/api.php/provide/vod/?ac=detail&ids=m603');
  assert.equal(body.list.length, 1);
  const v = body.list[0];
  assert.equal(v.vod_name, '测试电影');
  assert.equal(v.vod_en, 'Test Movie');
  assert.equal(v.vod_actor, '演员甲,演员乙');
  assert.equal(v.vod_director, '导演甲');
  assert.equal(v.vod_class, '动作');
  assert.equal(v.vod_area, '美国');
  assert.equal(v.vod_duration, '136');
  assert.equal(v.vod_pic_slide, 'https://image.tmdb.org/t/p/w1280/bg.jpg');
  assert.equal(v.vod_content, '繁體簡介');
  assert.equal(v.vod_play_url, '');
  assert.equal(v.vod_play_from, '');
  assert.ok(!JSON.stringify(body).includes('TEST_KEY_DO_NOT_LEAK'));
});

test('电视剧分类: 使用 first_air_date 字段', async () => {
  requestedUrls.length = 0;
  const body = await get('/api.php/provide/vod/?ac=detail&t=6&pg=1');
  assert.equal(body.list[0].vod_id, 't100');
  const u = lastUrl('/3/discover/tv');
  assert.ok(u.searchParams.get('first_air_date.gte'));
  assert.equal(u.searchParams.get('sort_by'), 'first_air_date.desc');
});
