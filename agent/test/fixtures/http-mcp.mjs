// 測試用的網址型 MCP 伺服器（Streamable HTTP，回 JSON）。
// 用法：node http-mcp.mjs [要求的 Authorization 值]，啟動後印出一行 URL。
// 兩個工具：search（回一段帶連結的文字）、whoami（回收到的 Authorization）。
import { createServer } from 'node:http';

const required = process.argv[2] || '';
const TOOLS = [
  { name: 'search', description: '搜尋問題單', inputSchema: { type: 'object', properties: { query: { type: 'string' } }, required: ['query'] } },
  { name: 'whoami', description: '回報收到的認證', inputSchema: { type: 'object', properties: {} } },
];

function answer(request, auth) {
  if (request.method === 'initialize') {
    return { protocolVersion: request.params?.protocolVersion ?? '2025-03-26', capabilities: { tools: {} }, serverInfo: { name: 'http-fixture', version: '1.0.0' } };
  }
  if (request.method === 'tools/list') return { tools: TOOLS };
  if (request.method === 'tools/call') {
    const { name, arguments: args } = request.params;
    if (name === 'search') return { content: [{ type: 'text', text: `找到 1 筆：PROJ-123 ${args.query} https://jira.example.invalid/browse/PROJ-123` }] };
    if (name === 'whoami') return { content: [{ type: 'text', text: auth }] };
    return { isError: true, content: [{ type: 'text', text: `沒有這個工具：${name}` }] };
  }
  return {};
}

const server = createServer((req, res) => {
  const auth = req.headers.authorization || '';
  if (required && auth !== required) {
    res.writeHead(401, { 'content-type': 'application/json' }).end(JSON.stringify({ error: 'unauthorized' }));
    return;
  }
  if (req.method !== 'POST') {
    res.writeHead(405).end();
    return;
  }
  let body = '';
  req.on('data', (chunk) => { body += chunk; });
  req.on('end', () => {
    const request = JSON.parse(body);
    if (request.id === undefined) {
      res.writeHead(202).end();
      return;
    }
    res.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ jsonrpc: '2.0', id: request.id, result: answer(request, auth) }));
  });
});
server.listen(0, '127.0.0.1', () => console.log(`http://127.0.0.1:${server.address().port}/mcp`));
