// 打包筆記的編輯器（Milkdown）：在這個資料夾執行 npm install 之後 npm run build
// 產生 ui/notes/vendor/editor.js 與 editor.css，再把套件樣式裡寫死的顏色換成品牌代號（sam-brand 不允許寫死的顏色，深色模式也才會跟著變）。
'use strict';
const fs = require('fs');
const path = require('path');
const esbuild = require('esbuild');

const out = path.join(__dirname, '..', '..', 'ui', 'notes', 'vendor');
// 套件樣式裡寫死的顏色 → 品牌代號。套件更新後如果多了新的，下面會直接報錯，照樣補在這裡。
const COLORS = [
  [/#8cf\b/g, 'var(--blue)'],
  [/#adf\b/g, 'var(--blue-tint)'],
  [/#c8c8ff66\b/g, 'var(--blue-tint)'],
  [/#1d192b14\b/g, 'color-mix(in srgb,var(--ink) 8%,transparent)'],
  [/1px solid black\b/g, '1px solid var(--ink)'],
  [/(--prosemirror-virtual-cursor-color:\s*)red\b/g, '$1var(--blue-solid)'],
];

esbuild.buildSync({
  entryPoints: [path.join(__dirname, 'index.js')],
  bundle: true,
  minify: true,
  format: 'iife',
  target: 'chrome120',
  legalComments: 'none',
  outfile: path.join(out, 'editor.js'),
  logLevel: 'warning',
});

const file = path.join(out, 'editor.css');
let css = fs.readFileSync(file, 'utf8');
for (const [from, to] of COLORS) css = css.replace(from, to);
const left = css.match(/#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(/g);
if (left) {
  console.error('editor.css 還有寫死的顏色，請補進 tools/note-editor/build.js 的 COLORS：', [...new Set(left)].join(' '));
  process.exit(1);
}
fs.writeFileSync(file, css);
const kb = (name) => `${Math.round(fs.statSync(path.join(out, name)).size / 1024)} KB`;
console.log(`editor.js ${kb('editor.js')}，editor.css ${kb('editor.css')}`);
