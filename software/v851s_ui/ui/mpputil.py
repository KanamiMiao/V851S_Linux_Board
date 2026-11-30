# -*- coding: utf-8 -*-
"""MPP/VIN 小工具（录像与预览共用）。

1. `drop_isp_ctx()` —— 起流前删掉 ISP 的"上下文缓存"。
   板上实测（2026-09-18）：ISP 在关闭时会把上下文写到
       /mnt/extsd/isp0_1920_1088_20_ctx_saved.bin
   下一次打开**会加载它**，然后就永远出不了帧：
       [VIN_WARN]Video0 over 2s no frame received!!!
       [ISP_ERR]video_wait_buffer ... video0 select timeout
       /sys/kernel/debug/mpp/vi -> frame => cnt: 0（一直不涨）
   删掉之后立刻恢复（VI 里 frame cnt 从 0 涨到 179，无需重启/断电）。
   所以在**每次**起录像/预览样本之前删一次，程序就能自愈。

2. `vin_frames()` —— 读 VIN 的累计出帧数（看门狗用）。
   注意 muxer 会先占位再写数据，mp4 文件大小在录制中途可能一直是 0，
   不能只看文件大小判断"有没有在录"；这个计数才是真信号。

3. `reset_vin()` / `VinReset` —— VIN 软件复位（断电之外的**带风险**备选）。
   起流失败后 VIN 会楔住：之后每次打开都是"没有帧"
       vipp[0]: timeout for [10s] when vipp GetFrame!
       virvi[0-0] has no frame input?
   实测"等 20s 再试""再起一次""重绑 sensor 的 i2c 驱动"都没用，
   通常只有**断电**能恢复。2026-09-18 找到软件等价物：
        echo 5800800.vind > /sys/bus/platform/drivers/sunxi-vin-media/unbind
        echo 5800800.vind > /sys/bus/platform/drivers/sunxi-vin-media/bind
   实测有一次解绑重绑之后**立刻恢复出帧**（frame cnt 0 -> 78，0 错误），不用断电；
   但**不稳定**，同一块板子第二次做就留下：bind 的 write 卡在 D 状态、
   /dev/video0 半绑定、内核在 ovl_getattr 里 oops（之后任何 python3 一起来就变僵尸）。
   所以：
     * **默认关**（preview/recorder 的 cfg["reset_vin"]），只在手动排障时开
       （`main.py --reset-vin`）；正式流程用"重试 + 间隔"就够，起不来就提示用户断电。
     * `bind` 的那次 write 在板上**可能一直不返回**（进程卡 D 状态）——所以它跑在
       独立线程里，外层只等 /dev/video0 回来（`VinReset` 线程因此总能给出 done/ok）。
     * 复位期间 /dev/video0 会消失再回来；内核可能打一段 BUG 回溯
       （vin_probe 里命中 BUG_ON）——见到这个就别再继续试复位了。
     * 有残留样本进程（D 状态）时**重绑会卡住**，所以复位前必须先
       `cleanup_stray_samples()`，且清不掉就别复位（`clean_first=True` 会挡住）。

4. `vi_read_enabled()` —— VIN debugfs 读的**总开关，默认关（2026-10-29 起）**。
   ★ 事故复盘（2026-10-29 20:28，插着相机开机必死）：
       预览起流后**一直没出帧** → 样本 2 秒后自己 `[VIN]ve_online close` →
       紧接着整机 panic（串口刷了几千条）：
           swap_free: Bad swap file entry ...
           Internal error: Oops: 817 [#19] PREEMPT ARM
           PC is at read_current_timer+0x20/0x38
           Stack: (0xc1152038 to 0x00002000)      ← 栈边界已是垃圾值
           Kernel panic - not syncing: Attempted to kill the idle task!
     性质**不是内存不足**（全程无 OOM 记录；开机 33MB 可用，预览只要 ~3MB），
     而是**内核内存被写坏后的连锁崩溃**：栈被踩烂 → 连"打印串口"这条路
     （sw_console_putchar → __timer_delay → read_current_timer）自己都踩空 →
     每条 oops 再触发一条 oops，直到环形缓冲被冲爆。
     崩溃窗口正好卡在"样本收掉 VIN"那一刻，而第 1 节早就实测记录过：
     **读 /sys/kernel/debug/mpp/vi 会在 VIN 没起来 / 正在拆的时候踩坏内核指针**
     （进程 SIGSEGV、多读几次内核 oops / 掉线）。
     以前"10 分钟 10927 帧很稳"是因为出帧很快就确认了、之后**不再读**；
     这次一直没出帧 → 每秒都在读 → 最后一下正好撞上拆 VIN。
   所以现在的策略：
     * **默认不读** —— fps 角标显示 "—"，预览判活退化为"进程活着即算在跑"；
     * 排障时显式打开：`MPPUTIL_VI=1`（也接受旧的 `VI_DEBUG=1`）；
       `MPPUTIL_NO_VI=1` 仍然强制关闭（优先级最高）。
"""
import glob
import os
import signal
import threading
import time

