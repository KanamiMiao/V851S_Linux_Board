# -*- coding: utf-8 -*-
"""小说相关：列表页 / 阅读页 / 正文按页索引的辅助（从 ui/pages.py 拆出来的）。

为什么单独一个文件：pages.py 一度有 1800+ 行，我用"按区间切代码"删旧浮层时
把夹在中间的 apply_cfg/save_cfg/load_cfg 一起删掉了（NameError，靠 selftest 才发现）。
拆开之后每块都能单独读、单独改，降低这类自伤的概率。

对外接口保持不变：ui/pages.py 会 `from .pages_novel import *` 式地把这些名字再导出，
所以 `P.NovelPage` / `P.Book` / `P.text_cols` 这些老引用和测试一行都不用改。
"""
import os
import time

from . import audio
from . import colors as C
from . import draw as D
from . import fontft
from .app import Page
from . import novel_lib
from .book import Book
from .widgets import CONTENT_Y0, CONTENT_Y1, H, W
from .screen import Surface


LIB_DIRS = [d for d in os.environ.get(
    "V851S_LIB_DIRS", "/mnt/UDISK").split(":") if d]
# 不扫这些子目录：v851s_ui/gui 是我们自己的程序（里面的 .txt 是文档/日志，不是用户的媒体）
SKIP_DIRS = ("v851s_ui", "gui", ".git", "lost+found")

LINE_H = 22          # 阅读页行高（16px 字 + 间距）
COL_W = 8            # 一个"半宽"：ASCII 按 1 算，汉字按 2 算（16px 汉字正好 16px 宽）
MARGIN = 20


# 阅读进度文件（哪本书读到第几行）。用原子替换写，别把文件写坏。
NOVEL_STATE = os.environ.get("V851S_NOVEL_STATE", "/mnt/UDISK/.novel_pos.json")


def _mem_available_kb():
    """可用内存（MemAvailable，KB）；读不到返回 0。"""
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1])
    except (OSError, IOError, ValueError, IndexError):
        pass
    return 0


def _pos_load():
    try:
        import json
        with open(NOVEL_STATE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _pos_save(name, top, total):
    try:
        import json
        d = _pos_load()
        # 存的是**字节偏移**（不是行号/页码）：换字号、改分页后依然能对上位置
        d[name] = {"off": int(top), "total": int(total)}
        tmp = NOVEL_STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, NOVEL_STATE)
        return True
    except Exception:
        return False


# 行距档位（2026-11-27 用户要求）：额外像素加在字高之外
LH_EXTRA = {"0": 4, "1": 6, "2": 10}      # 紧凑 / 标准 / 宽松
LH_LABEL = {"0": "紧凑", "1": "标准", "2": "宽松"}


def line_step(size=16, lh="1"):
    """阅读页行高 = 字高 + 档位行距。"""
    return size + LH_EXTRA.get(str(lh), 6)


# 阅读主题（2026-11-27）：只影响正文区，状态栏/提示栏保持统一深色。
# 值 = (名字, 背景, 正文色, 次要文字色, 分隔线色)，颜色格式同 colors.py（0xAARRGGBB）
NOVEL_THEMES = {
    "0": ("深色", C.BG, C.TEXT, C.TEXT_DIM, C.LINE),
    "1": ("米白", 0xFFF4EBDC, 0xFF2B2418, 0xFF77684E, 0xFFD9C9AC),
    "2": ("护眼", 0xFFDCE8C8, 0xFF26301C, 0xFF5F7048, 0xFFBFD0A8),
}


def novel_theme(app):
    """读设置里的阅读主题（0=深色 1=米白 2=护眼）。"""
    try:
        v = str(app.cfg.get("novel_theme", "0"))
    except Exception:
        v = "0"
    return v if v in NOVEL_THEMES else "0"


def novel_lh(app):
    """读设置里的行距档位（0/1/2，默认 1=标准）。"""
    try:
        v = str(app.cfg.get("novel_lh", "1"))
    except Exception:
        v = "1"
    return v if v in LH_EXTRA else "1"


