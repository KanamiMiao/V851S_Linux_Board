# -*- coding: utf-8 -*-
"""空闲时后台预生成相册缩略图（提高第一次进相册的速度）。

App.tick 只在非相机/非相册、无弹窗/Toast/预览/录像的空闲时刻调用 kick()；
每批最多生成 6 张，避免长时间占 CPU。文件列表带 120s 缓存，不会每批都扫盘。
"""
import hashlib
import os
import subprocess
import threading
import time

CACHE_DIR = "/mnt/UDISK/.thumb_cache"
CELL = 104
EXTS = (".jpg", ".jpeg", ".png")

_running = False
_busy = False          # 相册/相机等前台任务期间暂停预取
_lock = threading.Lock()
_files = []
_scan_t = 0.0


def set_busy(flag):
    """前台进入相册/相机时暂停预取，避免抢 CPU 或和相册自己的缩略图生成抢缓存文件。"""
    global _busy
    _busy = bool(flag)


def _thumb_exe():
    for p in ("/usr/bin/imgthumb", "/mnt/UDISK/bin/imgthumb"):
        if os.path.exists(p):
            return p
    return ""


def _scan():
    global _files, _scan_t
    now = time.time()
    if _files and now - _scan_t < 120.0:
        return list(_files)
    try:
        from .pages_novel import LIB_DIRS, SKIP_DIRS
    except Exception:
        LIB_DIRS, SKIP_DIRS = ["/mnt/UDISK"], ()
    out = []
    seen = set()
    for base in LIB_DIRS:
        if not os.path.isdir(base):
            continue
        base_depth = base.rstrip("/").count("/")
        for root, dirs, fs in os.walk(base):
            if root.count("/") - base_depth >= 4:
                dirs[:] = []
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
            for fn in fs:
                low = fn.lower()
                if not low.endswith(EXTS):
                    continue
                full = os.path.join(root, fn)
                if full in seen:
                    continue
                seen.add(full)
                out.append(full)
                if len(out) >= 400:
                    break
            if len(out) >= 400:
                break
        if len(out) >= 400:
            break
    _files = out
    _scan_t = now
    return list(out)


def _cache_path(full):
    try:
        stt = os.stat(full)
        key = "%s|%d|%d|%d" % (full, stt.st_size, int(stt.st_mtime), CELL)
    except OSError:
        key = "%s|%d" % (full, CELL)
    return os.path.join(CACHE_DIR, hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".raw")


def kick(app, limit=6):
    """启动一次后台预生成（已有任务在跑则直接返回）。"""
    global _running
    with _lock:
        if _running:
            return
        _running = True

    def job():
        global _running
        try:
            exe = _thumb_exe()
            if not exe:
                return
            try:
                os.makedirs(CACHE_DIR, exist_ok=True)
            except OSError:
                return
            made = 0
            for full in _scan():
                if made >= limit or _busy:
                    break
                cp = _cache_path(full)
                try:
                    if os.path.getsize(cp) == CELL * CELL * 4:
                        continue
                except OSError:
                    pass
                # ★唯一临时名：相册页自己的生成线程也用 .tmp，两个进程写同一个临时文件
                # 会把缩略图写坏（现象：相册里左右翻页后某些格子变黑）。
                tmp = "%s.%d.%d.tmp" % (cp, os.getpid(), threading.get_ident())
                try:
                    rc = subprocess.call([exe, full, tmp, str(CELL)],
                                         stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, timeout=15)
                    ok = (rc == 0 and os.path.exists(tmp)
                          and os.path.getsize(tmp) == CELL * CELL * 4)
                    if ok:
                        os.replace(tmp, cp)
                        made += 1
                    else:
                        try:
                            os.unlink(tmp)
                        except OSError:
                            pass
                except Exception:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
        finally:
            with _lock:
                _running = False

    try:
        threading.Thread(target=job, daemon=True).start()
    except Exception:
        with _lock:
            _running = False