ISP_CTX_GLOB = "/mnt/extsd/isp0_*_ctx_saved.bin"
VI_DEBUG = "/sys/kernel/debug/mpp/vi"
VIN_MEDIA_DEV = "5800800.vind"
VIN_MEDIA_DRV_DIR = "/sys/bus/platform/drivers/sunxi-vin-media"
VIN_DEV_NODE = "/dev/video0"


def drop_isp_ctx(pattern=ISP_CTX_GLOB):
    """删掉 ISP 上下文缓存；返回被删掉的路径列表（失败/不存在都安静跳过）。"""
    gone = []
    for p in glob.glob(pattern):
        try:
            os.unlink(p)
            gone.append(p)
        except OSError:
            pass
    return gone


# ---------------------------------------------------------------------------
# VIN debugfs 的"安全读"（2026-09-23 现场教训，务必保留）
#
# 2.0 板实测：**读 /sys/kernel/debug/mpp/vi 会让进程直接收 SIGSEGV** ——
#   是内核侧那条读路径的问题（VIN 没起来时踩坏指针），不是本程序的 bug ✗；
#   纯 Python 里 try/except 抓不到 SIGSEGV，`-X faulthandler` 也来不及打印
#   （现场日志里就只剩"Segmentation fault"四个字），而且多试几次会把整块板子
#   搞得内核 oops / 掉线 ✗。
# 对策：把读**隔离到子进程** —— 崩就崩那一个 fork，父进程只当"读不到"；
#   并且一旦失败就**永久停用**（不再去踩这颗雷），出帧监控降级为"不监控"。
# 想彻底关掉（不 fork、不读）：环境变量 `MPPUTIL_NO_VI=1`。
# ★2026-10-29 起**默认就是关的**（见文件头第 4 节）：要读必须显式 `MPPUTIL_VI=1`。
# ---------------------------------------------------------------------------
VI_UNSAFE = None            # None=还没探过 / True=可读 / False=别碰了
_vi_notes = []              # 供排障与单测查看的说明


def vi_read_enabled():
    """VIN debugfs 读的总开关。**默认关**。

    关着的时候 `vin_nodes()` 直接返回 {}（不 fork、不碰内核），调用方按"读不到"
    降级：fps 角标显示 "—"，预览判活退化为"进程活着即算在跑"。

    打开：`MPPUTIL_VI=1`（或 `VI_DEBUG=1`）。强制关：`MPPUTIL_NO_VI=1`。
    为什么默认关 —— 见本文件第 4 节的事故复盘（读它会把内核搞 panic）。
    """
    if os.environ.get("MPPUTIL_NO_VI"):
        return False
    v = os.environ.get("MPPUTIL_VI")
    if v is None:
        v = os.environ.get("VI_DEBUG")
    if v is None:
        return False
    return str(v).strip().lower() not in ("", "0", "off", "no", "false")


def _vi_read_child(path, wfd):
    """子进程里只干这一件事：把 path 的内容写进 wfd。崩了也只崩他自己。"""
    try:
        with open(path, "r") as f:
            data = f.read()
        os.write(wfd, data.encode("utf-8", "ignore"))
    except Exception:
        pass
    os._exit(0)