def book_per_page(size=16, lh="1"):
    """每页几行（阅读页的算式；book.py 建索引时用同一个值，写进 .bak 供校验）。"""
    return max(1, (CONTENT_Y1 - CONTENT_Y0 - 34) // line_step(size, lh))


def book_readable(path, max_bytes=64 * 1024 * 1024):   # 2026-11-20: 增量分页不占内存，上限 64MB
    """这本书能不能读（大小/编码）——**不整本读进内存**，只试探前 64KB。"""
    try:
        if os.path.getsize(path) > max_bytes:
            return False
        with open(path, "rb") as f:
            head = f.read(65536)
    except (OSError, IOError):
        return False
    if not head:
        return False
    for enc in ("utf-8", "gb18030", "utf-16"):
        try:
            head.decode(enc)
            return True
        except UnicodeDecodeError as e:
            if e.start < len(head) - 4:      # 断在多字节中间不算失败
                continue
            return True
        except (OSError, IOError):
            return False
    return False


def text_cols(size=16):
    """一行画得下几个"半角"（汉字占 2）：字号越大越少。COL_W 是 16px 字号的半角宽。"""
    half = max(4, size // 2)
    return max(6, (W - 2 * MARGIN) // half)


def wrap_columns(text, cols):
    """按**显示宽度**折行（汉字算 2 列）。返回行列表。纯函数，主机可测。"""
    out = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line:
            out.append("")
            continue
        # 快路径 1：整行放得下就不必逐字算（小说里绝大多数行都是这种，
        # 2.6MB 的书有 6 万行、逐字算要几百万次 Python 迭代，太慢）。
        # 快路径 2：纯 ASCII 行按列数切。
        # 用 encode('ascii') 试探（C 层、很快）而不是 str.isascii() ——
        # 后者是 Py3.7+ 才有的，host 上还是 3.6（踩过：AttributeError）。
        try:
            line.encode("ascii")
            pure_ascii = True
        except UnicodeEncodeError:
            pure_ascii = False
        if pure_ascii:
            if len(line) <= cols:
                out.append(line)
            else:
                out.extend(line[i:i + cols] for i in range(0, len(line), cols))
            continue
        if len(line) * 2 <= cols:               # 快路径 1：全角上界都放得下 -> 直接收
            out.append(line)
            continue
        cur, width = "", 0
        for ch in line:
            cw = 1 if ord(ch) < 0x2000 else 2
            if width + cw > cols:
                out.append(cur)
                cur, width = ch, cw
            else:
                cur += ch
                width += cw
        out.append(cur)
    return out


def load_book(path, max_bytes=8 * 1024 * 1024):
    """读文本：UTF-8 优先，失败退 GB18030（中文小说常见的编码）。返回 (text, err)。"""
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, str(e)
    if size > max_bytes:
        def _h(n):
            return ("%.1fMB" % (n / 1048576.0)) if n >= 1048576 else ("%.0fKB" % (n / 1024.0))
        return None, "文件太大（%s > %s）" % (_h(size), _h(max_bytes))
    for enc in ("utf-8", "gb18030", "utf-16"):
        try:
            with open(path, encoding=enc) as f:
                return f.read(), ""
        except UnicodeDecodeError:
            continue
        except (OSError, IOError) as e:
            return None, str(e)
    return None, "编码认不出（试过 utf-8/gb18030/utf-16）"


def novel_size(app):
    """小说正文字号：设置里选的，超出能力就回退 16（点阵只有 16/24）。"""
    try:
        size = int(app.cfg.get("novel_size", 16))
    except (TypeError, ValueError):
        size = 16
    try:
        from . import fontft
        if fontft.active_module(size) is None:
            return 16
    except Exception:
        return 16
    return size



class _FileListPage(Page):
    """小说/音乐的一级列表：列**真实文件**（找不到就说找不到，绝不编造）。"""
    title = "文件"
    EXTS = ()
    EMPTY_HINT = ""

    def __init__(self, app):
        Page.__init__(self, app)
        self.items = self._scan()
        self.focus = 0

    def enter(self):
        # 页面实例缓存后，每次进入/返回都刷新文件列表（新放进去的书/歌能出现）
        try:
            self.items = self._scan()
            n = len(self.items)
            self.focus = min(self.focus, max(0, n - 1)) if n else 0
        except Exception:
            pass
        try:
            self.app.damage = None
        except Exception:
            pass

    _SKIP2 = {"overlay", "gui", "fonts", "__pycache__", "lost+found", ".Trash-1000"}

    def _scan(self):
        out, seen = [], set()
        for base in LIB_DIRS:
            if not os.path.isdir(base):
                continue
            base_depth = base.rstrip("/").count("/")
            for root, dirs, files in os.walk(base):
                if root.count("/") - base_depth >= 4:
                    dirs[:] = []
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS and d not in self._SKIP2
                           and not d.startswith(".")]
                for fn in sorted(files):
                    if not fn.lower().endswith(self.EXTS):
                        continue
                    full = os.path.join(root, fn)
                    if full in seen:
                        continue
                    seen.add(full)
                    try:
                        out.append((fn, os.path.getsize(full), full))
                    except OSError:
                        pass
        out.sort(key=lambda x: x[0].lower())
        return out[:200]

    def _row_text(self, item):
        """右侧那列：子类给"真值"（大小/时长）。"""
        return "%.0f KB" % (item[1] / 1024.0)

    def _progress_text(self, name):
        """读到哪儿了（仅小说页用；没有记录就返回空串，不编造）。"""
        return ""

    def hints(self):
        return {"back": ("返回", True), "ok": ("打开", bool(self.items)),
                "up": ("上移", self.focus > 0),
                "down": ("下移", self.focus < len(self.items) - 1),
                "left": ("—", False), "right": ("—", False)}

    def key(self, ev):
        app = self.app
        if ev.action == "click" and ev.key == "back":
            if not self._leave_extra():
                app.pop()
            return True
        if ev.action in ("press", "repeat") and ev.key in ("up", "down"):
            d = -1 if ev.key == "up" else 1
            self.focus = max(0, min(len(self.items) - 1, self.focus + d))
            app.damage = None
            return True
        if ev.action == "click" and ev.key == "ok" and self.items:
            self._open(self.items[self.focus])
            return True
        return False

    def _open(self, item):
        pass

    def _leave_extra(self):
        """True = 这次 back 被本页用掉了（例如正在放音，先停再退）。"""
        return False

    def draw(self, scr):
        y = CONTENT_Y0 + 16
        if not self.items:
            D.text(scr, 20, y, 16, "未找到", C.TEXT_OFF)
            D.text(scr, 20, y + 30, 16, "扫过：%s" % " ".join(LIB_DIRS)[:44], C.TEXT_DIM)
            D.text(scr, 20, y + 60, 16, self.EMPTY_HINT, C.TEXT_DIM)
            return
        for i, item in enumerate(self.items[:12]):
            focused = (i == self.focus)
            bg = C.FOCUS if focused else C.BG
            scr.rect(12, y - 4, W - 13, y + 32, bg)
            D.text(scr, 20, y, 18, item[0][:18], C.TEXT if focused else C.TEXT_DIM, bg)
            D.text(scr, W - 150, y, 18, self._row_text(item)[:14], C.TEXT_OFF, bg)
            y += 40
        D.text(scr, 20, CONTENT_Y1 - 28, 16, "共 %d 个" % len(self.items), C.TEXT_OFF)


class NovelPage(_FileListPage):
    """小说：列出真实 .txt，ok 打开进阅读页（折行按显示宽度算，汉字算 2 列）。

    读到哪儿会存在 NOVEL_STATE（默认 /mnt/UDISK/.novel_pos.json），下次打开接着看。
    """
    title = "小说"
    EXTS = (".txt",)

    def _row_text(self, item):
        name, size, _full = item
        st = _pos_load().get(name) or {}
        try:
            off = int(st.get("off", 0))
        except (TypeError, ValueError):
            off = 0
        if off > 0 and size > 0:
            return "%d%% %dk" % (min(99, 100 * off // size), size // 1024)
        return "%dk" % (size // 1024)
    EMPTY_HINT = "提示：把 .txt 放到 /mnt/UDISK/books 下"

    def _open(self, item):
        name, _size, full = item
        if not book_readable(full):
            self.app.toast("打不开：文件读不了或编码认不出", warning=True)
            return
        size = novel_size(self.app)
        lh = novel_lh(self.app)
        cols = text_cols(size)
        per_page = book_per_page(size, lh)
        t0 = time.time()
        # 首次打开要扫一遍建索引（几兆的书 1-2 秒）：先画一帧提示，别让人以为卡死
        self.app.toast("正在建立阅读索引…")
        try:
            self.app.draw()
            self.app.flush()
        except Exception:
            pass
        book = Book(full, cols, per_page)
        book.load_cached_only()
        why = getattr(book, "why", "")                 # 优先读 <书>.bak，不匹配才重建
        ms = (time.time() - t0) * 1000.0
        page = BookPage(self.app, name, book, size=size)
        saved = _pos_load().get(name) or {}
        try:
            off = int(saved.get("off", -1))      # 记的是**字节偏移**（换字号也能对上）
        except (TypeError, ValueError):
            off = -1
        if off > 0:
            page.page = book.page_of_offset(off)
        self.app.toast("%s（%d 页，%.0f ms）" % (why, book.page_count, ms))
        self.app.push(page)


class BookPage(Page):
    """阅读页：上下左右都**翻页**，ok=回开头，back=回列表。

    正文来自 ui/book.py 的 Book —— **按页读**，内存里只留当前页 + <书>.bak 的页码表，
    所以几兆的书也能秒开（用户要求：别把整本吃进内存）。
    """
    title = "阅读"
    animated = True          # 需要 tick：空闲时预热相邻页的字形（翻页才跟手）

    def __init__(self, app, name, book, size=16):
        Page.__init__(self, app)
        self.name = name
        self.book = book
        self.size = size
        self._lcache = {}          # 2026-11-20: 页文本缓存（最多 8 页）
        self._last_key = 0.0
        self._chapters = novel_lib.chapters_get(book.path)
        self._chscan = None
        self.lh = novel_lh(app)
        self.step = line_step(size, self.lh)
        self.theme = novel_theme(app)
        _tname, self.bg, self.fg, self.dim, self.line_c = NOVEL_THEMES[self.theme]
        self._pre_job = None      # 预渲染分片任务（按行分片，避免空闲时卡 0.6s）
        self.page = 0
        self._pre = None          # 下一页预渲染缓存：{"pg","total","surf"}

    @property
    def pages(self):
        return self.book.page_count

    def hints(self):
        return {"back": ("回列表", True), "ok": ("回开头", True),
                "up": ("上一页", True), "down": ("下一页", True),
                "left": ("上一页", True), "right": ("下一页", True)}

    def _save_maybe(self):
        import time as _t
        _now = _t.time()
        if _now - getattr(self, "_save_t", 0.0) < 2.0:
            return
        self._save_t = _now
        self._save()

    def _save(self):
        try:
            total = self.book.pages[-1]
            import os as _os
            if total < _os.path.getsize(self.book.path):
                total = _os.path.getsize(self.book.path)
        except (IndexError, AttributeError):
            return
        _pos_save(self.name, self.book.offset_of_page(self.page), total)

    def key(self, ev):
        self._last_key = time.time()
        # 2026-11-20: 翻页只用左右；up/ok = 目录；down = 回开头
        if ev.action == "long" and ev.key == "ok":
            self._open_toc()
            return True
        if ev.action == "click" and ev.key == "back":
            self._save()
            self.app.pop()
            return True
        if ev.action == "click" and ev.key in ("up", "ok"):
            self._open_toc()
            return True
        step = None
        if ev.action in ("press", "repeat") and ev.key in ("left", "right"):
            step = -1 if ev.key == "left" else 1
        if ev.action == "click" and ev.key == "down":
            step = -self.page                 # 回开头
        if step is None:
            return False
        page = max(0, min(self.pages - 1, self.page + step))
        if page != self.page:
            self.page = page
            try:                     # 预读下一页文本（小成本，翻过去就不用等）
                if page + 1 < self.pages and (page + 1) not in self._lcache:
                    self._lcache[page + 1] = self.book.page_lines(page + 1)
            except Exception:
                pass
            self.app.damage = None
            self._save_maybe()
        return True

    def _open_toc(self):
        if self._chapters:
            self.app.push(BookChapterPage(self.app, self))
            return
        if self._chscan is not None:
            return
        self._chscan = novel_lib.ChapterScan(self.book.path)
        self.app.toast("正在扫描目录…")

    def trim_memory(self):
        """内存紧张时丢缓存（预渲染页/字形预热/页文本缓存只留当前页）。"""
        self._pre = None
        self._pre_job = None
        self._warm = None
        cur = self.page
        keep = {}
        if cur in self._lcache:
            keep[cur] = self._lcache[cur]
        self._lcache = keep

    def leave(self):
        self._save()
        self._pre = None      # 释放离屏页缓存（约 1.3MB）
        self._pre_job = None

    def tick(self, now):
        # 目录扫描（长按 ok 触发后时间片进行）
        if self._chscan is not None:
            if self._chscan.step(8):
                self._chscan.save(self.book.path)
                self._chapters = self._chscan.out
                self._chscan = None
                self.app.push(BookChapterPage(self.app, self))
            self.app.damage = None
            return
        # 2026-11-20: 时间片增量分页（每轮最多 6ms），总页数边看边涨、不卡 UI
        if not getattr(self.book, "built", True) and (now - getattr(self, "_last_key", 0.0)) > 1.0:
            _done = self.book.build_step(4)
            _pc = getattr(self, "_pc", 0)
            if _done or self.book.page_count != _pc:
                self._pc = self.book.page_count
                self.app.damage = None
            if not _done:
                return
        if now - getattr(self, "_last_key", 0.0) < 0.6:
            return                  # 刚按键：让翻页优先
        if now - getattr(self, "_pt", 0.0) < 0.05:
            return
        self._pt = now
        if not self._tick_warm(now):
            self._tick_prerender(now)

    def _tick_warm(self, now):
        """空闲时小批量预热"下一页/上一页"的字形（返回 True = 本轮还在预热）。"""
        try:
            from . import fontft
        except Exception:
            return False
        w = getattr(self, "_warm", None)
        nxt = self.page + 1
        if w is None or w.get("pg") != nxt:
            if nxt >= self.pages:
                return False
            text = "".join(self._lines_of(nxt))
            w = {"pg": nxt, "chars": [c for c in dict.fromkeys(text) if ord(c) >= 0x20], "i": 0}
            self._warm = w
        if w["i"] >= len(w["chars"]):
            return False
        import time as _t
        t0 = _t.time()
        try:
            mod = fontft.active_module(self.size)
        except Exception:
            return False
        # 2026-11-27: 预算 3ms->10ms。板上单字渲染 ~2.4ms，3ms/轮意味着 ~4-6 秒
        # 才能热好一页；提到 10ms 后约 1.5-2 秒，空闲时多花点 CPU 换翻页跟手。
        while w["i"] < len(w["chars"]) and _t.time() - t0 < 0.030:
            try:
                mod.render(w["chars"][w["i"]], 0)
            except Exception:
                pass
            w["i"] += 1
        return w["i"] < len(w["chars"])

    def _tick_prerender(self, now):
        """空闲且内存允许时，把下一页渲染到离屏位图；翻页时直接 memcpy。

        2026-11-27：改成**按行分片**（每次最多 ~15ms）。之前整页一次画 0.6s，
        空闲时用户一按键会感觉 GUI 顿一下；分片后每帧只多花十几毫秒，体感无感。
        内存代价约 1.3MB，MemAvailable < 9MB 时跳过（64MB 板子别的后端也要内存）。
        """
        nxt = self.page + 1
        pre = self._pre
        if (pre is not None and pre.get("pg") == nxt
                and pre.get("total") == self.pages
                and pre.get("theme") == self.theme):
            return
        if nxt >= self.pages:
            self._pre = None
            self._pre_job = None
            return
        job = self._pre_job
        if job is not None and (job.get("pg") != nxt or job.get("total") != self.pages
                                or job.get("theme") != self.theme):
            self._pre_job = None          # 页码/分页数/主题变了，丢掉进行中的任务
            job = None
        if job is None:
            if _mem_available_kb() < 9000:
                return
            try:
                from .screen import Surface
                h = CONTENT_Y1 - CONTENT_Y0 + 1
                surf = Surface(W, h)
                self._paint_header(surf, nxt, -CONTENT_Y0)
                job = {"pg": nxt, "total": self.pages, "theme": self.theme,
                       "surf": surf, "lines": self._lines_of(nxt),
                       "idx": 0, "y": self.size + 16}
                self._pre_job = job
            except MemoryError:
                self._pre_job = None
                return
            except Exception:
                self._pre_job = None
                return
        try:
            idx, y, full = self._paint_lines(job["surf"], job["lines"], -CONTENT_Y0,
                                             job["idx"], job["y"], budget=0.015)
            job["idx"], job["y"] = idx, y
            if full:
                self._pre = {"pg": nxt, "total": self.pages,
                             "theme": self.theme, "surf": job["surf"]}
                self._pre_job = None
        except Exception:
            self._pre_job = None

    def _lines_of(self, pg):
        if pg in self._lcache:
            return self._lcache[pg]
        try:
            lines = self.book.page_lines(pg)
        except Exception:
            return []
        self._lcache[pg] = lines
        if len(self._lcache) > 8:
            self._lcache.pop(next(iter(self._lcache)))
        return lines

    def _lines(self):
        pg = self.page
        if pg in self._lcache:
            return self._lcache[pg]
        lines = self.book.page_lines(pg)
        self._lcache[pg] = lines
        if len(self._lcache) > 8:
            self._lcache.pop(next(iter(self._lcache)))
        return lines

    def _body_fill(self, tgt, oy):
        """把正文区刷成主题底色。

        ★必须**所有主题都填**（2026-11-27 修）：离屏位图初始是 0x00000000，深色主题
        如果不填，贴图会把正文区刷成纯黑（C.BG 是 0xFF101018），和直接绘制不一致。
        """
        tgt.rect(0, oy + CONTENT_Y0, W - 1, oy + CONTENT_Y1, self.bg)

    def _paint_header(self, tgt, pg, oy):
        """页眉：书名 + 第 N/M 页 + 分隔线（正文按主题配色）。"""
        self._body_fill(tgt, oy)
        sz = self.size
        y = oy + CONTENT_Y0 + 8
        D.text(tgt, MARGIN, y, sz, self.name[:20], self.fg, self.bg)
        D.text(tgt, W - 170, y, sz,
               "第 %d/%d 页" % (pg + 1, self.pages), self.dim, self.bg)
        y += sz + 8
        tgt.hline(MARGIN, W - 1 - MARGIN, y - 6, self.line_c)

    def _paint_lines(self, tgt, lines, oy, idx, y, budget=None):
        """从第 idx 行开始画正文；budget>0 时按时间分片返回（供空闲预渲染用）。

        返回 (下一个 idx, 下一个 y, 是否已画完)：画完 = 所有行画完 **或** 剩下的行
        已经放不下（和整页绘制时的 break 同一判断）。
        """
        sz = self.size
        t0 = time.time()
        n = len(lines)
        while idx < n:
            if y + sz > oy + CONTENT_Y1 - 4:   # 不要画到底部提示栏/状态区下面
                return idx, y, True
            # ★传 bg：走 draw 的"整行一次拼"快路径（透明分支慢得多，见 draw.glyph 的注释）
            D.text(tgt, MARGIN, y, sz, lines[idx], self.fg, self.bg)
            idx += 1
            y += self.step
            if budget is not None and (time.time() - t0) >= budget:
                break
        return idx, y, idx >= n

    def _paint_body(self, tgt, lines, pg, oy=0):
        """把一页正文画到目标画布（Screen 或离屏 Surface）。

        oy：坐标偏移。屏幕绘制传 0（用绝对坐标）；离屏 Surface 传 -CONTENT_Y0
        （Surface 只有内容区高度，坐标从 0 开始）。
        """
        self._paint_header(tgt, pg, oy)
        y = oy + CONTENT_Y0 + 8 + self.size + 8
        self._paint_lines(tgt, lines, oy, 0, y, budget=None)

    def draw(self, scr):
        pre = self._pre
        if (pre is not None and pre.get("pg") == self.page
                and pre.get("total") == self.pages
                and pre.get("theme") == self.theme):
            # 贴预渲染好的下一页/上一页（memcpy，翻页秒出）
            scr.blit_surface(pre["surf"], 0, CONTENT_Y0)
        else:
            self._paint_body(scr, self._lines(), self.page, 0)
        # 2026-11-20: 去掉重复的"第 N/M 页"（顶部已有），底部只在分页未完成时提示状态
        if not getattr(self.book, "built", True):
            D.text(scr, MARGIN, CONTENT_Y1 - 26, 16, "正在分页…", C.TEXT_OFF, C.BG)

class BookChapterPage(Page):
    """目录页：列出章节，ok 跳转（无章节标记时提示只能按页看）。"""
    title = "目录"

    def __init__(self, app, reader):
        Page.__init__(self, app)
        self.reader = reader
        self.items = list(reader._chapters or [])
        self.focus = 0

    def hints(self):
        return {"back": ("返回", True), "ok": ("跳转", bool(self.items)),
                "up": ("上移", self.focus > 0),
                "down": ("下移", self.focus < len(self.items) - 1),
                "left": ("—", False), "right": ("—", False)}

    def key(self, ev):
        if ev.action == "click" and ev.key == "back":
            self.app.pop(); return True
        if ev.action in ("press", "repeat") and ev.key in ("up", "down"):
            d = -1 if ev.key == "up" else 1
            self.focus = max(0, min(len(self.items) - 1, self.focus + d))
            self.app.damage = None
            return True
        if ev.action == "click" and ev.key == "ok" and self.items:
            off = int(self.items[self.focus].get("s", 0))
            try:
                self.reader.page = self.reader.book.page_of_offset(off)
                self.reader._save()
            except Exception:
                pass
            self.app.pop()
            self.app.damage = None
            return True
        return False

    def draw(self, scr):
        y = CONTENT_Y0 + 16
        if not self.items:
            D.text(scr, MARGIN, y, 16, "本书无章节标记，只能按页阅读", C.TEXT_OFF, C.BG)
            return
        rows = max(6, (CONTENT_Y1 - (CONTENT_Y0 + 16) - 24) // 40)
        start = max(0, self.focus - (rows - 1))
        for i, item in enumerate(self.items[start:start + rows]):
            focused = (start + i == self.focus)
            bg = C.FOCUS if focused else C.BG
            scr.rect(12, y - 4, W - 13, y + 32, bg)
            D.text(scr, 20, y, 18, item.get("t", "")[:20], C.TEXT if focused else C.TEXT_DIM, bg)
            y += 40
        D.text(scr, 20, CONTENT_Y1 - 28, 16, "共 %d 章" % len(self.items), C.TEXT_OFF)
