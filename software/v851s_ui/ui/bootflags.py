# -*- coding: utf-8 -*-
"""开机自启开关：/mnt/UDISK/boot.flags（启动页写，S99gui / 启动器读）。

为什么不放进 cfg.json：shell 侧也要读（busybox 里没有 json 解析），所以用最笨的
"一行一个 key=value"，shell 里 `grep -q '^camera=off'` 就够，不会踩 busybox 的坑。

三态语义（和用户对齐过，2026-09-19）：
    auto = 开机自启（默认）
    on   = 现在打开（只本次，不改自启）
    off  = 关闭（不自启 + 现在关）

注意：**这里只存状态，真正"执行"由各页面/init 脚本各自做**（预览看 Preview.cfg，
wifi 看 wlan0，喇叭看 amixer），保证文件里写的就是板上真实的意图。
"""
import os

PATH = "/mnt/UDISK/boot.flags"
KEYS = ("camera", "wifi", "spk")
STATES = ("auto", "on", "off")
LABEL = {"auto": "开机自启", "on": "启动", "off": "关闭"}
COMMENT = {
    "camera": "开机是否自动起预览（/usr/bin/gui 读）",
    "wifi": "开机是否拉起 wlan0（S99gui 读）",
    "spk": "开机是否应用喇叭音量（S99gui 读）",
}


def defaults():
    return dict((k, "auto") for k in KEYS)


def read(path=None):
    """读开关；文件不存在/读不动就返回全 auto（**这是默认行为，不是伪造数据**）。"""
    out = defaults()
    try:
        with open(path or PATH) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                k, v = k.strip(), v.strip()
                if k in KEYS and v in STATES:
                    out[k] = v
                elif k == "spk_vol":          # 音量是数字，单独收
                    out[k] = v
    except (OSError, IOError):
        pass
    return out


def write(flags, path=None):
    """整份重写（内容少，不必做增量）。返回 (ok, err)。"""
    lines = ["# v851s 启动开关：启动页写，S99gui / /usr/bin/gui 读",
             "# auto=开机自启  on=现在打开  off=关闭"]
    for k in KEYS:
        lines.append("# %s: %s" % (k, COMMENT[k]))
        lines.append("%s=%s" % (k, flags.get(k, "auto")))
    if "spk_vol" in flags:
        lines.append("spk_vol=%s" % flags["spk_vol"])
    try:
        d = os.path.dirname(path or PATH)
        if d and not os.path.isdir(d):
            os.makedirs(d)
        with open(path or PATH, "w") as f:
            f.write("\n".join(lines) + "\n")
        return True, ""
    except (OSError, IOError) as e:
        return False, str(e)


def cycle(cur, delta=1):
    """三态轮转（左右键用）。"""
    i = STATES.index(cur) if cur in STATES else 0
    return STATES[(i + delta) % len(STATES)]