def _read_vi_isolated(path=VI_DEBUG, timeout=3.0):
    """隔离读：返回文本；子进程被信号打死 / 超时 / 读失败 一律返回 None。"""
    if not vi_read_enabled():
        return None
    r, w = os.pipe()
    try:
        pid = os.fork()
    except OSError:
        os.close(r)
        os.close(w)
        return None
    if pid == 0:                        # ---- 子进程 ----
        os.close(r)
        _vi_read_child(path, w)
        os._exit(0)                     # 兜底（正常路径里已经退出了）
    os.close(w)                         # ---- 父进程 ----
    chunks = []
    killed = False
    try:
        import select
        deadline = time.time() + timeout
        while True:
            remain = deadline - time.time()
            if remain <= 0:
                killed = True
                break
            rd, _, _ = select.select([r], [], [], remain)
            if not rd:
                killed = True
                break
            b = os.read(r, 65536)
            if not b:
                break
            chunks.append(b)
    finally:
        os.close(r)
    if killed:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        _, status = os.waitpid(pid, 0)
    except OSError:
        return None
    if killed or not os.WIFEXITED(status) or os.WEXITSTATUS(status) != 0:
        return None                     # 被信号打死 = 这个文件不能碰
    return b"".join(chunks).decode("utf-8", "ignore")


def vin_nodes(path=VI_DEBUG):
    """读出**每个** VIN 节点的累计出帧数 -> {"vi0": 0, "vi8": 0, "vi12": 194}。

    板上文件长这样（三个节点，一次只有一个在跑）：
        vi0:
        ...
        frame => cnt: 0, lost_cnt: 0, error_cnt: 0
        vi8:
        ...
        vi12:
        ...
        frame => cnt: 194, lost_cnt: 0, error_cnt: 0
    ★不要固定读某一个：这块板子实测"活跃节点"会变（vi0/vi8/vi12 都可能），
    固定读 vi0 会在别的节点出帧时一直读到 0，把"正常出帧"误判成"没出帧"。
    """
    global VI_UNSAFE
    if not vi_read_enabled():           # 默认关：不 fork、不碰内核（见文件头第 4 节）
        return {}
    if VI_UNSAFE is False:              # 之前踩过这颗雷：以后一律不碰
        return {}
    text = _read_vi_isolated(path)
    if text is None:
        off = not vi_read_enabled()
        if VI_UNSAFE is None and not off:      # 主动关掉时不报"内核问题"，免得误导
            msg = ("VIN debugfs 读不了（读 %s 会让进程直接收 SIGSEGV —— 2.0 板实测的内核侧问题），"
                   "已停用出帧监控；想彻底关掉：export VI_DEBUG=0" % path)
            _vi_notes.append(msg)
            print("mpputil: " + msg)
        VI_UNSAFE = False
        return {}
    VI_UNSAFE = True
    out = {}
    cur = None
    for line in text.splitlines():
        s = line.strip()
        if s.endswith(":") and s[:-1].startswith("vi") and s[:-1][2:].isdigit():
            cur = s[:-1]
            continue
        if cur and s.startswith("frame =>"):
            rest = s.split("=>", 1)[1]        # "cnt: 131, lost_cnt: 0, error_cnt: 0"
            for kv in rest.split(","):
                kv = kv.strip()
                if kv.startswith("cnt:"):     # 别匹配上 lost_cnt/error_cnt
                    try:
                        out[cur] = int(kv.split(":", 1)[1].strip())
                    except ValueError:
                        pass
                    break
    return out


def vin_frames(path=VI_DEBUG, vi=None):
    """返回**当前活跃 VIN** 的累计出帧数；读不到返回 None。

    vi=None（默认）= 在所有节点里取最大值（活跃的那个必然在涨）。
    指定 vi="vi12" 则只读那一个（给单测/排障用）。
    """
    nodes = vin_nodes(path)
    if vi is not None:
        return nodes.get(vi)
    if not nodes:
        return None
    return max(nodes.values())


