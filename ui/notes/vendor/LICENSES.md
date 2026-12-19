# editor.js、editor.css 內含的第三方套件

`editor.js` 與 `editor.css` 由 `tools/note-editor/index.js` 打包而成（在那個資料夾執行 `npm run build`）。內含的套件除了 DOMPurify 以外全部是 MIT 授權；DOMPurify 是 MPL-2.0 與 Apache-2.0 雙授權，這裡採用 Apache-2.0。

| 套件 | 著作權人 | 授權 |
| --- | --- | --- |
| @milkdown/crepe、@milkdown/kit 與其餘 @milkdown/* | Mirone 與 Milkdown 貢獻者 | MIT |
| prosemirror-model、-state、-view、-transform、-commands、-keymap、-history、-inputrules、-schema-list、-gapcursor、-changeset、orderedmap、rope-sequence、w3c-keyname、crelt、style-mod | Marijn Haverbeke 與其他貢獻者 | MIT |
| prosemirror-tables | ProseMirror 貢獻者 | MIT |
| prosemirror-drop-indicator、prosemirror-virtual-cursor、prosemirror-safari-ime-span、@ocavue/utils | ocavue | MIT |
| codemirror、@codemirror/*、@lezer/*、@marijn/find-cluster-break | Marijn Haverbeke 與其他貢獻者 | MIT |
| unified、remark-parse、remark-stringify、remark-gfm、remark-inline-links、mdast-util-*、micromark 與 micromark-*、unist-util-*、vfile、vfile-message、bail、trough、zwitch、ccount、devlop、longest-streak、markdown-table、decode-named-character-reference、is-plain-obj、escape-string-regexp、get-east-asian-width | Titus Wormer、Sindre Sorhus 與 unified 貢獻者 | MIT |
| micromark-extension-cjk-friendly、micromark-extension-cjk-friendly-util、mdast-util-to-markdown-cjk-friendly | Tatsunori Uchino | MIT |
| vue、@vue/reactivity、@vue/runtime-core、@vue/runtime-dom、@vue/shared | Yuxi (Evan) You 與 Vue 貢獻者 | MIT |
| @floating-ui/core、@floating-ui/dom、@floating-ui/utils | Floating UI 貢獻者 | MIT |
| lodash-es | OpenJS Foundation 與其他貢獻者 | MIT |
| nanoid | Andrey Sitnik | MIT |
| clsx | Luke Edwards | MIT |
| extend | Stefan Thomas | MIT |
| dompurify | Dr.-Ing. Mario Heiderich, Cure53 | Apache-2.0 |

完整清單可以用 esbuild 的 metafile 重新產生；各套件的原始授權檔在 `node_modules/<套件>/LICENSE`。

## MIT License

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.

## Apache License 2.0（DOMPurify）

Copyright Dr.-Ing. Mario Heiderich, Cure53

Licensed under the Apache License, Version 2.0 (the "License"); you may not
use this software except in compliance with the License. You may obtain a
copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
License for the specific language governing permissions and limitations
under the License.
