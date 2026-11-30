#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v851s_ui 入口：可跑真机（fb0 + 6 键），也可在 host 离屏渲染出图预览。

真机（板子上）：
    cd /mnt/UDISK/v851s_ui && ./main.py                      # 6 键驱动
    cd /mnt/UDISK/v851s_ui && ./main.py --keys gpio,stdin    # 6 键 + SSH 敲按键名调试
    ./main.py --keys stdin --page settings                   # 只用 SSH 键盘驱动
    ./main.py --render /mnt/UDISK/shot.ppm                   # 把当前屏存成 PPM 便于回传

host 预览（无需板子，生成 PNG 看效果）：
    python3 main.py --offscreen --render shots/s1_home.ppm
    python3 main.py --offscreen --page settings --seq down,down,ok --render shots/s5.ppm
    python3 main.py --offscreen --shots home,record,photo,gallery,settings   # 批量出图
"""
import argparse
import os
import signal
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def parse_pins(text):
    if not text:
        return None
    pins = {}
    for kv in text.split(","):
        if "=" not in kv:
            continue
        k, v = kv.split("=", 1)
        pins[k.strip()] = int(v)
    return pins or None


def parse_rect(text):
    if not text:
        return None
    try:
        vals = [int(v) for v in text.replace("x", ",").split(",") if v.strip()]
    except ValueError:
        return None
    return tuple(vals) if len(vals) == 4 else None


def build_app(args):
    from ui.screen import Screen
    from ui import keys as K
    from ui.app import App
    from ui import pages as P
    from ui.preview import Preview, fit_rect
    from ui.widgets import CONTENT_Y0, CONTENT_Y1, W

    if args.keys is None:
        # 真机默认：板上 6 键（GPIO）+ 插在板上的 USB 键盘（evdev）
        args.keys = "none" if args.offscreen else "gpio,evdev"
    offscreen = True if args.offscreen else None
    scr = Screen(args.fb, offscreen=offscreen)
    # 外围设备都是**可选项**（2026-09-24 用户明确要求：没有屏幕/摄像头不能影响别的功能，
    # 有人只要 SSH/ADB 开发）：没屏幕时 Screen 自己就退到离屏了（见 ui/screen.py），
    # 这里明确提示一句，别让人以为"界面没出来就是坏了"。
    if scr.mode == "offscreen" and not args.offscreen:
        print("屏幕: 没有可用的 %s（可选件）→ 离屏运行；界面逻辑照常，SSH/ADB 开发不受影响" % args.fb)
    cfg_dir = os.path.dirname(args.cfg)
    cfg_path = None
    if cfg_dir and os.path.isdir(cfg_dir):   # 2026-11-20: 离屏也读配置（便于复现真机字体/设置）
        cfg_path = args.cfg

    # 预览矩形 = UI 挖洞的位置 = VO 送显的位置（唯一真源）
    cfg = P.load_cfg(cfg_path)
    # 2026-11-21: 屏幕方向（0/180）。旋转在 Screen.blit 里做，绘制坐标不用改。
    try:
        # 2026-11-22: 旋转功能已撤销（面板控制器无法整屏旋转，软件旋转只作用于 GUI，
        # 属于治标；用户决定不用）。这里不再应用任何旋转。
        print("屏幕方向: 正常（旋转功能已撤销）")
    except (TypeError, ValueError):
        pass
    if args.safe:
        cfg["font"] = "builtin"      # --safe：不碰 FreeType，直接用内置点阵
    # 采集分辨率来自设置（默认 360x640）：VO 起流时就定死，所以要进 Preview.cfg
    try:
        cap_w, cap_h = [int(x) for x in str(cfg.get("cam_res", "360x640")).lower().split("x")]
    except ValueError:
        cap_w, cap_h = 360, 640
    rect = parse_rect(args.preview_rect) or fit_rect(
        (0, CONTENT_Y0, W - 1, CONTENT_Y1), cap_w, cap_h)
    # ★2026-11-13：后端覆盖（不需刷机即可切换预览实现）
    try:
        _pb = open("/mnt/UDISK/preview_backend").read().strip()
    except (OSError, IOError):
        _pb = ""
    # 2026-11-18: camera=off 启动时 args.preview 已经是 none，不能被 preview_backend
    # 覆盖成 mpp/v4l2（否则"平时不占 VIN"失效）。none 只在启动器显式要求时生效；
    # 该文件仍可用于把 mpp 覆盖成 v4l2，或写入 none 强制关预览。
    if _pb in ("none", "mpp", "v4l2") and _pb != args.preview:
        if args.preview != "none" or _pb == "none":
            print("预览后端覆盖: %s -> %s" % (args.preview, _pb))
            args.preview = _pb
    prev = Preview(rect, mode=args.preview, exe=args.preview_exe or None,
                   run_conf=args.preview_conf or None,
                   capture_w=cap_w, capture_h=cap_h)

    # ⚠️ 背光**不再由程序设置**（2026-09-20）：实测这块屏可用范围很窄（dts 默认 150 正常，
    # 255/100% 会整屏黑），用户"调显示就黑屏"就是这么来的。交给 dts 默认值最稳。
    if args.safe:
        print("背光: --safe 模式跳过（程序本来也只读不改）")
    else:
        try:
            from ui import backlight as bl
            if bl.available():
                print("背光: 当前 %s（程序不改它；排障可用 python3 -m ui.backlight）"
                      % bl.as_percent(bl.get()))
        except Exception:
            pass

    # OOM 自保（这块板只有 53MB）：把 UI 设成**比预览样本更不容易被杀**。
    # 预览样本在 ui/preview.py 里被设成 -600（避免被 OOM 杀后留 D 状态占死 VIN），
    # 所以 UI 用最小值 -1000 —— 真要有人牺牲，先牺牲样本，别让界面直接消失。
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("-1000")
        print("OOM 保护: UI oom_score_adj=-1000（预览样本 -600，内核先牺牲它）")
    except (OSError, IOError) as e:
        print("OOM 保护: 设置失败（%s）：不影响运行" % e)

    # 2026-11-28：把拍照 sample 读进 page cache。第一次长按拍照时不用从 UDISK
    # 冷读 3.7MB 静态程序（实测冷启动 3.6s -> 常驻缓存 2.4s）。
    try:
        import threading as _th

        def _preload_photo():
            try:
                with open("/usr/bin/mpp_samples/sample_takePicture", "rb") as _f:
                    while _f.read(256 * 1024):
                        pass
            except (OSError, IOError):
                pass

        _th.Thread(target=_preload_photo, daemon=True).start()
    except Exception:
        pass

    # 2026-11-29：保护 dropbear 不被 OOM 随便杀掉（SSH 是远程排障/升级的唯一通道）。
    try:
        import glob as _glob
        for _c in _glob.glob("/proc/[0-9]*/comm"):
            try:
                if open(_c).read().strip().startswith("dropbear"):
                    with open(_c.replace("/comm", "/oom_score_adj"), "w") as _f:
                        _f.write("-800")
            except (OSError, IOError):
                pass
    except Exception:
        pass

    # 字体：优先真字体（板上用 FreeType 渲染，设置里可切换），任何问题都回退内置点阵
    try:
        from ui import fontft
        # 2026-11-19: 默认用内置点阵（cjk16/24），不再默认加载 4MB CJK TTF +
        # FreeType 字形缓存 —— 这块板只有 52MB，GUI 省下的 5~8MB 对"预览/拍照"很关键。
        # 想要真字体：在 cfg 里设置 "font": "auto" 或具体字体路径。
        want = cfg.get("font", "builtin")
        ok, why = (False, "设置为内置点阵") if want == "builtin" else fontft.configure(want)
        if ok:
            n, ms = fontft.prewarm("喵喵派设置系统启动相机小说音乐返回菜单进入上下移动确认")
            print("字体: 真字体 %s（预热 %d 字 %.0fms）" % (why, n, ms))
        else:
            print("字体: 回退内置点阵（%s）" % why)
    except Exception as e:
        print("字体: 回退内置点阵（fontft 异常: %s）" % e)

    app = App(scr, K.make_keypad(args.keys, pins=parse_pins(args.pins),
                                 evdev_path=args.evdev or None),
              cfg=cfg, recorder=None, preview=prev)
    if args.reset_vin:                # 排障开关：默认关，见 ui/mpputil.py 第 3 节
        prev.cfg["reset_vin"] = True
    app.cfg_path = cfg_path
    app.set_root(P.make_page(args.page, app))
    app.log_path = args.log or None
    app.trace = bool(args.trace)
    if args.verify_each:
        app.scr.verify = True
    pad = app.keys
    if getattr(pad, "errors", None):
        for e in pad.errors:
            print("按键初始化警告: %s" % e)
    return app, P


def _rotate_logs():
    """启动时日志自限：v851s_ui.log > 2MB 清空；gui_err.log > 256KB 轮转一份 .1。"""
    import os as _os
    log = _os.environ.get("V851S_LOG", "/mnt/UDISK/v851s_ui.log")
    try:
        if _os.path.getsize(log) > 2 * 1024 * 1024:
            open(log, "w").close()      # shell 的 >> 会继续写到新文件末尾
            print("日志: %s 超过 2MB，已清空（轮转）" % log)
    except (OSError, IOError):
        pass
    try:
        from ui.app import GUI_ERR_LOG
        if _os.path.getsize(GUI_ERR_LOG) > 256 * 1024:
            try:
                _os.replace(GUI_ERR_LOG, GUI_ERR_LOG + ".1")
            except OSError:
                open(GUI_ERR_LOG, "w").close()
    except (OSError, IOError, ImportError, AttributeError):
        pass


def main():
    _rotate_logs()
    ap = argparse.ArgumentParser(description="v851s 6 键 UI（原型）")
    ap.add_argument("--fb", default="/dev/fb0", help="framebuffer 设备")
    ap.add_argument("--offscreen", action="store_true", help="离屏渲染（host 预览用）")
    ap.add_argument("--keys", default=None,
                    help="输入后端: gpio=板上6键 / evdev=插在板上的 USB 键盘 / "
                         "tty=SSH 里的 PC 键盘 / stdin=敲按键名 / none；可用逗号组合，"
                         "如 gpio,evdev（真机默认 gpio,evdev，离屏默认 none）")
    ap.add_argument("--evdev", default="",
                    help="指定 USB 键盘的事件设备（默认自动扫描 /dev/input/event*）")
    ap.add_argument("--pins", default="", help="覆盖引脚: back=6,ok=7,right=8,left=9,down=10,up=11")
    ap.add_argument("--page", default="home", help="起始页面: home/camera/system/settings/novel/music/network/diag/about（settings.xxx 进二级设置）")
    ap.add_argument("--seq", default="", help="启动时回放的按键序列，逗号分隔: down,down,ok,long:back")
    ap.add_argument("--render", default="", help="渲染一帧到 PPM 文件后退出")
    ap.add_argument("--blit", action="store_true",
                    help="--render 时同时把画面写到屏幕（默认只存文件，避免 host 误写）")
    ap.add_argument("--shots", default="", help="批量渲染页面（逗号分隔页面名），输出到 --shots-dir")
    ap.add_argument("--shots-dir", default="shots")
    ap.add_argument("--cfg", default="/mnt/UDISK/ui.cfg", help="配置文件路径（不存在则用默认值）")
    ap.add_argument("--idle", type=float, default=0.5, help="空闲重绘间隔（秒）")
    ap.add_argument("--stats", action="store_true", help="退出时打印绘制/事件统计")
    ap.add_argument("--profile", action="store_true", help="打印每帧分段耗时（fill/page/bars/blit）")
    ap.add_argument("--log", default="", help="把按键事件写到该文件（远程排查按键映射）")
    ap.add_argument("--trace", action="store_true", help="逐帧记录到 --log（整帧/局部 + 刷新的矩形）")
    ap.add_argument("--verify-fb", action="store_true",
                    help="绘制并 blit 后，从 mmap 读回与 buf 比对（自检写入是否生效）")
    ap.add_argument("--dump-fb", default="", help="用 read() 把 fb 内容存成 PPM（对比 mmap 路径）")
    ap.add_argument("--verify-each", action="store_true",
                    help="每次 blit 后立刻回读校验（真机排查局部写是否生效）")
    ap.add_argument("--dump-buf", default="",
                    help="退出时把进程内的 buf 存成 PPM（与真屏 dump 对比用）")
    ap.add_argument("--rec", default="sim", choices=("sim", "mpp", "none"),
                    help="录像后端: sim=模拟(默认) / mpp=MPP 样本真录像 / none=禁用")
    ap.add_argument("--rec-dir", default="/mnt/UDISK/DCIM", help="录像输出目录")
    ap.add_argument("--rec-exe", default="", help="录像样本可执行文件")
    ap.add_argument("--rec-conf", default="", help="录像样本配置模板")
    ap.add_argument("--rec-max", type=int, default=1800, help="单文件时长上限（秒）")
    ap.add_argument("--rec-retry", type=int, default=3, help="起录没出帧时的重试次数")
    ap.add_argument("--rec-stall", type=float, default=10.0,
                    help="起录后多少秒还没数据算卡住（看门狗）")
    ap.add_argument("--preview", default="none", choices=("none", "mpp", "v4l2"),
                    help="预览后端: none=不启(默认) / mpp=起 MPP VO 预览（UI 挖透明洞）")
    ap.add_argument("--preview-exe", default="", help="预览样本可执行文件")
    ap.add_argument("--preview-conf", default="", help="预览样本配置输出路径")
    ap.add_argument("--preview-rect", default="",
                    help="预览矩形 x,y,w,h（UI 挖洞=VO 送显，默认内容区居中适配）")
    ap.add_argument("--check-hole", action="store_true",
                    help="画一帧后校验预览矩形是否真的是 A=0 的透明洞（buf + fb 回读）")
    ap.add_argument("--reset-vin", action="store_true",
                    help="起流失败重试前先给 VIN 做一次软件复位（排障用：能救"
                         "\"没帧\"，但解绑/重绑驱动有搞坏内核的风险，见 ui/mpputil.py）")
    ap.add_argument("--safe", action="store_true",
                    help="最小外设路径：强制 --preview none、只用板上 6 键、跳过背光读写与"
                         "FreeType 字体（回内置点阵）。启动器在连续失败时会自动用它重试一次")
    ap.add_argument("--no-led", action="store_true",
                    help="不起状态指示灯心跳（默认真机上会闪 PD21；见 ui/statusled.py）")
    ap.add_argument("--no-awake", action="store_true",
                    help="不开面板防自黑兜底（默认真机上每 5s 把 fb0/blank 归 0；见 ui/panelawake.py）")
    args = ap.parse_args()

    # 2026-11-27：删掉旧的"重命名成 .1"轮转 —— shell 是用 >> 打开日志的，
    # 重命名后 stdout 还写在旧 inode 上，会出现"日志文件消失/新日志写进 .1"的怪现象。
    # 现在由 main() 开头的 _rotate_logs() 做**原地截断**（>2MB），文件一直存在。

    # --safe：最小外设路径 —— 跳过预览(VO/相机)、背光、FreeType 字体、evdev 键盘，
    # 只用板上 6 键 + 内置点阵。启动器在"连续失败"时会自动用它重试一次：
    # 目的是"外设链路烂成什么样，界面都得能起来"（见 tools/gui_launcher.sh）。
    if args.safe:
        if args.preview != "none":
            print("SAFE 模式: 强制 --preview none（跳过相机/VO 链路）")
            args.preview = "none"
        if args.keys is None and not args.offscreen:
            args.keys = "gpio"          # 不碰 evdev/tty/stdin，尽量少依赖
            print("SAFE 模式: 输入后端只用板上 6 键（gpio）")

    # 摄像头是**可选件**（2026-09-24 用户明确要求）：没有 /dev/video0 就别去起流了 ——
    # 否则会一路重试失败，每次都重配显示层（现场现象就是"屏隔一会黑一下"✗）。
    # 注意：/dev/video0 不存在时 --preview mpp 本来也不可能成功，所以这里直接降级是安全的 ✓
    if args.preview == "mpp" and not os.path.exists("/dev/video0"):
        print("摄像头: 没有 /dev/video0（可选件未接 / 驱动未就绪）→ 自动 --preview none；"
              "界面其它功能不受影响")
        args.preview = "none"

    if args.render:
        d = os.path.dirname(os.path.abspath(args.render))
        if d and not os.path.isdir(d):
            os.makedirs(d)

    if args.shots:
        if not os.path.isdir(args.shots_dir):
            os.makedirs(args.shots_dir)
        args.offscreen = True
        for name in [s.strip() for s in args.shots.split(",") if s.strip()]:
            args.page = name
            app, _P = build_app(args)
            out = os.path.join(args.shots_dir, "s_%s.ppm" % name)
            app.snapshot(out)
            print("渲染 %-12s -> %s  (%.1f ms)" % (name, out, app.stats["draw_ms"]))
        return 0

    app, _P = build_app(args)
    if args.profile:
        app.stats["verbose"] = True
    if args.seq:
        evs = app.run_script([s for s in args.seq.split(",") if s.strip()])
        if args.stats:
            print("事件: %s" % " ".join(evs))

    # --check-hole 的两种模式：
    #   a) 带 --render/--verify-fb/--dump-fb  → 一次性画帧 + 假预览，只验 UI 侧洞口；
    #   b) 只给 --check-hole --preview mpp    → 走"实时"路径，真起 VO 预览再回读洞口。
    one_shot = bool(args.render or args.verify_fb or args.dump_fb)
    live_hole = args.check_hole and args.preview == "mpp" and not one_shot
    if args.check_hole and not live_hole:
        # 假装预览在跑（不真的起 VO 进程，避免抢相机）
        app.preview_on = True
        app.state["preview"] = True

    if one_shot or (args.check_hole and not live_hole):
        if args.render:
            app.snapshot(args.render, blit=args.blit or args.verify_fb or args.check_hole)
        else:
            app.draw()
            if args.blit or args.verify_fb:
                app.flush()
        if args.verify_fb:
            d = app.scr.readback_diff()
            print("fb 回读自检: 与 buf 不同的行数 = %d %s"
                  % (d, "(写入全部生效)" if d == 0 else "(有 %d 行没写进去!)" % d))
        if args.check_hole:
            rect = app.preview_rect()
            if not rect:
                print("洞自检: 未配置预览矩形")
            else:
                x, y, w, h = rect
                box = (x, y, x + w - 1, y + h - 1)
                lo, hi, nz = app.scr.alpha_stats(box)
                trans = 100.0 * (1 - nz / float(w * h))
                print("洞自检(buf): rect=%s 透明像素 %.1f%% (%d/%d)，"
                      "其余 %d 个是挖洞后叠上去的 OSD %s"
                      % (rect, trans, w * h - nz, w * h, nz,
                         "✓" if trans > 85 else "✗"))
                if app.scr.mode in ("fbdev", "pwrite"):
                    rlo, rhi, rnz = app.scr.readback_alpha_stats(box)
                    same = "与 buf 一致 ✓" if rnz == nz else "与 buf 不一致 ✗"
                    print("洞自检(fb 回读): alpha min=%d 透明像素 %d %s"
                          % (rlo, w * h - rnz, same))
        if args.dump_fb:
            n = app.scr.dump_fb_read(args.dump_fb)
            print("fb read() 导出: %s (%d 字节)" % (args.dump_fb, n))
        if args.render:
            extra = ""
            if args.profile:
                p = app.stats.get("profile", {})
                extra = "  fill=%.1fms page=%.1fms bars=%.1fms" % (
                    p.get("fill_ms", 0), p.get("page_ms", 0), p.get("bars_ms", 0))
            print("渲染完成: %s  (%.1f ms, %dx%d, %s)%s"
                  % (args.render, app.stats["draw_ms"], app.scr.w, app.scr.h,
                     app.scr.mode, extra))
        app.shutdown()                    # 收尾：别把样本进程/预览进程留在板上
        return 0

    # 预览：先起 VO 进程，随后第一帧就会把预览矩形挖成透明洞
    if args.preview == "mpp":
        app.preview_resume()
    if args.check_hole:
        if not app.preview_visible():
            print("洞自检: 预览没在跑（preview_on=%s），页面不会挖洞"
                  % app.preview_on)
        else:
            app.draw()
            app.flush()
            rect = app.preview_rect()
            x, y, w, h = rect
            box = (x, y, x + w - 1, y + h - 1)
            lo, hi, nz = app.scr.alpha_stats(box)
            trans = 100.0 * (1 - nz / float(w * h))
            print("洞自检(buf): rect=%s 透明像素 %.1f%% (%d/%d)，"
                  "其余 %d 个是挖洞后叠上去的 OSD %s"
                  % (rect, trans, w * h - nz, w * h, nz,
                     "✓" if trans > 85 else "✗"))
            if app.scr.mode in ("fbdev", "pwrite"):
                rlo, rhi, rnz = app.scr.readback_alpha_stats(box)
                same = "与 buf 一致 ✓" if rnz == nz else "与 buf 不一致 ✗"
                print("洞自检(fb 回读): alpha min=%d 透明像素 %d %s"
                      % (rlo, w * h - rnz, same))
            print("预览进程: %s" % ("在跑 ✓" if app.preview.running else "没起来 ✗"))
    print("v851s_ui 启动: 页面=%s 屏幕=%s(%s %dx%d) 输入=%s"
          % (app.page().title, app.scr.path, app.scr.mode, app.scr.w, app.scr.h, args.keys))
    # 录像/拍照 2026-09-19 下线：这里只剩预览（详见 CHANGELOG「录像下线」）
    print("后端: 预览=%s%s 预览矩形=%s"
          % (args.preview,
             ("(%s)" % str(app.preview_rect())) if args.preview == "mpp" else "",
             app.preview_rect()))
    print("按键提示: 方向=up/down/left/right  确认=ok  返回=back  长按= long:ok")
    # 启动自检：把排查需要的真值一次打印出来（内存/存储/音频/配置/日志），
    # 出问题时看 v851s_ui.log 头几行就够了，不用一条条敲命令。
    try:
        import os as _os
        mem = {}
        try:
            with open("/proc/meminfo") as _f:
                for _line in _f:
                    _k = _line.split(":")[0]
                    if _k in ("MemTotal", "MemFree", "MemAvailable", "CmaFree", "CmaTotal"):
                        try:
                            mem[_k] = int(_line.split()[1])
                        except (ValueError, IndexError):
                            pass
        except (OSError, IOError):
            pass
        free_mb = -1.0
        try:
            du = _os.statvfs("/mnt/UDISK")
            free_mb = du.f_bavail * du.f_frsize / 1048576.0
        except (OSError, IOError):
            pass
        print("自检: 内存可用 %dKB / 总 %dKB，CMA 空闲 %d/%dKB；UDISK 剩余 %s"
              % (mem.get("MemAvailable", 0), mem.get("MemTotal", 0),
                 mem.get("CmaFree", 0), mem.get("CmaTotal", 0),
                 ("%.0fMB" % free_mb) if free_mb >= 0 else "读取失败"))
        try:
            from ui import audio as _au
            print("自检: 音频后端 %s" % ("就绪" if getattr(_au, "PLAYER", None) is not None else "未就绪"))
        except Exception as _e:
            print("自检: 音频后端异常（%s）" % _e)
        _lg = _os.environ.get("V851S_LOG", "/mnt/UDISK/v851s_ui.log")
        _cfg_used = getattr(app, "cfg_path", None) or "默认"
        try:
            print("自检: 日志 %s（%dKB），配置 %s"
                  % (_lg, _os.path.getsize(_lg) // 1024, _cfg_used))
        except OSError:
            print("自检: 配置 %s" % _cfg_used)
    except Exception as _e:
        print("自检: 部分读取失败（%s）" % _e)

    # 运行期日志自轮转（2026-11-29）：超过 2MB 自动清空，避免长期运行写满 UDISK
    try:
        import threading as _th
        _logp = _os.environ.get("V851S_LOG", "/mnt/UDISK/v851s_ui.log")

        def _log_rotate_loop():
            while True:
                time.sleep(300)
                try:
                    if _os.path.getsize(_logp) > 2 * 1024 * 1024:
                        with open(_logp, "w"):
                            pass
                except (OSError, IOError):
                    pass

        _th.Thread(target=_log_rotate_loop, daemon=True).start()
        print("日志轮转: 后台守护已启动（>2MB 自动清空）")
    except Exception as _e:
        print("日志轮转: 启动失败（%s）" % _e)

    # 状态指示灯：用户态心跳（接线 3.3V —1k— LED — PD21，低电平点亮）→ **UI 活着才闪**。
    # 内核没编 LED class，所以不用 leds-gpio/heartbeat；细节见 ui/statusled.py 头部。
    led = None
    if not args.offscreen and not args.no_led:
        try:
            from ui.statusled import StatusLed
            led = StatusLed()
            if led.start():
                print("状态灯: %s 心跳闪烁 %s" % (led.pin, led.info()))
            else:
                print("状态灯: 跳过（%s 不可用）" % led.pin)
                led = None
        except Exception as e:
            print("状态灯: 跳过（%s）" % e)
            led = None

    # 面板防自黑（2026-09-24）：GUI 跑着却"隔一会黑一下"时的兜底 —— 每 5 秒把
    # fb0/blank 归 0，并计数（计数能跟用户看到的现象对齐，用来判定是"驱动 blank"还是
    # "预览重配显示层"）。见 ui/panelawake.py。
    awake = None
    if not args.offscreen and not args.no_awake:
        try:
            from ui.panelawake import PanelAwake
            awake = PanelAwake()
            if awake.start():
                print("面板防黑: 已开（%s）" % awake.info())
            else:
                awake = None
        except Exception as e:
            print("面板防黑: 跳过（%s）" % e)
            awake = None

    # 板上常在 SSH 会话里跑：Ctrl-C / kill / 终端断开都必须能收尾，
    # 否则录像/预览样本（各自独立会话）会留在板上占着 VIN，下次起不来。
    def _stop(signum, _frame):
        print("\n收到信号 %d：退出并收尾（停录像/停预览）…" % signum)
        app.running = False

    for _sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        try:
            signal.signal(_sig, _stop)
        except (ValueError, OSError, AttributeError):
            pass
    try:
        app.loop(idle_redraw=args.idle)
    except KeyboardInterrupt:
        print("\n收到 Ctrl-C，退出")
    finally:
        app.shutdown()
        if led is not None:
            led.stop()               # 界面退出 → 灯灭（"不闪"本身也是信息：系统没在跑）
        if awake is not None:
            awake.stop()
    if app.exit_reason == "console":
        # 用户要求进屏上命令行：约定退出码 42，由启动器 /usr/bin/gui 起 fbterm，
        # 用户 exit 后它再把 GUI 拉回来（见 tools/gui_launcher.sh）。
        print("切换到屏上命令行界面（fbterm）…")
        return 42
    if args.dump_buf:
        app.scr.save_ppm(args.dump_buf)
        print("已导出进程内 buf: %s  (blit=%s)" % (args.dump_buf, app.scr.mode))
    if args.stats:
        print("统计: 帧=%d 事件=%d 平均绘制=%.1fms"
              % (app.stats["frames"], app.stats["events"], app.stats["draw_ms"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
