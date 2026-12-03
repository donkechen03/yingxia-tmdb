'use strict';
// 本地开发服务器：路由与 Vercel 保持一致。
// 用法：TMDB_API_KEY=你的v3key npm run dev  （默认端口 3000）
const http = require('http');
const { route } = require('./lib/app');

const port = Number(process.env.PORT || 3000);
http.createServer(async (req, res) => {
  const { status, body } = await route(req.method, req.url, req.headers);
  res.statusCode = status;
  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.end(JSON.stringify(body));
}).listen(port, () => {
  console.log(`yingxia-tmdb local server: http://localhost:${port}`);
  console.log(`  health: http://localhost:${port}/api/health`);
  console.log(`  tvbox : http://localhost:${port}/api/tvbox`);
  console.log(`  cms   : http://localhost:${port}/api.php/provide/vod/?ac=list`);
});
