'use strict';
// 统一路由：Vercel 函数与本地开发服务器共用。
// 路径按后缀匹配，兼容 Vercel rewrite 前后的两种 req.url 形态。
const { handleCms, buildTvbox, health } = require('./cms');

function originOf(headers) {
  const host = headers['x-forwarded-host'] || headers.host || 'localhost';
  const proto = headers['x-forwarded-proto'] || (String(host).includes('localhost') ? 'http' : 'https');
  return `${proto}://${host}`;
}

async function route(method, rawUrl, headers = {}) {
  const url = new URL(rawUrl, 'http://placeholder.local');
  const path = url.pathname.replace(/\/+$/, '') || '/';
  if (method !== 'GET') {
    return { status: 405, cacheSeconds: 0, body: { code: 0, msg: 'GET only', list: [] } };
  }
  try {
    if (path.endsWith('/api/health') || path === '/health') {
      return { status: 200, cacheSeconds: 0, body: health() };
    }
    if (path.endsWith('/api/tvbox')) {
      return { status: 200, cacheSeconds: 300, body: buildTvbox(originOf(headers)) };
    }
    if (path.endsWith('/provide/vod') || path.endsWith('/api/vod')) {
      return { status: 200, ...(await handleCms(url.searchParams)) };
    }
    return { status: 404, cacheSeconds: 0, body: { code: 0, msg: 'Not found', list: [] } };
  } catch (e) {
    // 对客户端返回合法 JSON 空列表，避免客户端把整源标记为损坏；错误信息不含任何密钥。
    return {
      status: 200,
      cacheSeconds: 0,
      body: { code: 0, msg: e.message || '接口错误', page: 1, pagecount: 1, limit: 20, total: 0, list: [], class: [] }
    };
  }
}

// Vercel Serverless Function 适配（req/res 风格）。
async function handle(req, res) {
  const { status, cacheSeconds, body } = await route(req.method, req.url, req.headers || {});
  res.statusCode = status;
  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, OPTIONS');
  if (cacheSeconds > 0) {
    res.setHeader('Cache-Control', `public, s-maxage=${cacheSeconds}, stale-while-revalidate=86400`);
  } else {
    res.setHeader('Cache-Control', 'no-store');
  }
  res.end(JSON.stringify(body));
}

module.exports = { route, handle };