class VinWatch(object):
    """判"到底有没有在出帧"——比对**整份快照**的变化。

    为什么不用单个计数/单个节点（板上踩过两次假报警）：
      * 三个 VIN 节点（vi0/vi8/vi12）里只有一个是活跃的，固定读 vi0 会一直读到 0；
      * 计数按会话清零，起流瞬间读到的"基准"可能是上一会话残留的大数；
      * 活跃节点还会变（同一块板子不同会话一个在 vi0、一个在 vi12）。
    所以规则改成：**任何节点的计数涨了** = 帧在流动（下降/清零不算，那是收尾）。

    用法：
        w = VinWatch(); w.reset()      # 起流后
        ...轮询...
        if w.poll():                   # True = 已经确认在出帧
            ...
    """

    def __init__(self, path=VI_DEBUG):
        self.path = path
        self.enabled = vi_read_enabled()   # 关着时调用方必须按"读不到"降级（见第 4 节）
        self.prev = vin_nodes(path) if self.enabled else {}
        self.flow = False

    def reset(self):
        self.prev = vin_nodes(self.path) if self.enabled else {}
        self.flow = False

    def poll(self):
        if not self.enabled:               # 不看就不再判断"有没有出帧"
            return False
        cur = vin_nodes(self.path)
        moved = False
        for k, v in cur.items():
            p = self.prev.get(k)
            if p is None:
                if v > 0:                  # 新出现的节点已经有帧
                    moved = True
            elif v > p:                    # 任何节点涨了 = 在出帧
                moved = True
        if cur:
            self.prev = cur
        if moved:
            self.flow = True
        return self.flow


SAMPLE_NAMES = ("sample_virvi2vo", "sample_vi2venc2muxer",
                "sample_recorder", "sample_takePicture")


def list_sample_procs(names=None, keep=None):
    """列出板上残留的 MPP 样本进程 -> [(pid, cmdline)]。

    为什么需要：样本卡在 VIN 的 ioctl 上时进程处于 **D 状态（不可中断睡眠）**，
    `kill -9` 也杀不掉，而且它一直占着 VIN —— 之后任何打开都是"没有帧"
    （`vipp[0]: timeout for [10]s when vipp GetFrame!`）。所以起流前必须先清场。
    """
    names = tuple(names or SAMPLE_NAMES)
    out = []
    for d in glob.glob("/proc/[0-9]*"):
        try:
            with open(os.path.join(d, "cmdline"), "rb") as f:
                raw = f.read().split(b"\0")
        except (OSError, IOError):
            continue
        argv = [x.decode("utf-8", "replace") for x in raw if x]
        if argv and os.path.basename(argv[0]) in names:
            pid = int(os.path.basename(d))
            if keep is None or pid != int(keep):
                out.append((pid, " ".join(argv)))
    return out


def cleanup_stray_samples(grace_s=8.0, log=None, names=None, keep=None):
    """把残留样本进程请走：先 SIGINT（让它自己收尾），不行再 TERM/KILL。

    返回 [(pid, cmdline, 结局)]，结局 = ok（退了）/ stuck（D 状态杀不掉）。
    grace_s 内轮询：D 状态要等内核里的超时（约 10s）才会退。
    keep = 自己的子进程 pid（别把自己正在跑的那个杀掉）。
    """
    procs = list_sample_procs(names, keep=keep)
    if not procs:
        return []
    if log:
        log("清理残留样本进程: %s" % ", ".join("pid %d" % p for p, _ in procs))
    for pid, _c in procs:
        # ★只用 INT/TERM：SIGKILL 会把样本留成 D 状态、把 VIN 弄楔（板上实测）；
        # 而且刚被我们停掉的子进程可能还在 /proc 里，补 KILL 会把它打成 rc=-9
        # （2026-09-19 实测：录像重试链因此自己杀自己，越试越糟）。
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                os.kill(pid, sig)
            except OSError:
                pass
            t0 = time.time()
            while (time.time() - t0) < max(1.0, grace_s / 3.0):
                if not os.path.exists("/proc/%d" % pid):
                    break
                time.sleep(0.2)
            if not os.path.exists("/proc/%d" % pid):
                break
    out = []
    for pid, cmd in procs:
        out.append((pid, cmd,
                    "ok" if not os.path.exists("/proc/%d" % pid) else "stuck"))
    if log:
        log("清理完成: %s" % ", ".join("%d=%s" % (p, r) for p, _c, r in out))
    return out


def _write_file(path, text, log=None):
    try:
        with open(path, "w") as f:
            f.write(text)
        return True
    except (OSError, IOError) as e:
        if log:
            log("写 %s 失败: %s" % (path, e))
        return False


def _wait_node(node, exists, timeout_s, step=0.3):
    t0 = time.time()
    while (time.time() - t0) < timeout_s:
        if os.path.exists(node) == exists:
            return True
        time.sleep(step)
    return os.path.exists(node) == exists


