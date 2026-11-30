# -*- coding: utf-8 -*-
"""音频：真实播放（WAV->aplay，MP3->mpg123|aplay）+ 播放队列/自动连播。

为什么单独一个模块：ui/pages.py 要用播放器，ui/app.py 的全局 tick/shutdown 也要
能停掉它；pages 已经 import app，两边互相 import 会成环 —— 所以共享状态放这里。

2026-11-21 增强：
  * 播放队列（PLAYER.set_queue）+ 自动连播/列表循环（poll_auto 由 App.tick 驱动）
  * MP3 保留原始采样率/声道（解析帧头，不再强制 44100 单声道）
  * 时长估算（WAV 精确；MP3 用比特率 + 文件大小，CBR 准确）
  * 后台播放：离开音乐页不停止，只有 stop()/长按 ok 才停
"""
import os
import subprocess
import time

PLAYABLE = (".wav", ".mp3")
KNOWN_BUT_UNPLAYABLE = (".m4a", ".flac")

# MP3 帧头表
_BR_V1_L3 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0)
_BR_V1_L2 = (0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384, 0)
_BR_V1_L1 = (0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448, 0)
_BR_V2_L3 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0)
_BR_V2_L2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0)
_BR_V2_L1 = (0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256, 0)
_SR_V1 = (44100, 48000, 32000, 0)
_SR_V2 = (22050, 24000, 16000, 0)
_SR_V25 = (11025, 12000, 8000, 0)


def shlex_quote(p):
    import shlex
    return shlex.quote(p)


