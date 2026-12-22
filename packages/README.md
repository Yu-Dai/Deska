# packages

跟著 Deska 一起走的兩個套件。打包時從這裡帶進安裝包，開發時 Deska 也直接用這裡的版本。
兩個套件各自獨立，可以單獨拿去別的專案用，用法見各自資料夾裡的說明。

| 資料夾 | 內容 | 版本 |
|---|---|---|
| `llm-wiki/` | 知識庫工具：`kb` 指令與 wiki MCP server（Node.js） | e8fe7a8 |
| `to-markdown/` | 把 PDF、Word、Excel、PowerPoint、CSV 轉成 Markdown（Python） | 1af5f0c |

相依套件不進版控：

- `llm-wiki/`：在資料夾裡執行 `npm install --omit=dev`。
- `to-markdown/`：只有轉 PDF 需要，`pip install --trusted-host pypi.org --trusted-host files.pythonhosted.org -r to-markdown/requirements-pdf.txt`。

打包腳本（`packaging\build.bat`）會自己檢查並安裝，不用手動做。
