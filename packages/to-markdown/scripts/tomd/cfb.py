"""讀取「複合檔案」（Compound File Binary，Outlook 的 .msg 用的容器格式）。只用 Python 內建功能。

複合檔案像一個小型的檔案系統：裡面有資料夾（storage）與檔案（stream）。
這裡只做讀取：開檔後用 Storage 物件走訪資料夾、讀出檔案內容。
"""

import struct

_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_END = 0xFFFFFFFE          # 一條鏈的結尾
_FREE = 0xFFFFFFFF
_NONE = 0xFFFFFFFF         # 目錄項目沒有兄弟或子項目
_MAX_ENTRIES = 200000      # 防止損毀的檔案讓走訪停不下來


class CfbError(ValueError):
    pass


class Storage:
    """一個資料夾。children 是 名稱 -> Storage 或 _Stream。"""

    def __init__(self, name):
        self.name = name
        self.children = {}

    def storages(self, prefix=""):
        return [item for name, item in sorted(self.children.items())
                if isinstance(item, Storage) and name.startswith(prefix)]

    def storage(self, name):
        item = self.children.get(name)
        return item if isinstance(item, Storage) else None

    def read(self, name):
        """讀出一個檔案的內容；沒有這個檔案回傳 None。"""
        item = self.children.get(name)
        return item.read() if isinstance(item, _Stream) else None

    def names(self):
        return [name for name, item in self.children.items() if isinstance(item, _Stream)]


class _Stream:
    def __init__(self, name, reader, start, size):
        self.name = name
        self._reader, self._start, self._size = reader, start, size

    def read(self):
        return self._reader.stream(self._start, self._size)


class _Reader:
    def __init__(self, data):
        if data[:8] != _SIGNATURE or len(data) < 512:
            raise CfbError("不是 Outlook 的 .msg 檔（檔案開頭不符）")
        self.data = data
        sector_shift, mini_shift = struct.unpack_from("<HH", data, 30)
        if sector_shift not in (9, 12) or mini_shift != 6:
            raise CfbError("檔案結構不正確，可能已損毀")
        self.sector = 1 << sector_shift
        self.mini = 1 << mini_shift
        (_, fat_count, dir_start, _, self.cutoff, minifat_start, minifat_count,
         difat_start, difat_count) = struct.unpack_from("<IIIIIIIII", data, 40)

        # FAT 的位置清單：前 109 個在檔頭，其餘在 DIFAT 區塊裡
        fat_sectors = [s for s in struct.unpack_from("<109I", data, 76) if s < _END]
        per = self.sector // 4
        seen = set()
        while difat_start < _END and len(seen) <= difat_count + 1:
            if difat_start in seen:
                raise CfbError("檔案結構不正確，可能已損毀")
            seen.add(difat_start)
            values = struct.unpack_from("<%dI" % per, self._sector(difat_start))
            fat_sectors.extend(s for s in values[:-1] if s < _END)
            difat_start = values[-1]
        self.fat = []
        for index in fat_sectors[:fat_count] if fat_count else fat_sectors:
            self.fat.extend(struct.unpack_from("<%dI" % per, self._sector(index)))

        self.minifat = []
        if minifat_count and minifat_start < _END:
            raw = self._chain(minifat_start)
            self.minifat = list(struct.unpack_from("<%dI" % (len(raw) // 4), raw))
        self.directory = self._chain(dir_start)
        self.ministream = b""

    def _sector(self, index):
        start = (index + 1) * self.sector
        chunk = self.data[start:start + self.sector]
        if len(chunk) < self.sector:
            chunk += b"\x00" * (self.sector - len(chunk))
        return chunk

    def _chain(self, start, size=None):
        parts, seen = [], set()
        while start < _END:
            if start in seen or start >= len(self.fat):
                raise CfbError("檔案結構不正確，可能已損毀")
            seen.add(start)
            parts.append(self._sector(start))
            start = self.fat[start]
        data = b"".join(parts)
        return data if size is None else data[:size]

    def stream(self, start, size):
        if size == 0:
            return b""
        if size >= self.cutoff:
            return self._chain(start, size)
        parts, seen = [], set()
        while start < _END:
            if start in seen or start >= len(self.minifat):
                raise CfbError("檔案結構不正確，可能已損毀")
            seen.add(start)
            parts.append(self.ministream[start * self.mini:(start + 1) * self.mini])
            start = self.minifat[start]
        return b"".join(parts)[:size]

    def entry(self, index):
        raw = self.directory[index * 128:(index + 1) * 128]
        if len(raw) < 128:
            raise CfbError("檔案結構不正確，可能已損毀")
        name_len = struct.unpack_from("<H", raw, 64)[0]
        name = raw[:max(0, min(name_len, 64) - 2)].decode("utf-16-le", errors="replace")
        kind = raw[66]
        left, right, child = struct.unpack_from("<III", raw, 68)
        start, size = struct.unpack_from("<IQ", raw, 116)
        if self.sector == 512:
            size &= 0xFFFFFFFF   # 舊版格式的高位元沒有定義
        return name, kind, left, right, child, start, size

    def tree(self):
        name, kind, _, _, child, start, size = self.entry(0)
        if kind != 5:
            raise CfbError("檔案結構不正確，可能已損毀")
        self.ministream = self._chain(start, size) if start < _END else b""
        root = Storage(name)
        count = [0]
        self._fill(root, child, count)
        return root

    def _fill(self, parent, first, count):
        """把同一層的項目（存成二元樹）全部放進 parent。"""
        stack = [first]
        while stack:
            index = stack.pop()
            if index == _NONE:
                continue
            count[0] += 1
            if count[0] > _MAX_ENTRIES:
                raise CfbError("檔案結構不正確，可能已損毀")
            name, kind, left, right, child, start, size = self.entry(index)
            stack.extend((left, right))
            if kind == 1:
                node = Storage(name)
                parent.children[name] = node
                self._fill(node, child, count)
            elif kind == 2:
                parent.children[name] = _Stream(name, self, start, size)


def open_bytes(data):
    """回傳最上層的 Storage。"""
    try:
        return _Reader(data).tree()
    except struct.error:
        raise CfbError("檔案結構不正確，可能已損毀")


def open_file(path):
    with open(path, "rb") as handle:
        return open_bytes(handle.read())
