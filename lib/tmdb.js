'use strict';
// TMDB API v3 client with a small in-memory cache.
// The API key is read from the TMDB_API_KEY environment variable only;
// it is never written to code, logs or responses.
const TMDB_BASE = 'https://api.themoviedb.org/3';
const cache = new Map(); // cacheKey -> { expiresAt, data }

function cacheKey(path, params) {
  const entries = [...params.entries()].sort((a, b) => (a[0] < b[0] ? -1 : 1));
  return path + '?' + entries.map(([k, v]) => `${k}=${v}`).join('&');
}

async function tmdb(path, paramsObj = {}, ttlSeconds = 3600) {
  const key = process.env.TMDB_API_KEY;
  if (!key) {
    const e = new Error('服务端未配置 TMDB_API_KEY 环境变量');
    e.status = 503;
    throw e;
  }
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(paramsObj)) {
    if (v !== undefined && v !== null && v !== '') params.set(k, String(v));
  }
  if (!params.has('language')) params.set('language', 'zh-CN');
  params.set('api_key', key);

  const ck = cacheKey(path, params);
  const hit = cache.get(ck);
  if (hit && hit.expiresAt > Date.now()) return hit.data;

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 9000);
  try {
    const response = await fetch(`${TMDB_BASE}${path}?${params}`, {
      headers: { Accept: 'application/json' },
      signal: controller.signal
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const e = new Error(`TMDB 请求失败 (${response.status}): ${body.status_message || '未知错误'}`);
      e.status = 502;
      throw e;
    }
    if (ttlSeconds > 0) cache.set(ck, { expiresAt: Date.now() + ttlSeconds * 1000, data: body });
    return body;
  } finally {
    clearTimeout(timer);
  }
}

module.exports = { tmdb, _cache: cache };
