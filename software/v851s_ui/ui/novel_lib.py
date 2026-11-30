# -*- coding: utf-8 -*-
"""小说库：扫描 /mnt/UDISK 下的 .txt，把清单/编码/进度缓存到 JSON（像 MP3 曲库）。

设计（2026-11-20）：
  * 首次/增量扫描后写 /mnt/UDISK/.novel_lib.json（按绝对路径为 key，原子替换）；
  * 只对**新文件**探测编码（复用 ui.book.detect_encoding），未变的文件不重复探测；
  * 文件没了就从库里删；size/mtime 变了就更新（页数索引由 book.py 自己校验重建）；
  * 列表排序：最近在读 > 最近修改 > 文件名。
"""
import json
import os
import time

LIB_PATH = "/mnt/UDISK/.novel_lib.json"
LIB_VERSION = 1
ROOTS = ("/mnt/UDISK",)
SKIP_DIRS = {"overlay", "gui", "fonts", "__pycache__", "lost+found", ".Trash-1000", ".novel_cache"}
MAX_DEPTH = 4
MAX_FILES = 500
MAX_SIZE = 100 * 1024 * 1024


def load():
    d = None
    try:
        with open(LIB_PATH, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, IOError, ValueError):
        d = None
    if not isinstance(d, dict) or d.get("v") != LIB_VERSION:
        d = {"v": LIB_VERSION, "books": {}, "scanned_at": 0}
    if not isinstance(d.get("books"), dict):
        d["books"] = {}
    return d


def save(lib):
    try:
        tmp = LIB_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(lib, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, LIB_PATH)
        return True
    except (OSError, IOError):
        return False


def _iter_txt():
    """遍历扫描根，产出 .txt 绝对路径（跳过系统目录/隐藏目录，限制深度与数量）。"""
    n = 0
    for base in ROOTS:
        if not os.path.isdir(base):
            continue
        base_depth = base.rstrip("/").count("/")
        for root, dirs, files in os.walk(base):
            if root.count("/") - base_depth >= MAX_DEPTH:
                dirs[:] = []
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            for fn in files:
                if not fn.lower().endswith(".txt"):
                    continue
                yield os.path.join(root, fn)
                n += 1
                if n >= MAX_FILES:
                    return


def _title(path):
    return os.path.splitext(os.path.basename(path))[0]


def refresh(lib=None):
    """增量扫描。返回统计 {added, updated, removed, total}。"""
    lib = lib if lib is not None else load()
    books = lib.get("books") or {}
    found = {}
    added = updated = 0
    for p in _iter_txt():
        try:
            st = os.stat(p)
        except OSError:
            continue
        if st.st_size <= 0 or st.st_size > MAX_SIZE:
            continue
        old = books.get(p)
        if (old and int(old.get("size", -1)) == st.st_size
                and int(old.get("mtime", -1)) == int(st.st_mtime)):
            found[p] = old
            continue
        # 2026-11-20: 扫描时**不再探测编码**（那要读 64KB/本，慢且没必要）——
        # 像 find 一样只列文件；编码在第一次打开这本书时探测，并回写缓存。
        found[p] = {"title": _title(p), "size": st.st_size,
                    "mtime": int(st.st_mtime), "enc": "?"}
        if old:
            updated += 1
        else:
            added += 1
    removed = [p for p in books if p not in found]
    lib["books"] = found
    lib["scanned_at"] = int(time.time())
    save(lib)
    return {"added": added, "updated": updated, "removed": len(removed), "total": len(found)}