def reset_vin(log=None, wait_s=25.0, settle_s=1.5, node=VIN_DEV_NODE,
              dev=VIN_MEDIA_DEV, drv_dir=VIN_MEDIA_DRV_DIR,
              clean_first=False, clean_grace_s=8.0):
    """给整条 VIN 链路做一次软件复位（解绑/重绑顶层 platform 驱动）。

    >>> 只在起流确实失败、且**没有残留样本进程**时才调用 <<<
    （有残留时重绑会卡住，反而把 VIN 拆成半死 —— 那种情况只能断电。）
    `clean_first=True` 会在复位前自己先清场，发现清不掉（D 状态）就直接放弃、
    不做复位，这样至少不会把 VIN 拆坏。

    返回 True = /dev/video0 已经回来（大概率能出帧了）；False = 没成功。
    `bind` 的 write 若卡住，会有个后台线程一直挂着——无害，它阻塞在内核里、
    不持有 GIL，不影响 UI。
    """
    unbind = os.path.join(drv_dir, "unbind")
    bind = os.path.join(drv_dir, "bind")
    if not (os.path.exists(unbind) and os.path.exists(bind)):
        if log:
            log("VIN 复位: 没有 %s，跳过（换板/换内核时要改 mpputil.VIN_MEDIA_*}）"
                % drv_dir)
        return False
    if clean_first:
        left = cleanup_stray_samples(grace_s=clean_grace_s, log=log)
        stuck = [p for p, _c, r in left if r == "stuck"]
        if stuck:
            if log:
                log("VIN 复位: 还有杀不掉的残留进程 %s（D 状态），复位没意义，"
                    "这种情况只能断电重启" % stuck)
            return False
    if log:
        log("VIN 复位: 解绑 %s（/dev/video0 会短暂消失）" % dev)
    if not _write_file(unbind, dev, log):
        return False
    _wait_node(node, False, 3.0)              # 等它消失（不勉强）
    # bind 可能永远不返回：扔到独立线程里，外层只等设备节点
    t = threading.Thread(target=_write_file, args=(bind, dev, log),
                         name="vin-bind")
    t.daemon = True
    t.start()
    ok = _wait_node(node, True, wait_s)
    if ok:
        time.sleep(settle_s)                  # 让 probe / 媒体图建完
    if log:
        log("VIN 复位: %s" % ("完成，/dev/video0 已恢复" if ok
                              else "失败，%.0fs 内 /dev/video0 没回来" % wait_s))
    return ok


class VinReset(threading.Thread):
    """后台跑一次 `reset_vin()`，让 UI 主循环不用等（复位要几十秒）。

    用法（poll 驱动的状态机里）：
        th = VinReset(log=notes.append); th.start()
        ...
        if th.done:            # 一定会有结果，因为 reset_vin 只等设备节点
            ok = th.ok
    """

    def __init__(self, log=None, wait_s=25.0, clean_grace_s=8.0, **kw):
        threading.Thread.__init__(self, name="vin-reset")
        self.daemon = True
        self.log = log
        self.wait_s = wait_s
        self.clean_grace_s = clean_grace_s
        self._kwargs = kw
        self.done = False
        self.ok = False

    def run(self):
        try:
            self.ok = reset_vin(log=self.log, wait_s=self.wait_s,
                                clean_first=True,
                                clean_grace_s=self.clean_grace_s,
                                **self._kwargs)
        except Exception as e:                       # 兜底，别让线程炸掉
            if self.log:
                self.log("VIN 复位异常: %s" % e)
        finally:
            self.done = True


def protect_from_oom(pid, score=-600):
    """把子进程的 oom_score_adj 调低，降低被内核 OOM killer 杀掉的概率。

    板上实测（54MB 内存）：录像样本被 OOM 杀掉后会变成 D 状态、一直占着 VIN，
    之后所有起流都失败（清理日志里 `清理完成: N=stuck` 就是这么来的），
    只能断电。相比之下**杀我们的 Python 更划算**——启动器会把它重新拉起来。
    """
    try:
        with open("/proc/%d/oom_score_adj" % int(pid), "w") as f:
            f.write(str(int(score)))
        return True
    except (OSError, IOError, ValueError):
        return False
