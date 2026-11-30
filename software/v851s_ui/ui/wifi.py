#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WiFi 控制（真调用 wpa_cli / iw，不做假状态）。

板上实况（2026-09-20 实测）：
  * wlan0 在跑，wpa_supplicant 已启动，**ctrl socket = /var/run/wpa_supplicant/wlan0**
  * `wpa_cli -i wlan0 status` 能读到 wpa_state/ssid/ip_address
  * `iw` / `wpa_cli scan` / `scan_results` 都可用
所以这里直接驱动 wpa_cli —— 是真的能连/能断，不是演示。

⚠️ 危险区（都是真的会动网）：
  * disconnect/connect 会**断掉当前连接**！如果你是通过 WiFi SSH 上去的，调它就会把自己踢下线。
    所以这些动作只由用户按键触发（页面里显式操作），不做任何"自动重连/自动切换"。
  * psk 只在设置时写一次（`set_network <id> psk "..."` + `save_config`），我们不读回明文。
"""
import re
import subprocess

IFACE = "wlan0"
TIMEOUT = 8


def _wpa(*args):
    """跑一条 wpa_cli 命令，返回输出文本（失败返回 None）。"""
    cmd = ["wpa_cli", "-i", IFACE] + list(args)
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out, _ = p.communicate()
        return out.decode("utf-8", "ignore")
    except (OSError, IOError):
        return None


def available():
    import os
    return os.path.exists("/var/run/wpa_supplicant/" + IFACE) or os.path.exists(
        "/run/wpa_supplicant/" + IFACE)


def status():
    """当前状态（真值）：dict(ok, state, ssid, ip, raw_error)。"""
    out = _wpa("status")
    if out is None:
        return {"ok": False, "state": "", "ssid": "", "ip": "",
                "error": "板上没有 wpa_cli"}
    if "Failed to connect to" in out or not out.strip():
        return {"ok": False, "state": "", "ssid": "", "ip": "",
                "error": "wpa_supplicant 没在跑（/var/run/wpa_supplicant/%s）" % IFACE}
    d = {}
    for line in out.splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            d[k.strip()] = v.strip()
    return {"ok": True, "state": d.get("wpa_state", "?"), "ssid": d.get("ssid", ""),
            "ip": d.get("ip_address", ""), "error": ""}


def list_networks():
    """已保存的网络：[(id, ssid)]。"""
    out = _wpa("list_networks")
    nets = []
    if not out:
        return nets
    for line in out.splitlines()[1:]:          # 第一行是表头
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].strip().isdigit():
            nets.append((int(parts[0]), parts[1].strip()))
    return nets


def scan_results():
    """扫描结果：[(ssid, signal, secure, saved)]，按信号排序、同名取最强。

    `wpa_cli scan_results` 每行形如：bssid freq signal flags ssid
    """
    out = _wpa("scan_results")
    if not out:
        return []
    saved = set(s for _i, s in list_networks())
    best = {}
    for line in out.splitlines():
        if line.startswith("bssid") or line.startswith("Selected"):
            continue
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        try:
            sig = int(parts[2])
        except ValueError:
            continue
        ssid = parts[4].strip()
        if not ssid:
            continue                             # 隐藏 SSID 跳过
        flags = parts[3]
        secure = "[WPA" in flags or "[WEP" in flags
        if ssid not in best or sig > best[ssid][0]:
            best[ssid] = (sig, secure, ssid in saved)
    # ★必须返回 4 元组 (ssid, signal, secure, saved)：WiFi 页是按 4 个值解包的
    #   （第一版返回 3 个 -> 页面一画就崩，靠"绘制兜底"才没把界面带走）
    return sorted([(ssid, v[0], v[1], v[2]) for ssid, v in best.items()],
                  key=lambda x: -x[1])


def start_scan():
    out = _wpa("scan")
    return out is not None and "OK" in (out or "")


def connect_open(ssid):
    """连一个开放网络（无密码）：add_network -> 设置 ssid/key_mgmt -> 启用 -> 保存。"""
    out = _wpa("add_network")
    m = re.search(r"(\d+)", out or "")
    if not m:
        return False, "add_network 失败：%s" % (out or "").strip()[:40]
    nid = m.group(1)
    for cmd in (("set_network", nid, "ssid", '"%s"' % ssid),
                ("set_network", nid, "key_mgmt", "NONE"),
                ("enable_network", nid),
                ("select_network", nid),
                ("save_config",)):
        r = _wpa(*cmd)
        if r is not None and "FAIL" in r:
            return False, "%s 失败：%s" % (cmd[0], r.strip()[:40])
    return True, "正在连接 %s（开放网络）" % ssid


def connect_saved(ssid):
    """连已保存的网络（有密码的走这条，不用重输）。"""
    for nid, name in list_networks():
        if name == ssid:
            _wpa("enable_network", str(nid))
            r = _wpa("select_network", str(nid))
            if r is not None and "FAIL" in r:
                return False, "select_network 失败"
            return True, "正在连接已保存的 %s" % ssid
    return False, "没有保存过 %s" % ssid


def connect_psk(ssid, psk):
    """连一个新网络并设密码（psk 只写进去，不读回）。"""
    out = _wpa("add_network")
    m = re.search(r"(\d+)", out or "")
    if not m:
        return False, "add_network 失败"
    nid = m.group(1)
    for cmd in (("set_network", nid, "ssid", '"%s"' % ssid),
                ("set_network", nid, "psk", '"%s"' % psk),
                ("enable_network", nid),
                ("select_network", nid),
                ("save_config",)):
        r = _wpa(*cmd)
        if r is not None and "FAIL" in r:
            return False, "%s 失败：%s" % (cmd[0], r.strip()[:40])
    return True, "正在连接 %s（已保存密码）" % ssid


def wps_pbc(note=None):
    """WPS 按钮配对：让用户在路由器上按 WPS（适合 6 键设备，不用输密码）。"""
    r = _wpa("wps_pbc")
    if r is None:
        return False, "没有 wpa_cli"
    if "FAIL" in r:
        return False, "WPS 失败：%s" % r.strip()[:40]
    return True, "请在 2 分钟内按路由器上的 WPS 按钮"


def disconnect():
    r = _wpa("disconnect")
    if r is None:
        return False, "没有 wpa_cli"
    return (not ("FAIL" in r)), ("已断开" if "FAIL" not in r else r.strip()[:40])


def forget(ssid):
    for nid, name in list_networks():
        if name == ssid:
            r = _wpa("remove_network", str(nid))
            _wpa("save_config")
            return (r is not None and "FAIL" not in r), "已删除 %s" % ssid
    return False, "没找到 %s" % ssid