def entries(lib=None, pos=None):
    """给列表页用：[(title, size, path, enc, progress_pct, mtime, last)]，已排好序。"""
    lib = lib if lib is not None else load()
    pos = pos or {}
    out = []
    for p, e in (lib.get("books") or {}).items():
        try:
            size = int(e.get("size", 0))
        except (TypeError, ValueError):
            size = 0
        pct = 0
        st = rec_get(p)
        try:
            off = int(st.get("off", 0))
        except (TypeError, ValueError):
            off = 0
        if off > 0 and size > 0:
            pct = min(99, 100 * off // size)
        last = 0
        try:
            last = int(st.get("last", 0))
        except (TypeError, ValueError):
            last = 0
        out.append((e.get("title") or _title(p), size, p, e.get("enc", "?"),
                    pct, int(e.get("mtime", 0)), last))
    out.sort(key=lambda x: (-x[6], -x[5], x[0].lower()))
    return out

# ---- 每本书的阅读记录（2026-11-20：按 MP3 播放器做法，书级独立文件，不进目录 JSON）----
REC_DIR = "/mnt/UDISK/.novel_data"


def rec_path(path):
    import hashlib
    h = hashlib.md5(path.encode("utf-8")).hexdigest()[:16]
    return os.path.join(REC_DIR, h + ".json")


def rec_get(path):
    """读这本书的阅读记录（{off,size,last}）；不存在返回 {}。"""
    try:
        with open(rec_path(path), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, IOError, ValueError):
        return {}


def rec_put(path, off, size, last=None, pageno=None, pages=None,
            cols=None, per_page=None, enc=None, mtime=None, offsets=None):
    """原子写书级记录（小文件；翻页时不写，只在退出/空闲时写）。"""
    try:
        os.makedirs(REC_DIR, exist_ok=True)
        tmp = rec_path(path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            rec = {"off": int(off), "size": int(size),
                   "last": int(last if last is not None else time.time())}
            if pageno is not None:
                rec["pageno"] = int(pageno)
            if pages is not None:
                rec["pages"] = int(pages)
            if cols is not None:
                rec["cols"] = int(cols)
            if per_page is not None:
                rec["per_page"] = int(per_page)
            if enc is not None:
                rec["enc"] = str(enc)
            if mtime is not None:
                rec["mtime"] = int(mtime)
            if offsets is not None:
                rec["offsets"] = [int(x) for x in offsets]
            json.dump(rec, f)
        os.replace(tmp, rec_path(path))
        return True
    except (OSError, IOError):
        return False

# ---- 可选章节：找 `第X章` 这类行（找不到就当整本一章，不影响分页） ----
_CHAPTER_RE = None


def find_chapters(path, limit=5000):
    """扫描文件，返回 [(title, byte_offset)]；没有章节标记则返回 []。

    纯字节扫描（只在行首附近判断），10MB 的书约 0.2~0.5s；调用方可以放到空闲时段做。
    """
    global _CHAPTER_RE
    if _CHAPTER_RE is None:
        import re
        _CHAPTER_RE = re.compile(
            r"^\s*第[0-9一二三四五六七八九十百千零〇两]{1,10}[章回节卷集部篇]")
    out = []
    try:
        with open(path, "rb") as f:
            off = 0
            while len(out) < limit:
                line = f.readline()
                if not line:
                    break
                head = line[:80]
                if head[:1] in (b"\xe7", b"\xe4", b"\xe5", b"\xef", b" "):
                    try:
                        txt = head.decode("utf-8", "ignore")
                    except Exception:
                        txt = ""
                    if txt and _CHAPTER_RE.match(txt):
                        out.append((txt.strip()[:20], off))
                off += len(line)
    except (OSError, IOError):
        return []
    return out

class ChapterScan(object):
    """可选章节扫描器（时间片）：step(ms) 每次只扫几毫秒，扫完 done=True。"""

    def __init__(self, path, limit=5000):
        self.path = path
        self.limit = limit
        self.off = 0
        self.out = []
        self.done = False
        self._f = None
        self._re = None
        try:
            import re
            self._re = re.compile(r"^\s*第[0-9一二三四五六七八九十百千零〇两]{1,10}[章回节卷集部篇]")
            self._f = open(path, "rb")
        except (OSError, IOError):
            self.done = True

    def step(self, budget_ms=8):
        import time as _t
        if self.done or self._f is None:
            return True
        t0 = _t.time()
        while _t.time() - t0 < budget_ms / 1000.0 and len(self.out) < self.limit:
            line = self._f.readline()
            if not line:
                self.done = True
                try:
                    self._f.close()
                except Exception:
                    pass
                break
            head = line[:80]
            if head[:1] in (b"\xe7", b"\xe4", b"\xe5", b"\xef", b" ", b"\xe7"):
                txt = head.decode("utf-8", "ignore")
                if txt and self._re is not None and self._re.match(txt):
                    self.out.append({"t": txt.strip()[:24], "s": self.off})
            self.off += len(line)
        return self.done

    def save(self, path):
        rec = rec_get(path)
        rec["chapters"] = self.out
        try:
            import time as _t, os as _o
            rec["mtime"] = int(_o.path.getmtime(path))
            rec["size"] = _o.path.getsize(path)
            os.makedirs(REC_DIR, exist_ok=True)
            tmp = rec_path(path) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(rec, f)
            os.replace(tmp, rec_path(path))
        except (OSError, IOError):
            pass


def chapters_get(path):
    """读 .bak 里的章节缓存（用 size/mtime 校验）；没有/失效返回 None。"""
    try:
        import os as _o
        rec = rec_get(path)
        ch = rec.get("chapters")
        if ch and int(rec.get("size", -1)) == _o.path.getsize(path) \
                and int(rec.get("mtime", -1)) == int(_o.path.getmtime(path)):
            return ch
    except (OSError, TypeError, ValueError):
        pass
    return None
