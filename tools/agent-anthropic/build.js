// 產生 agent/tools/vendor/anthropic.mjs：Agent 服務用 Anthropic 格式連模型時載入。
// 版本要和 agent/vendor/VERSIONS.json 裡的 @ai-sdk/provider、@ai-sdk/provider-utils 相同，兩邊的模型介面才對得上。
// 重新打包：在這個資料夾執行 npm install、npm run build。
const path = require('node:path');
const esbuild = require('esbuild');

esbuild.buildSync({
  stdin: { contents: "export { createAnthropic } from '@ai-sdk/anthropic';", resolveDir: __dirname },
  outfile: path.join(__dirname, '..', '..', 'agent', 'tools', 'vendor', 'anthropic.mjs'),
  bundle: true, format: 'esm', platform: 'node', target: 'node22', minify: true, legalComments: 'none',
});