def wav_info(path):
    """真读 WAV 头，返回 (rate, channels, bits, duration_s)；不是 WAV -> None。"""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[0:4] != b"RIFF" or head[8:12] != b"WAVE":
                return None
            rate = ch = bits = 0
            data = 0
            while True:
                h = f.read(8)
                if len(h) < 8:
                    break
                cid, size = h[0:4], int.from_bytes(h[4:8], "little")
                if cid == b"fmt ":
                    fmt = f.read(size)
                    if len(fmt) < 16:
                        break
                    ch = int.from_bytes(fmt[2:4], "little")
                    rate = int.from_bytes(fmt[4:8], "little")
                    bits = int.from_bytes(fmt[14:16], "little")
                elif cid == b"data":
                    data = size
                    break
                else:
                    f.seek(size + (size & 1), 1)
            if rate and ch and bits:
                bps = rate * ch * (bits // 8)
                return (rate, ch, bits, (data / float(bps)) if bps else 0.0)
    except (OSError, IOError, ValueError):
        pass
    return None


def mp3_info(path):
    """解析 MP3 帧头：返回 (rate, channels, kbps, duration_s) 或 None（CBR 估算）。"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(10)
            off = 0
            if len(head) >= 10 and head[:3] == b"ID3":
                sz = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
                off = 10 + sz
                try:
                    f.seek(off)
                except OSError:
                    return None
            buf = f.read(65536)
            i = 0
            h = None
            while i + 4 <= len(buf):
                if buf[i] == 0xFF and (buf[i + 1] & 0xE0) == 0xE0:
                    h = buf[i:i + 4]
                    break
                i += 1
            if h is None:
                return None
            ver_bits = (h[1] >> 3) & 0x3      # 3=MPEG1, 2=MPEG2, 0=MPEG2.5
            layer_bits = (h[1] >> 1) & 0x3    # 1=LayerIII
            br_idx = (h[2] >> 4) & 0xF
            sr_idx = (h[2] >> 2) & 0x3
            ch_mode = (h[3] >> 6) & 0x3
            if ver_bits == 3:
                br = _BR_V1_L3[br_idx] if layer_bits == 1 else (
                    _BR_V1_L2[br_idx] if layer_bits == 2 else _BR_V1_L1[br_idx])
                sr = _SR_V1[sr_idx]
            elif ver_bits == 2:
                br = _BR_V2_L3[br_idx] if layer_bits == 1 else (
                    _BR_V2_L2[br_idx] if layer_bits == 2 else _BR_V2_L1[br_idx])
                sr = _SR_V2[sr_idx]
            else:
                br = _BR_V2_L3[br_idx] if layer_bits == 1 else (
                    _BR_V2_L2[br_idx] if layer_bits == 2 else _BR_V2_L1[br_idx])
                sr = _SR_V25[sr_idx]
            if br <= 0 or sr <= 0:
                return None
            ch = 1 if ch_mode == 3 else 2
            audio_bytes = size - off
            try:
                f.seek(-128, 2)
                if f.read(3) == b"TAG":
                    audio_bytes -= 128
            except OSError:
                pass
            if audio_bytes <= 0:
                return None
            dur = audio_bytes * 8.0 / (br * 1000.0)
            return (sr, ch, br, dur)
    except (OSError, IOError, ValueError, IndexError):
        return None


def wav_data_offset(path):
    """WAV data 块的字节偏移（跳转播放用）；读不到返回 None。"""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[0:4] != b"RIFF" or head[8:12] != b"WAVE":
                return None
            while True:
                pos = f.tell()
                h = f.read(8)
                if len(h) < 8:
                    return None
                cid, size = h[0:4], int.from_bytes(h[4:8], "little")
                if cid == b"data":
                    return pos + 8
                f.seek(size + (size & 1), 1)
    except (OSError, IOError, ValueError):
        return None
    return None


def media_info(path):
    """统一媒体信息：(rate, channels, kbps, duration_s)；WAV/MP3，认不出 None。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".wav":
        wi = wav_info(path)
        if not wi:
            return None
        rate, ch, bits, dur = wi
        return (rate, ch, rate * ch * bits // 1000, dur)
    if ext == ".mp3":
        return mp3_info(path)
    return None


def _wait_audio_free(timeout=2.0):
    """等 ALSA 播放设备真正关闭（aplay 退出后可能还在 DRAINING）。

    实测：只用 sleep 不够（DRAINING 最长 ~0.5s），新 aplay 会报 Resource busy。
    """
    import time as _t
    path = "/proc/asound/card0/pcm0p/sub0/status"
    end = _t.time() + timeout
    while _t.time() < end:
        try:
            with open(path) as f:
                txt = f.read()
            if "state: DRAINING" not in txt and "state: RUNNING" not in txt and "state: PREPARED" not in txt:
                return True
        except (OSError, IOError):
            return True          # 没有该节点/读不到 -> 视为空闲
        _t.sleep(0.02)
    return False


MUSIC_STATE = os.environ.get("V851S_MUSIC_STATE", "/mnt/UDISK/.music_state.json")


def _state_save(path, pos):
    """记录"上次播到哪"（原子写，读坏只当没有）。"""
    try:
        import json
        d = {"path": path or "", "pos": round(float(pos or 0.0), 1)}
        tmp = MUSIC_STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, MUSIC_STATE)
    except (OSError, IOError, ValueError):
        pass


def state_load():
    """返回 {"path":..., "pos":...}；没有/读坏返回空 dict。"""
    try:
        import json
        with open(MUSIC_STATE) as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except (OSError, IOError, ValueError):
        pass
    return {}


def resume_pos(path):
    """上次这首歌唱到的位置（秒）；不匹配/太靠后/文件变了返回 0。"""
    d = state_load()
    if not path or d.get("path") != path:
        return 0.0
    try:
        pos = float(d.get("pos", 0.0))
    except (TypeError, ValueError):
        return 0.0
    try:
        info = media_info(path)
        dur = info[3] if info else 0.0
    except Exception:
        dur = 0.0
    if pos < 3.0:
        return 0.0
    if dur and pos > dur - 3.0:
        return 0.0
    return pos


# 播放模式（2026-11-27）：seq=顺序（列表循环） one=单曲循环 shuffle=随机
PLAY_MODES = ("seq", "one", "shuffle")
MODE_LABELS = {"seq": "顺序", "one": "单曲", "shuffle": "随机"}


class Player(object):
    """播放器（单例 PLAYER）：队列 + 自动连播 + 暂停/继续 + 后台播放。"""

    def __init__(self):
        self.proc = None
        self.path = None
        self.msg = ""
        self.dur = 0.0
        self.info = None
        self.t0 = 0.0
        self.paused = False
        self._pause_at = 0.0
        self.queue = []
        self.qidx = -1
        self.loop = True
        self.auto_next = True
        self.mode = "seq"          # 播放模式：seq/one/shuffle
        self._user_stopped = False

    # ---------- 状态 ----------
    @property
    def playing(self):
        return self.proc is not None and self.proc.poll() is None

    def can_play(self, path):
        ext = os.path.splitext(path)[1].lower()
        if ext in PLAYABLE:
            return True, ""
        if ext in KNOWN_BUT_UNPLAYABLE:
            return False, "板上没有 %s 解码器" % ext.lstrip(".")
        return False, "不支持的格式 %s" % ext

    def duration(self, path):
        info = media_info(path)
        return info[3] if info else 0.0

    # ---------- 队列 ----------
    def set_mode(self, mode):
        """设置播放模式（seq/one/shuffle），非法值忽略。"""
        if mode in PLAY_MODES:
            self.mode = mode
            return True
        return False

    def set_queue(self, paths, idx=-1):
        self.queue = list(paths or [])
        self.qidx = idx if 0 <= idx < len(self.queue) else -1

    def play_index(self, i, start=0.0):
        if not self.queue:
            return False
        i = max(0, min(len(self.queue) - 1, int(i)))
        self.qidx = i
        return self.play(self.queue[i], start=start)

    def next(self, auto=False):
        if not self.queue:
            return False
        if self.qidx < 0:
            return self.play_index(0)
        if self.mode == "shuffle" and len(self.queue) > 1:
            import random
            ni = self.qidx
            while ni == self.qidx:
                ni = random.randrange(len(self.queue))
            return self.play_index(ni)
        ni = self.qidx + 1
        if ni >= len(self.queue):
            if not self.loop:
                return False
            ni = 0
        return self.play_index(ni)

    def prev(self):
        if not self.queue:
            return False
        if self.qidx <= 0:
            return self.play_index(0)
        return self.play_index(self.qidx - 1)

    # ---------- 播放 ----------
    def _build(self, path, start=0.0):
        ext = os.path.splitext(path)[1].lower()
        info = media_info(path)
        start = max(0.0, float(start or 0.0))
        if ext == ".mp3":
            dec = "/usr/bin/mpg123" if os.path.exists("/usr/bin/mpg123") else "/mnt/UDISK/bin/mpg123"
            rate, ch = (info[0], info[1]) if info else (44100, 2)
            if start <= 0.5:
                cmd = ("%s -q -s %s | /usr/bin/aplay -q -f S16_LE -r %d -c %d"
                       % (dec, shlex_quote(path), rate, ch))
            else:
                bps = (info[2] * 1000 // 8) if info else 16000   # 字节/秒（CBR 估算）
                off = 1 + int(start * bps)
                cmd = ("tail -c +%d %s | %s -q -s - | /usr/bin/aplay -q -f S16_LE -r %d -c %d"
                       % (off, shlex_quote(path), dec, rate, ch))
            return cmd, info
        if start > 0.5 and info:
            wav_off = wav_data_offset(path)
            if wav_off is not None:
                rate, ch, bits = info[0], info[1], 16
                skip = wav_off + int(start * rate * ch * (bits // 8)) + 1
                cmd = ("tail -c +%d %s | /usr/bin/aplay -q -t raw -f S16_LE -r %d -c %d"
                       % (skip, shlex_quote(path), rate, ch))
                return cmd, info
        return None, info

    def play(self, path, start=0.0):
        ok, why = self.can_play(path)
        if not ok:
            self.msg = why
            return False
        self.stop(keep_queue=True)
        _wait_audio_free(2.0)   # 等 ALSA 真正释放（DRAINING 期间重开会 "Resource busy"）
        self._user_stopped = False
        cmd, info = self._build(path, start)
        self.info = info
        self.dur = info[3] if info else 0.0
        self._seek_base = max(0.0, float(start or 0.0))
        try:
            if cmd:
                self.proc = subprocess.Popen(cmd, shell=True, start_new_session=True,
                                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            else:
                self.proc = subprocess.Popen(["aplay", "-q", path], start_new_session=True,
                                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as e:
            self.proc = None
            self.msg = "起不来：%s（板上没有 aplay？）" % e
            return False
        self.path = path
        self.t0 = time.time()
        self.paused = False
        self.msg = ""
        _state_save(path, self._seek_base)
        return True

    def pause(self):
        if not self.playing or self.paused:
            return False
        try:
            import signal
            os.killpg(os.getpgid(self.proc.pid), signal.SIGSTOP)
            self.paused = True
            self._pause_at = time.time()
            _state_save(self.path, self.elapsed())
            return True
        except Exception:
            return False

    def resume(self):
        if not self.playing or not self.paused:
            return False
        try:
            import signal
            os.killpg(os.getpgid(self.proc.pid), signal.SIGCONT)
            self.paused = False
            self.t0 += time.time() - getattr(self, "_pause_at", time.time())
            _state_save(self.path, self.elapsed())
            return True
        except Exception:
            return False

    def elapsed(self):
        base = getattr(self, "_seek_base", 0.0)
        if self.paused:
            return base + (getattr(self, "_pause_at", time.time()) - self.t0)
        return base + ((time.time() - self.t0) if self.playing else 0.0)

    def seek(self, delta):
        """相对跳转 delta 秒（重新起播到目标位置；暂停状态会保持暂停）。"""
        if not (self.playing or self.proc) or not self.path:
            return False
        pos = self.elapsed() + float(delta)
        if pos < 0:
            pos = 0.0
        if self.dur and pos > self.dur - 1.0:
            pos = max(0.0, self.dur - 1.0)
        path = self.path
        was_paused = bool(self.paused)
        if not self.play(path, start=pos):
            return False
        if was_paused:
            self.pause()
        _state_save(path, self.elapsed())
        return True

    def stop(self, keep_queue=False):
        _save_path = self.path
        try:
            _save_pos = self.elapsed()
        except Exception:
            _save_pos = 0.0
        if self.proc is not None:
            self._user_stopped = True
            try:
                import signal
                try:
                    self.proc.wait(timeout=0.0)
                except Exception:
                    pass
                # 先 SIGCONT：暂停中的子进程被 SIGSTOP 停着，先恢复再杀更干净
                if getattr(self, "paused", False):
                    try:
                        os.killpg(os.getpgid(self.proc.pid), signal.SIGCONT)
                    except Exception:
                        pass
                try:
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)  # 立刻释放 ALSA
                except Exception:
                    pass
                try:
                    self.proc.wait(timeout=1.0)
                except Exception:
                    pass
            except Exception:
                pass
        self.proc = None
        self.path = None
        self.paused = False
        if _save_path:
            _state_save(_save_path, _save_pos)
        if not keep_queue:
            self.queue = []
            self.qidx = -1
        return True

    def cleanup(self):
        self.stop()

    # ---------- 结束检测/自动连播 ----------
    def poll(self):
        """进程结束就收尾；返回 rc（还没结束返回 None）。"""
        if self.proc is None:
            return None
        if self.proc.poll() is None:
            return None
        rc = self.proc.returncode
        err = b""
        try:
            err = self.proc.stderr.read() or b""
        except Exception:
            pass
        self.proc = None
        self.path = None
        if rc != 0 and not self._user_stopped:
            tail = err.decode("utf-8", "ignore").strip().splitlines()
            self.msg = "播放失败 rc=%d %s" % (rc, tail[-1][:40] if tail else "")
        else:
            self.msg = "播完了"
        return rc

    def poll_auto(self):
        """App.tick 全局调用：自然播完 -> 自动下一首。返回 'auto-next'/'ended'/None。"""
        if self.playing and not self.paused:
            _now = time.time()
            if _now - getattr(self, "_state_t", 0.0) > 5.0:
                self._state_t = _now
                _state_save(self.path, self.elapsed())
        rc = self.poll()
        if rc is None:
            return None
        if self._user_stopped:
            self._user_stopped = False
            return "ended"
        # 只有"正常播完"(rc==0)才自动下一首；出错不连播（避免坏文件无限重试）
        if rc == 0 and self.auto_next and self.queue and self.qidx >= 0:
            if self.mode == "one":
                if self.play_index(self.qidx):      # 单曲循环：原地重放
                    return "auto-next"
            elif self.next(auto=True):              # 顺序/随机
                return "auto-next"
        return "ended"


PLAYER = Player()


def stop_all():
    """App.shutdown()/收尾用：停掉播放并清空队列，别留孤儿进程。"""
    try:
        PLAYER.cleanup()
    except Exception:
        pass
