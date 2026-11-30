# -*- coding: utf-8 -*-
"""MPP VO 预览进程管理：把"预览窗口矩形"同时交给 UI（挖洞）和 VO（送显）。

板上实测的层关系（tools/t3_overlay_probe.sh 的结论）
-----------------------------------------------------
    视频层:  ch[0] lyr[0] z[0]  prem[N] a[pixel 128] fmt[77] frame[0,640,320,240]
    UI 层:   ch[1] lyr[0] z[16] prem[N] a[pixel 255] fmt[0]  fb[480,800]
即 **视频层与 fb0 不在同一通道、z 值比 fb0 低**，所以视频层在 UI 之下；
而 fb0 那一层的 disp 配置是 `alpha_mode=PIXEL`（见内核 dev_fb.c），逐像素用我们
写入的第 4 字节做 alpha —— 于是 UI 只要把预览矩形写成 A=0（ui/screen.py 的
`punch()`）就"挖了个洞"，视频从洞里透出来。**不需要改内核、不需要换像素格式。**

因此"预览矩形"是唯一真源：UI 用它挖洞，VO 用它做 display_x/y/width/height。
"""
import os
import signal
import subprocess
import time

from . import mpputil

# 内嵌的 VO 配置模板（与板上 /usr/bin/mpp_samples/sample_virvi2vo.conf 一致，
# 只保留第一路；这样即使样本目录里没有 conf 也能起）
CONF_TEMPLATE = """\
########### v851s_ui 预览用（由 ui/preview.py 生成）############
[parameter]
capture_width = %(capture_w)d
capture_height = %(capture_h)d
display_x = %(x)d
display_y = %(y)d
display_width = %(w)d
display_height = %(h)d
layer_num = %(layer_num)d
isp_dev = 0
vipp_dev = 0

capture_width2 = 0
capture_height2 = 0
display_x2 = 0
display_y2 = 0
display_width2 = 0
display_height2 = 0
layer_num2 = 4
isp_dev2 = 0
vipp_dev2 = 4

capture_width3 = 0
capture_height3 = 0
display_x3 = 0
display_y3 = 0
display_width3 = 0
display_height3 = 0
layer_num3 = 5
isp_dev3 = 0
vipp_dev3 = 0

add_ui_layer = 0
ui_test_layer = 9
ui_display_width = %(w)d
ui_display_height = %(h)d

# disp_type is lcd, hdmi, cvbs
disp_type = "lcd"

# pic_format is yu12, yv12, nv21, nv12, nv21s
pic_format = nv21
frame_rate = 20
test_duration = 86400  # 预览要长期跑：样本到点会自己退出（默认 20 会 20 秒后断流）
"""

DEFAULT = {
    "mode": "none",              # none（不启预览）/ mpp（真开 VO 预览）
    "exe": "/usr/bin/mpp_samples/sample_virvi2vo_snap",
    "v4l2_exe": "/mnt/UDISK/preview2",   # ★2026-11-13 V4L2 软件预览
    "run_conf": "/tmp/v851s_vo.conf",
    "capture_w": 360,            # sensor(1920x1088) 经 ISP 缩到 360x640(NV21, stride 368)
    "capture_h": 640,
    "layer_num": 0,              # 板上的视频层 = ch[0] lyr[0]（与 fb0 的 ch[1] 不冲突）
    "clean_grace_s": 8.0,        # 起流前等残留样本进程退出的上限（D 状态要等内核超时）
    "retry": 2,                  # 重试次数（★别调大：反复起流会加速 VIN 楔死，见 ui/mpputil.py）
    "retry_gap_s": 6.0,
    "stall_s": 16.0,             # 起流这么久还没出帧 = 这次没起来；设得比样本自己的
                                 # "拿不到帧就退出"（约 14s）长一点，好让它自己优雅收尾
    "reset_vin": False,          # 重试前给 VIN 做一次软件复位（见 ui/mpputil.py 第 3 节）
                                 # ★默认关：实测能救活"没帧"，但解绑/重绑驱动有把内核
                                 #   搞坏的风险（ovl oops / VIN 半绑），只建议手动排障时开
    "reset_wait_s": 25.0,        # 复位后等 /dev/video0 回来的上限
    "log": "/tmp/v851s_vo.log",
}


