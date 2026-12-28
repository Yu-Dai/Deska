"""啟動檔：打包後由 Deska.bat、開機自動啟動、右鍵選單用內附的 pythonw.exe 執行。開發時也可以用 python -m deska。

用 -I 執行時 Python 不會把這個檔案所在的資料夾加進搜尋路徑，所以這裡自己加。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from deska.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
