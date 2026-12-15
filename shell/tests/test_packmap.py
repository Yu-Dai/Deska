"""整包來源的程式部分：建議、套件地圖、先分組、檢查分工。"""
from __future__ import annotations

import pytest

from deska import packmap


def write(folder, name, text):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_suggests_bundle_only_when_code_is_the_majority():
    assert packmap.suggest_bundle(["a.c", "a.h", "README.md"])[0] is True
    assert "2 個程式碼檔" in packmap.suggest_bundle(["a.c", "a.h", "README.md"])[1]
    assert packmap.suggest_bundle(["meeting.md", "spec.md"])[0] is False
    assert packmap.suggest_bundle(["tool.py", "a.md", "b.md", "c.md"])[0] is False, "只有少數程式碼檔時不建議"
    assert packmap.suggest_bundle(["main.c"])[0] is False


def test_map_lists_files_references_definitions_and_entry_points(tmp_path):
    write(tmp_path, "drv/i2c.h", "struct dev { int addr; };\nint i2c_read(struct dev *d);\n")
    write(tmp_path, "drv/i2c.c", '#include "i2c.h"\n#include <linux/module.h>\nint i2c_read(struct dev *d)\n{\n    if (d)\n        return d->addr;\n    return 0;\n}\n')
    write(tmp_path, "drv/main.c", '#include "i2c.h"\nstatic int nvt_probe(struct dev *d)\n{\n    return i2c_read(d);\n}\nmodule_init(nvt_init);\n')
    write(tmp_path, "tool/flash.py", "import os\nfrom helper import crc\n\ndef flash(path):\n    pass\n\nif __name__ == \"__main__\":\n    flash(\"x\")\n")
    write(tmp_path, "tool/helper.py", "def crc(data):\n    return 0\n")
    write(tmp_path, "README.md", "# 驅動\n\n## 編譯\n\n先看 main.c。\n")
    sources = ["drv/i2c.h", "drv/i2c.c", "drv/main.c", "tool/flash.py", "tool/helper.py", "README.md"]
    text = packmap.build_map(tmp_path, sources)

    assert "| raw/drv/i2c.c | 8 |" in text
    assert "- raw/drv/i2c.c 引用：raw/drv/i2c.h" in text, "系統標頭檔不在這一批裡，不列"
    assert "- raw/tool/flash.py 引用：raw/tool/helper.py" in text
    assert "- raw/README.md 引用：raw/drv/main.c" in text, "文件用內文提到的檔名當引用"
    assert "- raw/drv/i2c.c：i2c_read" in text and "if" not in text.split("## 3.")[1].split("## 4.")[0].split("raw/drv/i2c.c：")[1].splitlines()[0]
    assert "- raw/drv/i2c.h：" not in text, "宣告（以分號結尾）不算定義"
    assert "- raw/README.md：驅動、編譯" in text
    entries = text.split("## 4. 可能的進入點")[1]
    assert "raw/drv/main.c：nvt_probe" in entries and "module_init(nvt_init)" in entries and "raw/tool/flash.py：__main__" in entries


def test_pre_group_keeps_pairs_together_and_respects_limits(tmp_path):
    for name in ("drv/a.c", "drv/a.h", "drv/b.c", "tool/x.py"):
        write(tmp_path, name, "int x;\n")
    write(tmp_path, "drv/big.c", "int x;\n" * (packmap.GROUP_MAX_LINES + 1))
    groups = packmap.pre_group(tmp_path, ["drv/b.c", "tool/x.py", "drv/a.h", "drv/big.c", "drv/a.c"])
    assert groups == [["drv/a.c", "drv/a.h", "drv/b.c"], ["drv/big.c"], ["tool/x.py"]]


def test_plan_must_cover_every_file_exactly_once():
    sources = ["a.c", "a.h", "b.c"]
    good = packmap.validate_plan({"groups": [{"name": "A", "files": ["raw/a.c", "a.h"], "focus": "x"}, {"files": ["raw/b.c"]}],
                                  "shared": [{"topic": "結構", "page": "driver/dev", "group": 1}], "flows": [{"title": "啟動"}]}, sources)
    assert good["groups"][0]["files"] == ["a.c", "a.h"] and good["groups"][1]["name"] == "第 2 組"
    assert good["shared"] == [{"topic": "結構", "page": "driver/dev", "group": 1}] and good["flows"][0]["title"] == "啟動"
    cases = [
        ({"groups": []}, "沒有任何一組"),
        ({"groups": [{"files": ["raw/a.c", "raw/a.h"]}]}, "raw/b.c"),
        ({"groups": [{"files": ["raw/a.c", "raw/a.h", "raw/b.c"]}, {"files": ["raw/a.c"]}]}, "同時出現"),
        ({"groups": [{"files": ["raw/a.c", "raw/a.h", "raw/b.c", "raw/zzz.c"]}]}, "不在這一批"),
        ({"groups": [{"files": sources}], "shared": [{"topic": "t", "page": "Bad Page", "group": 1}]}, "頁面代號"),
        ({"groups": [{"files": sources}], "shared": [{"topic": "t", "page": "a/b", "group": 2}]}, "負責組別"),
        ({"groups": [{"files": sources}], "flows": [{"title": str(n)} for n in range(4)]}, "最多 3 條"),
    ]
    for plan, expected in cases:
        with pytest.raises(packmap.PlanError, match=expected):
            packmap.validate_plan(plan, sources)