def fit_rect(area, src_w, src_h, even=True):
    """把 src_w:src_h 的源**等比**放进 area=(x0,y0,x1,y1)，居中，返回 (x,y,w,h)。

    VO 硬件负责缩放，但等比才不会把人脸拉扁（sensor 抓的是 360x640 竖构图，
    屏内容区是 480x692，直接铺满会横向拉伸 ~23%）。
    """
    x0, y0, x1, y1 = area
    aw, ah = x1 - x0 + 1, y1 - y0 + 1
    k = min(float(aw) / src_w, float(ah) / src_h)
    w, h = int(src_w * k), int(src_h * k)
    if even:
        w -= w % 2
        h -= h % 2
    w, h = max(2, min(aw, w)), max(2, min(ah, h))
    return (x0 + (aw - w) // 2, y0 + (ah - h) // 2, w, h)


class Preview(object):
    """VO 预览进程。rect=(x, y, w, h)，与 UI 的洞保持同一个值。"""

    def __init__(self, rect=(0, 48, 480, 692), **kw):
        self.cfg = dict(DEFAULT)
        self.cfg.update({k: v for k, v in kw.items() if v is not None})
        self.rect = tuple(rect)
        self.proc = None
        self.msg = ""
        self.t_start = 0.0
        # ⚠️ 只在真的要起预览（mode=mpp）时才去看 VIN debugfs：
        #   mode=none（含 --safe / 纯界面）完全不碰它 —— 2.0 板实测读那个文件会让进程
        #   直接收 SIGSEGV（内核侧问题，见 ui/mpputil.py 顶部），不看就绝对安全。
        self.vin = mpputil.VinWatch() if self.cfg.get("mode") == "mpp" else None
        self.flow = False               # 是否已经确认"真的在出帧"

    # ---------- 对外 ----------
    @property
    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def set_rect(self, rect):
        """预览矩形变了（例如切分辨率）→ 重写 conf，下次启动生效。"""
        if tuple(rect) != self.rect:
            self.rect = tuple(rect)
            self._dirty = True

    @property
    def snapshot_capable(self):
        """当前预览可执行文件是否支持进程内快照（长按 ok 拍照不黑屏）。"""
        exe = os.path.basename(self.cfg.get("exe", ""))
        return exe.endswith("_snap")

    def started_ago(self):
        return (time.time() - self.t_start) if self.t_start else 0.0

    def start(self):
        if self.cfg["mode"] not in ("mpp", "v4l2"):
            self.msg = "预览未启用（%s）" % self.cfg["mode"]
            return False
        if self.cfg["mode"] == "mpp" and not os.path.exists(self.cfg["exe"]):
            # 定制带快照的 sample 不在时，回退到原版，预览功能不受影响
            orig = "/usr/bin/mpp_samples/sample_virvi2vo"
            if os.path.exists(orig):
                self.cfg["exe"] = orig
        if self.running:
            return True
        if self.cfg["mode"] == "v4l2":
            return self._start_v4l2()
        conf, err = self._write_conf()
        if conf is None:
            self.msg = err
            return False
        # 起流前清场：残留样本进程（卡 D 状态杀不掉、还占着 VIN）会让本次一路无帧
        notes = []
        mpputil.cleanup_stray_samples(grace_s=self.cfg["clean_grace_s"],
                                      log=notes.append,
                                      keep=self.proc.pid if self.proc else None)
        # 再清掉 ISP 上下文缓存：否则这次打开会加载上一次的缓存 -> 一路无帧
        # （板上实测，见 ui/mpputil.py；不清理就必须断电重来）
        mpputil.drop_isp_ctx()
        log = open(self.cfg["log"], "ab")
        log.write(("\n=== %s 起预览 rect=%s ===\n"
                   % (time.strftime("%H:%M:%S"), self.rect)).encode("utf-8"))
        for n in notes:
            log.write(("    " + n + "\n").encode("utf-8"))
        log.flush()
        try:
            self.proc = subprocess.Popen(
                [self.cfg["exe"], "-path", conf],
                cwd=os.path.dirname(self.cfg["exe"]) or ".",
                stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                start_new_session=True)
        except (OSError, IOError) as e:
            self.msg = "起不来 %s (%s)" % (self.cfg["exe"], e)
            return False
        mpputil.protect_from_oom(self.proc.pid)   # 同上：样本被 OOM 杀会占死 VIN
        self.t_start = time.time()
        if self.vin is not None:              # mode=none 时没有 VIN 监控（见 __init__ 注释）
            self.vin.reset()                  # 记录当前各 VIN 节点的计数快照
        self.flow = False
        self.msg = "预览中"
        return True

    def _start_v4l2(self):
        """★2026-11-13 新增：V4L2 + fb0 软件预览（绕开 MPP/VO）。

        新板上 MPP 路径会让 VIN 楎死、甚至踩坏内核内存
        （见 CHANGELOG 2026-11-13）；这条路径用 /mnt/UDISK/preview2
        （camera_preview.c 编译，V4L2 mplane 抓帧 + NV21→BGRA 写 fb0，
        实测 ~9 fps 稳定）。
        """
        x, y, w, h = [int(v) for v in self.rect]
        try:                       # _pb_drop: 起预览前清页缓存
            with open("/proc/sys/vm/drop_caches", "w") as _f:
                _f.write("3\n")
        except (OSError, IOError):
            pass
        log = open(self.cfg["log"], "ab")
        log.write(("\n=== %s V4L2 preview rect=%s ===\n"
                   % (time.strftime("%H:%M:%S"), self.rect)).encode("utf-8"))
        log.flush()
        exe = self.cfg.get("v4l2_exe") or "/mnt/UDISK/preview2"
        try:
            self.proc = subprocess.Popen(
                [exe, str(x), str(y), str(w), str(h)],
                cwd=os.path.dirname(exe) or ".",
                stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                start_new_session=True)
        except (OSError, IOError) as e:
            self.msg = "起不来 %s (%s)" % (exe, e)
            return False
        try:                       # _pb_drop: 与 mpp 模式一样保护不被 OOM 杀
            mpputil.protect_from_oom(self.proc.pid)
        except Exception:
            pass
        self.t_start = time.time()
        self.flow = True
        self.msg = "预览中(V4L2)"
        return True

    def poll(self, now=None):
        """样本挂了**或起流后一直不出帧** → 返回 False（供 UI 触发重试/复位）。

        为什么要看懂帧数：VIN 被占 / ISP 缓存作祟时，样本**不会退出**——它只是
        一直打 `virvi[0-0] has no frame input?`，进程还在、屏幕却永远黑着。
        只看进程存活会把"起不来"误判成"预览中"（见 ui/mpputil.py 顶部说明）。
        """
        now = time.time() if now is None else now
        if self.proc is None:
            return False
        if self.proc.poll() is not None:
            rc = self.proc.returncode
            self._reap()
            if rc in (0, -signal.SIGINT, -signal.SIGTERM):
                self.msg = "预览已停"
            else:
                why = self._why()
                self.msg = "预览进程退出(rc=%s)%s" % (rc, ("：" + why) if why else "")
            return False
        if not self.flow:
            if self.vin is None or not getattr(self.vin, "enabled", False):
                # 读不到 VIN 帧计数（默认关，见 ui/mpputil 第 4 节）→ 只能退回
                # "进程活着就算在跑"，**不再去等"确认出帧"**：那个读操作会在
                # VIN 拆流时踩坏内核指针，2026-10-29 直接把整机搞 panic 了。
                self.flow = True
                self.msg = "预览中（未监控出帧）"
            elif self.vin.poll():
                self.flow = True
                self.msg = "预览中"
            elif now - self.t_start > self.cfg["stall_s"]:
                why = self._why()
                self.stop()
                self.msg = ("起流 %.0fs 没出帧%s"
                            % (self.cfg["stall_s"], ("：" + why) if why else ""))
                return False
        return True

    def _why(self, back=1):
        """从样本日志尾部取最有信息量的一行（busybox 没有 head/tail，用 Python 读）。"""
        try:
            size = os.path.getsize(self.cfg["log"])
            with open(self.cfg["log"], "rb") as f:
                f.seek(max(0, size - 4096))
                raw = f.read()
        except (OSError, IOError):
            return ""
        lines = [x.strip() for x in raw.decode("utf-8", "replace").splitlines()
                 if x.strip()]
        if not lines:
            return ""
        s = lines[-back]
        if "] " in s:                 # 去掉 glog 的 "E0101 00:11:09.21 1162 x.c:12]" 前缀
            s = s.split("] ", 1)[1]
        return s[:56]

    def stop(self):
        """停预览（录像是同一颗 VIN，起录前必须先放掉）。

        ★这里**只 SIGINT、不 SIGKILL**：板上实测 SIGKILL 掉"正在起流/拿不到帧"的
        样本会把它留在 D 状态（不可中断睡眠）并一直占着 VIN —— 之后任何样本都是
        `no frame input`，再往后连 VIN 都会楔死，只能断电。样本收到 SIGINT 会自己
        走正常收尾（日志里 `test result: ...` + `hwd_exit`），所以宁可多等几秒。
        """
        if self.proc is None:
            return
        self._kill(signal.SIGINT)
        t0 = time.time()
        while (time.time() - t0) < 6.0:
            if self.proc.poll() is not None:
                break
            time.sleep(0.1)
        if self.proc.poll() is None:
            self.msg = "样本没响应 SIGINT（等 6s），先留着不 SIGKILL"
        else:
            self.msg = "预览已停"
        self._reap()

    def close(self):
        self.stop()

    # ---------- 内部 ----------
    def _write_conf(self):
        x, y, w, h = self.rect
        text = CONF_TEMPLATE % {
            "x": int(x), "y": int(y), "w": int(w), "h": int(h),
            "capture_w": int(self.cfg["capture_w"]),
            "capture_h": int(self.cfg["capture_h"]),
            "layer_num": int(self.cfg["layer_num"]),
        }
        path = self.cfg["run_conf"]
        try:
            with open(path, "w") as f:
                f.write(text)
        except (OSError, IOError) as e:
            return None, "写 conf 失败 %s (%s)" % (path, e)
        return path, ""

    def _kill(self, sig):
        if self.proc is None:
            return
        try:
            os.killpg(os.getpgid(self.proc.pid), sig)
        except OSError:
            try:
                self.proc.send_signal(sig)
            except OSError:
                pass

    def _reap(self):
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            p.wait(timeout=2)
        except Exception:
            pass
