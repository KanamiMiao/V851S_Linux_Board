#!/bin/sh
# usbmode.sh —— USB 口模式切换（意图开关 PD19 / mux 驱动 PF6 / 角色 usbc0）
#
# 硬件约定（2026-09-23 与用户确认，详见 README「USB 模式」一节）：
#   PD19 (gpio115) = USB_CTRL   用户开关：0 = 设备(默认) 1 = 主机（100k 下拉到地）
#   PF6  (gpio166) = USB_SELECT 驱动 SGM7222 的 S：S=0 通 Type-C(设备侧) S=1 通 USB-A(主机侧)
#   S 脚 100k 下拉 → 上电/复位时 PF6 是高阻 → S=0 → 通 Type-C
#                   → **FEL/刷机/救砖永远可用**（这条是硬件的底线，别动那颗电阻）
#
# 为什么不用 `echo device > .../usbc0/usb_device`：
#   那个节点是 0400 **只读**（device_chose/host_chose 挂在 show 上），写必然 EACCES；
#   驱动把"读"当动作。所以本脚本用 `cat .../usb_device` 或写 `otg_role`(0644)。
#
# 严格顺序（避免"软硬不一致"窗口）：
#   停 adbd → 控制器 null（松手）→ 翻 PF6（此刻总线空闲）→ 设角色 → 自检 → 起 adbd
#   失败 → 重做一次 → 仍失败 → 提示（USBMODE_ALLOW_REBOOT=1 才软重启）
#
# ★★纪律：双引号字符串里**绝不写反引号** —— 反引号是命令替换，会被真的执行。
#   2026-10-18 夜事故：log "   ⇒ 请执行 `usbmode reboot`（…）" ⇒ 每次 host 位开机都真的执行
#   `usbmode reboot`（sync; sleep 2; reboot）⇒ 无限重启（板上日志出现 12 次）。
#   提示文字一律用**单引号**：log '   ⇒ 请执行 usbmode reboot（…）'
#
# 用法：
#   usbmode.sh status          # 意图/开关/mux/角色/UDC 一致性一览
#   usbmode.sh device | host   # 切到指定模式（完整顺序 + 自检）
#   usbmode.sh sync            # 读 PD19 自动决定（拨完开关敲这条）
#   usbmode.sh apply           # 开机早期调用（等价 sync，日志少一点）
#   usbmode.sh watch           # ★自动跟随：常驻轮询 PD19，拨开关就切（S51usbwatch 后台起）
#   usbmode.sh reboot          # 兜底：重启由 S50usb 按开关配置（最可靠）
#   usbmode.sh null            # 排障：只让控制器松手、mux 不动
#
# ★2026-10-19 更正：**device → host 热切换已修好**（此前"不行/必须重启"的结论作废）
#   host → device : 可以（UDC 重新绑定即可，state 会到 configured）
#   device → host : 可以 —— 关键是**切角色前先把 ehci_enable/ohci_enable 写 0**（见 host_ctrl_reset）。
#                   不加这一步时，sunxi_usb_enable_ehci() 因 sunxi_ehci->probe==1 直接返回
#                   "ERR: sunxi_ehci is already enable" ⇒ usb_add_hcd() 不执行 ⇒ root hub 不扫端口。
#                   （这才是以前"device→host 必须重启"的真因，不是"控制器不能重新实例化"。）
#   `usbmode reboot` 仍是最稳的路径（拨开关 → 重启），但不再是唯一办法。
#
# 环境变量（host 侧单测也用这些覆盖）：
#   USBMODE_USBC0        默认 /sys/devices/platform/soc/usbc0
#   USBMODE_GPIO_MODE    sw|sys（默认自动探测）
#   USBMODE_SW_ROOT      默认 /sys/class/gpio_sw
#   USBMODE_GPIO_ROOT    默认 /sys/class/gpio
#   USBMODE_PIN_CTRL     默认 PD19（意图开关）
#   USBMODE_PIN_SELECT   默认 PF6 （mux 选择）
#   USBMODE_DRYRUN=1     只打印、不写
#   USBMODE_ALLOW_REBOOT=1  自检失败时允许软重启（默认关，避免意外重启）
#   USBMODE_SELECT_INVERT=1 翻转 mux 极性（默认 0；有的板子实测 S=0 才是 USB-A —
#                           用 tools/usb_mux_probe.sh 实测确认后再改，别乱设）
#   USBMODE_WIFI_KICK=0   切到 host 后不补跑 WiFi 拉起（默认 1 = 补跑）
#   USBMODE_WIFI_INIT     默认 /etc/init.d/S98wifi
#   USBMODE_WIFI_WAIT     等 wlan0 出现的最长秒数（默认 60）
#   USBMODE_HINT_HOTSWITCH  1 = 打印"device→host 热切换不可靠"提示（默认 1；开机路径 S50usb 传 0）
#   USBMODE_ROLE_TIMEOUT  写 otg_role 最多等几秒（默认 5；板上 busybox 没有 timeout，自己守护）
#   USBMODE_HCI_DIR       主机控制器 sysfs 根（默认 /sys/devices/platform/soc；单测覆盖）
#   USBMODE_HOST_WAIT     手动切 host 后等设备枚举的秒数（默认 3）
#   USBMODE_LOCK_DIR      mkdir 互斥锁目录（默认 /tmp/usbmode.lock；板上 flock 不可用）
#   USBMODE_LOCK_WAIT     手动命令等锁的秒数（默认 10）
#   USBMODE_LOCK_FILE     存在则 watch 忽略开关（默认 /mnt/UDISK/gui/usb_lock）
#   USBMODE_WATCH_SLEEP   watch 采样间隔秒（默认 1；板上 sleep 不吃小数）
#   USBMODE_WATCH_DEBOUNCE 连续几次一致才动作（默认 2）
#   USBMODE_WATCH_COOLDOWN 切换成功后冷却几拍（默认 3）
#   USBMODE_WATCH_RETRY_WAIT 失败后等几秒重试（默认 10）
#   USBMODE_WATCH_RETRY_MAX  连续失败几次后放弃（默认 3）
#   USBMODE_WATCH_MAX     >0 = 循环几次后退出（默认 0 不限；单测用）
#   USBMODE_WATCH_PID     watch 的 pid 文件（默认 /tmp/usbmode-watch.pid）
#   USBMODE_WATCH_INTENT_SEQ  单测钩子："1,0,1" 按序回放意图（不读真 GPIO）
set -u

USBC0=${USBMODE_USBC0:-/sys/devices/platform/soc/usbc0}
USBDEV=${USBMODE_USBDEV:-/sys/bus/usb/devices}   # host 侧设备列表（单测可覆盖）
UDC_DIR=${USBMODE_UDC_DIR:-/sys/class/udc}   # host 单测可指到假目录
SW_ROOT=${USBMODE_SW_ROOT:-/sys/class/gpio_sw}
GPIO_ROOT=${USBMODE_GPIO_ROOT:-/sys/class/gpio}
TRACEF=${USBMODE_TRACE:-}                    # 设了就按顺序记录动作（单测断言顺序用）
PIN_CTRL=${USBMODE_PIN_CTRL:-PD19}      # USB_CTRL：用户意图
PIN_SELECT=${USBMODE_PIN_SELECT:-PF6}   # USB_SELECT：mux S
DRYRUN=${USBMODE_DRYRUN:-0}
ALLOW_REBOOT=${USBMODE_ALLOW_REBOOT:-0}
HINT_HOTSWITCH=${USBMODE_HINT_HOTSWITCH:-1}   # 1=打印"热切换不可靠"提示；开机路径传 0（别刷日志，也别让它变成跳转）
ROLE_TIMEOUT=${USBMODE_ROLE_TIMEOUT:-5}       # 写 otg_role 最多等几秒（busybox 没 timeout，自己守护）
SEL_INVERT=${USBMODE_SELECT_INVERT:-0}   # 1 = 翻转 mux S 的极性（见 tools/usb_mux_probe.sh）
HCI_DIR=${USBMODE_HCI_DIR:-/sys/devices/platform/soc}   # 主机控制器 sysfs 根（单测可覆盖）
HOST_WAIT=${USBMODE_HOST_WAIT:-3}        # 手动切 host 后等设备枚举的秒数
WIFI_KICK=${USBMODE_WIFI_KICK:-1}        # 切到 host 后补跑一次 WiFi 拉起（默认开）
WIFI_INIT=${USBMODE_WIFI_INIT:-/etc/init.d/S98wifi}
WIFI_WAIT=${USBMODE_WIFI_WAIT:-60}       # 等 wlan0 出现的最长秒数
WIFI_LOG=${USBMODE_LOG:-/mnt/UDISK/v851s_ui.log}
WLAN_DIR=${USBMODE_WLAN_DIR:-/sys/class/net/wlan0}   # 主机单测可指到假目录
G=${USBMODE_GADGET:-/sys/kernel/config/usb_gadget/g1}   # configfs gadget（单测可指到假目录）
ADBD_LOG=${USBMODE_ADBD_LOG:-/mnt/UDISK/adbd.log}       # adbd 的输出（排查 -19 要看这里）
# ---- 自动跟随 watch（2026-10-19 用户确认方案 ③：拨开关就切）----
LOCK_DIR=${USBMODE_LOCK_DIR:-/tmp/usbmode.lock}          # mkdir 原子锁（板上 flock 实测不可用）
LOCK_WAIT=${USBMODE_LOCK_WAIT:-10}                       # 手动命令等锁最多几秒
LOCK_HOLD=${USBMODE_LOCK_FILE:-/mnt/UDISK/gui/usb_lock}  # 存在 → 忽略开关（调试时锁定当前模式）
WATCH_SLEEP=${USBMODE_WATCH_SLEEP:-1}                    # 采样间隔（板上 sleep 不吃小数）
WATCH_DEBOUNCE=${USBMODE_WATCH_DEBOUNCE:-2}              # 连续几次一致才算稳定
WATCH_COOLDOWN=${USBMODE_WATCH_COOLDOWN:-3}              # 切换成功后冷却几拍（防连环切）
WATCH_RETRY_WAIT=${USBMODE_WATCH_RETRY_WAIT:-10}         # 切换失败后等几秒再试
WATCH_RETRY_MAX=${USBMODE_WATCH_RETRY_MAX:-3}            # 连续失败几次后放弃（等开关再变）
WATCH_MAX=${USBMODE_WATCH_MAX:-0}                        # >0 = 循环几次后退出（单测用）
WATCH_PID=${USBMODE_WATCH_PID:-/tmp/usbmode-watch.pid}   # S51usbwatch 写的 pid 文件

log() { echo "usbmode: $*"; }
die() { echo "usbmode: $*" >&2; exit 1; }
# 动作轨迹（只在 USBMODE_TRACE 有值时启用）：单测用来断言"顺序"而不是只看结果
trace() { [ -n "$TRACEF" ] && echo "$*" >> "$TRACEF"; return 0; }

# ---------- 互斥锁（mkdir 的原子性）----------
# ★板上 busybox 的 flock 是坏的：`flock -n 9` → `flock: (null): Function not implemented`
#   （2026-10-19 实测）⇒ 不能用 flock，改用 mkdir（POSIX 原子）+ pid 文件 + 僵尸回收。
lock_acquire() {   # 0 = 拿到；1 = 有人持有
    _lk_dir=$(dirname "$LOCK_DIR" 2>/dev/null)
    [ -n "$_lk_dir" ] && [ -d "$_lk_dir" ] || mkdir -p "$_lk_dir" 2>/dev/null
    [ -f "$LOCK_DIR" ] && rm -f "$LOCK_DIR" 2>/dev/null    # 防止残留文件卡死
    _lk_i=0
    while [ "$_lk_i" -lt 2 ]; do
        if mkdir "$LOCK_DIR" 2>/dev/null; then
            echo $$ > "$LOCK_DIR/pid" 2>/dev/null
            return 0
        fi
        # 僵尸锁：持锁进程已经不在了 ⇒ 回收一次再抢
        _lk_p=$(cat "$LOCK_DIR/pid" 2>/dev/null)
        if [ -n "$_lk_p" ] && ! kill -0 "$_lk_p" 2>/dev/null; then
            rm -rf "$LOCK_DIR" 2>/dev/null
        fi
        _lk_i=$((_lk_i + 1))
    done
    return 1
}
lock_release() { rm -rf "$LOCK_DIR" 2>/dev/null; return 0; }

# 手动命令用：最多等 LOCK_WAIT 秒（watch 正在切换时才几秒，别让用户吃闭门羹）
lock_acquire_wait() {
    _lw=0
    while [ "$_lw" -lt "$LOCK_WAIT" ]; do
        lock_acquire && return 0
        sleep 1; _lw=$((_lw + 1))
    done
    return 1
}

with_lock() {   # $@ = 要执行的函数/命令
    if lock_acquire_wait; then
        "$@"; _wrc=$?
        lock_release
        return $_wrc
    fi
    log "另一个 usbmode 正在切换（$LOCK_DIR 被占用 ${LOCK_WAIT}s）→ 本次跳过"
    return 1
}

# ---------- GPIO 小工具（busybox ash 兼容，不用 bash 数组）----------
# 引脚名 -> 全局 gpio 号：PD19 -> 3*32+19 = 115；PF6 -> 5*32+6 = 166
pin_num() {
    case "$1" in
        PA*) b=0 ;; PB*) b=1 ;; PC*) b=2 ;; PD*) b=3 ;;
        PE*) b=4 ;; PF*) b=5 ;; PG*) b=6 ;; PH*) b=7 ;;
        PL*) b=8 ;; *) return 1 ;;
    esac
    p=$(echo "$1" | sed 's/^P[A-Z]*//')
    case "$p" in ''|*[!0-9]*) return 1 ;; esac
    echo $((b * 32 + p))
}

# 后端探测：Allwinner 的 /sys/class/gpio_sw/PD19/{direction,data} 优先，
# 退到内核标准 /sys/class/gpio/export + gpioN/{direction,value}（CONFIG_GPIO_SYSFS=y 已确认）
gpio_mode() {
    if [ -n "${USBMODE_GPIO_MODE:-}" ]; then echo "$USBMODE_GPIO_MODE"; return; fi
    [ -d "$SW_ROOT" ] && { echo sw; return; }
    [ -d "$GPIO_ROOT" ] && { echo sys; return; }
    echo none
}

gpio_path() {   # $1=引脚名  ->  该引脚的目录；失败非 0
    case "$(gpio_mode)" in
        sw)  echo "$SW_ROOT/$1" ;;
        sys) echo "$GPIO_ROOT/gpio$(pin_num "$1")" ;;
        *)   return 1 ;;
    esac
}

gpio_prepare() {   # 确保 sys 后端已 export；幂等
    [ "$(gpio_mode)" = sys ] || return 0
    d=$(gpio_path "$1") || return 1
    if [ ! -d "$d" ]; then
        n=$(pin_num "$1") || return 1
        [ "$DRYRUN" = 1 ] && { log "dryrun: export $n"; return 0; }
        echo "$n" > "$GPIO_ROOT/export" 2>/dev/null
        # ★busybox 的 sleep **不吃小数**（板上实测 "sleep: invalid number '0.05'"）→ 优先 usleep
        usleep 50000 2>/dev/null || sleep 1
    fi
    return 0
}

gpio_out() {   # $1=引脚名 $2=电平(0/1)
    _p=$(gpio_path "$1") || { log "GPIO 不可用（$1）：跳过"; return 1; }
    if [ "$DRYRUN" = 1 ]; then log "dryrun: $1=$2"; return 0; fi
    gpio_prepare "$1"
    case "$(gpio_mode)" in
        sw)  echo out > "$_p/direction" 2>/dev/null; echo "$2" > "$_p/data" 2>/dev/null ;;
        sys) echo out > "$_p/direction" 2>/dev/null; echo "$2" > "$_p/value" 2>/dev/null ;;
    esac
    return 0
}

gpio_in() {    # 回显电平；读不到回显空 —— ★会把这个引脚改成**输入**
    _p=$(gpio_path "$1") || { echo ""; return; }
    gpio_prepare "$1"
    case "$(gpio_mode)" in
        sw)  echo in > "$_p/direction" 2>/dev/null; cat "$_p/data" 2>/dev/null ;;
        sys) echo in > "$_p/direction" 2>/dev/null; cat "$_p/value" 2>/dev/null ;;
    esac
}

# ★2026-10-18 事故：用 gpio_in 读 PF6 会把 mux 的 S 脚改成**输入**（高阻 → 100k 下拉 → 0
#   → mux 悄悄退回 Type-C，WiFi 当场掉线）。读输出引脚一律用 gpio_peek（只 cat，不动 direction）。
gpio_peek() {  # 只读电平，不改 direction；读不到回显空
    _p=$(gpio_path "$1") || { echo ""; return; }
    gpio_prepare "$1"
    case "$(gpio_mode)" in
        sw)  cat "$_p/data" 2>/dev/null ;;
        sys) cat "$_p/value" 2>/dev/null ;;
    esac
}

gpio_dir() {   # 引脚当前 direction（out/in）；读不到回显空
    _p=$(gpio_path "$1") || { echo ""; return; }
    cat "$_p/direction" 2>/dev/null | tr -d '\r\n'
}


# 机械开关防抖：连读 3 次一致才算数（不一致就再读一轮，最多 3 轮）
# ★2026-10-19：板上**没有 usleep**，原来的 `usleep 50000 || sleep 1` 退化成每次 sleep 1s
#   ⇒ 一次 gpio_in_stable 要 2 秒（最坏 6 秒），`usbmode status` 看起来像卡住。
#   有 usleep 就隔 50ms；没有就背靠背连读（sysfs 每次读本身也有几十 µs~ms，够过滤触点抖动，
#   真正的慢速去抖交给 watch 的"连续 N 秒一致"）。
gpio_in_stable() {
    _i=0
    while [ "$_i" -lt 3 ]; do
        _a=$(gpio_in "$1")
        if usleep 50000 2>/dev/null; then
            _b=$(gpio_in "$1"); usleep 50000 2>/dev/null; _c=$(gpio_in "$1")
        else
            _b=$(gpio_in "$1"); _c=$(gpio_in "$1")
        fi
        if [ -n "$_a" ] && [ "$_a" = "$_b" ] && [ "$_b" = "$_c" ]; then echo "$_a"; return 0; fi
        _i=$((_i + 1))
    done
    echo "$_c"
}

# ---------- USB 角色 ----------
usb_role_get() { cat "$USBC0/otg_role" 2>/dev/null | tr -d '\r\n'; }
udc_list()     { ls "$UDC_DIR" 2>/dev/null | tr '\n' ' '; }
udc_state() {   # 第一个 UDC 的状态：not attached/powered/default/addressed/configured
    _n=$(ls "$UDC_DIR" 2>/dev/null | sed -n 1p)
    [ -n "$_n" ] && cat "$UDC_DIR/$_n/state" 2>/dev/null
}

# 切角色：otg_role 是 0644（可写）；写不动就退回"读即动作"的老节点
usb_role_set() {   # $1 = null|usb_host|usb_device
    _want=$1
    if [ "$DRYRUN" = 1 ]; then log "dryrun: role=$_want"; return 0; fi
    if [ -w "$USBC0/otg_role" ]; then
        echo "$_want" > "$USBC0/otg_role" 2>/dev/null && return 0
    fi
    case "$_want" in
        null)       cat "$USBC0/usb_null"   >/dev/null 2>&1 && return 0 ;;
        usb_host)   cat "$USBC0/usb_host"   >/dev/null 2>&1 && return 0 ;;
        usb_device) cat "$USBC0/usb_device" >/dev/null 2>&1 && return 0 ;;
    esac
    return 1
}

# 角色写入守护：内核 null_chose()/host_chose() 那条路径里有
#   `while (!thread_stopped_flag) msleep(1000);`（**没有上限**），开机早期调用有可能不返回；
#   板上 busybox **没有 timeout**（CONFIG_TIMEOUT is not set）⇒ 只能自己起后台 + 计时，
#   最多等 $ROLE_TIMEOUT 秒就继续往下走。**开机卡死 = 用户看到"反复重启"/黑屏**，绝不能赌。
role_set_guarded() {   # $1 = null|usb_host|usb_device
    if [ "$DRYRUN" = 1 ]; then usb_role_set "$1"; return 0; fi
    ( usb_role_set "$1" ) &
    _rp=$!
    _n=0
    while [ "$_n" -lt $((ROLE_TIMEOUT * 10)) ]; do
        kill -0 "$_rp" 2>/dev/null || { wait "$_rp" 2>/dev/null; return 0; }
        if usleep 100000 2>/dev/null; then _n=$((_n + 1)); else sleep 1; _n=$((_n + 10)); fi
    done
    log "⚠️ 写 otg_role=$1 超过 ${ROLE_TIMEOUT}s 没返回（内核 null_chose 卡住？）→ 不拖死 rcS，继续往下走"
    return 1
}

adbd_stop() {
    [ "$DRYRUN" = 1 ] && { log "dryrun: stop adbd"; return 0; }
    killall adbd 2>/dev/null
    _i=0
    while [ "$_i" -lt 20 ]; do ps | grep -q '[a]dbd' || break; usleep 100000 2>/dev/null || sleep 1; _i=$((_i + 1)); done
    return 0
}

adbd_start() {   # ★必须在 gadget_bind 之前调用（adbd 打开 ep0 后 FunctionFS 才 ACTIVE）
    [ "$DRYRUN" = 1 ] && { log "dryrun: start adbd"; return 0; }
    # ★2026-10-18 实测：这块板的 busybox **没有 `command` 内建**（`command: not found`），
    #   所以不能用 `command -v adbd`；而且 adbd 在 **/bin/adbd**（/usr/bin 里没有）。
    _bin=""
    for _p in /bin/adbd /usr/bin/adbd /sbin/adbd /usr/sbin/adbd; do
        [ -x "$_p" ] && { _bin=$_p; break; }
    done
    if [ -z "$_bin" ]; then
        log "没有 adbd（找过 /bin /usr/bin /sbin /usr/sbin）（跳过）"; return 0
    fi
    _ap=$(pidof adbd 2>/dev/null)
    if [ -n "$_ap" ]; then
        log "adbd 已在运行（pid $_ap）"; return 0
    fi
    mkdir -p "$(dirname "$ADBD_LOG")" 2>/dev/null
    # ★ ADB_TRANSPORT_PORT=5555：无线 ADB 的关键。
    #   不加时 adbd 只走 USB FunctionFS，HUB/host 模式下 5555 不监听；
    #   加上后 host 模式也会监听 0.0.0.0:5555（实测可用，VmRSS 约 580KB）。
    ADB_TRANSPORT_PORT=5555 "$_bin" >>"$ADBD_LOG" 2>&1 &
    sleep 1
    if [ -z "$(pidof adbd 2>/dev/null)" ]; then
        log "adbd 启动后立刻退出（看 $ADBD_LOG）"; return 1
    fi
    return 0
}

# device 模式的 gadget（与 tools/usb_adb.sh 同一套：adbd 需要 ffs.adb + 绑定 UDC）
# ★★ 2026-10-18 现场定位（ADB 一直不通的真因）：
#   原来这里最后一句就是 `echo $_udc > UDC`，但那时 adbd **还没**打开 /dev/usb-ffs/adb/ep0
#   ⇒ ffs_func_bind() 返回 -ENODEV(-19) ⇒ dmesg `ffs_data_put(): freeing`
#   ⇒ adbd 随后打开 ep0 失败**直接退出** ⇒ UDC 永远 `not attached`。
#   正确顺序：prepare（只建节点/挂 ffs）→ adbd_start（FunctionFS 变 ACTIVE）→ bind（写 UDC）。
gadget_bound() {   # 已经绑到 UDC 了吗
    [ -n "$(cat "$G/UDC" 2>/dev/null)" ]
}

gadget_prepare() {   # 建 configfs 节点 + 挂 functionfs；**不绑定**
    [ "$DRYRUN" = 1 ] && { log "dryrun: gadget prepare"; return 0; }
    [ -d /sys/kernel/config/usb_gadget ] || {
        mkdir -p /sys/kernel/config 2>/dev/null
        mount -t configfs none /sys/kernel/config 2>/dev/null
    }
    mkdir -p "$G/strings/0x409" "$G/configs/c.1/strings/0x409" \
             "$G/functions/ffs.adb" /dev/usb-ffs/adb 2>/dev/null
    echo 0x18d1 > "$G/idVendor" 2>/dev/null
    echo 0xD002 > "$G/idProduct" 2>/dev/null
    echo Allwinner > "$G/strings/0x409/manufacturer" 2>/dev/null
    echo Tina > "$G/strings/0x409/product" 2>/dev/null
    echo 20080411 > "$G/strings/0x409/serialnumber" 2>/dev/null
    echo 0xc0 > "$G/configs/c.1/bmAttributes" 2>/dev/null
    echo 500 > "$G/configs/c.1/MaxPower" 2>/dev/null
    [ -e "$G/configs/c.1/ffs.adb" ] || ln -s "$G/functions/ffs.adb" "$G/configs/c.1/ffs.adb" 2>/dev/null
    grep -q " /dev/usb-ffs/adb " /proc/mounts 2>/dev/null \
        || mount -t functionfs adb /dev/usb-ffs/adb/ 2>/dev/null
    return 0
}

gadget_bind() {   # 写 UDC 并确认真的绑上（adbd 可能还没就绪 → 重试 ~6s）
    [ "$DRYRUN" = 1 ] && { log "dryrun: gadget bind"; return 0; }
    _udc=$(ls "$UDC_DIR" 2>/dev/null | sed -n 1p)
    if [ -z "$_udc" ]; then
        log "gadget: 没有 UDC（&udc 没开？）"
        return 1
    fi
    _i=0
    while [ "$_i" -lt 20 ]; do
        echo "$_udc" > "$G/UDC" 2>/dev/null
        if [ "$(cat "$G/UDC" 2>/dev/null)" = "$_udc" ]; then
            log "gadget 已绑定 UDC=$_udc"
            return 0
        fi
        usleep 300000 2>/dev/null || sleep 1
        _i=$((_i + 1))
    done
    log "gadget: 绑定 UDC 失败（adbd 没打开 ep0？看 $ADBD_LOG）"
    return 1
}

gadget_down() {   # 解绑（保留 function/mount，下次绑得更快）
    [ "$DRYRUN" = 1 ] && return 0
    [ -e "$G/UDC" ] && echo "" > "$G/UDC" 2>/dev/null
    return 0
}

# "实际已经是 host"：**只数真正的设备**（1-1、1-1.1 …）。
# ★2026-10-18 现场抓到：原来数 `/sys/bus/usb/devices` 的总条目并 `>2`，但**两个 root hub 自己就占 4 条**
#   （usb1 / 1-0:1.0 / usb2 / 2-0:1.0）⇒ 在 device 模式下也被判成"已枚举"✗
#   ⇒ 切 host 时误以为"角色滞后"、跳过控制器切换 → mux 翻到 USB-A，但 EHCI 没起来（hub/WiFi 全无）。
host_count() {
    ls "$USBDEV" 2>/dev/null | grep -cE '^[0-9]+-[0-9]+$'
}
host_already_ok() {
    [ "$(host_count)" -gt 0 ]
}

# ---------- 主机控制器"真·重启"（device→host 热切的关键，2026-10-19 实锤）----------
# BSP 的 host_chose() 在 device→host 时**不会**先 disable 主机控制器：
#   do_usb_role_null() 只处理 insmod 标志，先把 msg 清零 ⇒ hw_rmmod_host 被丢掉。
# 于是 sunxi_usb_enable_ehci() 看到 sunxi_ehci->probe==1，直接
#   "ERR: sunxi_ehci is already enable, can not enable again" 返回
# ⇒ **usb_add_hcd() 没执行** ⇒ root hub 不重新扫端口 ⇒ hub/WiFi 不回来（表观"热切换不可用"）。
# 修法：先把 ehci_enable/ohci_enable 写成 0（驱动会真的 usb_remove_hcd() 并把 probe 置 0），
#       随后切角色（role=usb_host）就会走完整的 enable→insmod→usb_add_hcd 路径。
# 实测（2026-10-19，device→host）：0 之后切 host，dmesg 立刻出现
#   `usb 1-1: new high-speed USB device` + `hub 1-1: 1.0: 4 ports detected` ⇒ hub+WiFi 回来 ✓
host_ctrl_reset() {
    _n=0
    for _p in "$HCI_DIR"/*.ehci*-controller "$HCI_DIR"/*.ohci*-controller; do
        [ -d "$_p" ] || continue
        for _a in ehci_enable ohci_enable; do
            [ -w "$_p/$_a" ] || continue
            if [ "$DRYRUN" = 1 ]; then
                log "dryrun: ${_p##*/}/$_a = 0"
            else
                echo 0 > "$_p/$_a" 2>/dev/null
            fi
            trace "ctrl_off:$_a"
            _n=$((_n + 1))
        done
    done
    if [ "$_n" -gt 0 ]; then
        trace "ctrl_reset"
        [ "$DRYRUN" != 1 ] && sleep 1     # 给 usb_remove_hcd()/关时钟留一点时间
    fi
    return 0
}


# ---------- 自检 ----------
check_mode() {   # $1 = device|host ；回 0 = 通过
    _w=$1
    if [ "$DRYRUN" = 1 ]; then log "dryrun: 自检 $_w（跳过）"; return 0; fi
    _r=$(usb_role_get)
    case "$_w" in
        device)
            [ "$_r" = "usb_device" ] || { log "自检✗ 角色=$_r（期望 usb_device）"; return 1; }
            if [ -z "$(udc_list)" ]; then
                log "自检✗ /sys/class/udc 为空 —— 内核 &udc 还没开（要烧带 dts 补丁的镜像）"
                return 1
            fi
            # ★2026-10-18：有 UDC ≠ ADB 能用 —— 必须确认 gadget 真的绑上了
            if ! gadget_bound; then
                log "自检✗ gadget 没绑 UDC（adbd 未就绪？正确顺序：adbd 先起、再绑，见 tools/S50usb）"
                return 1
            fi
            _st=$(udc_state)
            [ "$_st" = "not attached" ] && \
                log "注意：UDC=$(cat "$G/UDC" 2>/dev/null) 但 state=not attached（没插主机/线？）"
            ;;
        host)
            if [ "$_r" != "usb_host" ]; then
                # 实测（2026-09-23，2.0 板）：otg_role 会是 `null`，而 hub/键鼠其实**已经枚举正常**
                # （驱动里的角色变量会滞后）→ 所以"角色不符但已有 USB 设备"也按通过处理，免得误报。
                # ★2026-10-18：这里必须用 host_count（只数真设备），不能用总条目数（root hub 占 4 条）。
                if [ "$(host_count)" -gt 0 ]; then
                    log "注意：otg_role=$_r 但已枚举到 $(host_count) 个 USB 设备 → 按 host 正常处理"
                else
                    log "自检✗ 角色=$_r（期望 usb_host，且没枚举到 USB 设备）"
                    return 1
                fi
            fi
            ;;
    esac
    return 0
}

# ---------- WiFi 兜底拉起（2026-10-11 现场实测）----------
# 为什么需要：启动顺序是 S98wifi(S98) → S99gui(S99)，而 **USB host 模式（otg_role + mux）
#   是 S99gui 里 `usbmode apply` 才切过去的** ⇒ S98wifi 跑的时候 wlan0 还不存在 ✗
#   ⇒ 日志里那句 “S98wifi: 等了 15 秒还没有 wlan0 … → 跳过”，开机永远没有 WiFi；
#   实测 wlan0（0bda:8179 RTL8188EUS，经 1a40:0101 的 4 口 HS hub）要到 **~31s** 才枚举出来 ✓。
# 做法：切到 host 之后**后台**等 wlan0（最多 $WIFI_WAIT 秒）再补跑一次 S98wifi ✓
#   幂等：S98wifi 自己有 IP 就不动现有连接、没配 AP 就跳过 ✓（在主机/单测环境不会命中）
wifi_kick() {
    [ "$DRYRUN" = 1 ] && return 0
    [ "$WIFI_KICK" = 1 ] || return 0
    [ -f "$WIFI_INIT" ] || return 0          # 板上才有这个脚本；主机单测会直接跳过
    (
        _i=0
        while [ "$_i" -lt "$WIFI_WAIT" ]; do
            [ -d "$WLAN_DIR" ] && break
            usleep 1000000 2>/dev/null || sleep 1
            _i=$((_i + 1))
        done
        if [ -d "$WLAN_DIR" ]; then
            echo "usbmode: 见到 wlan0（等了 ${_i}s）→ 补跑 $WIFI_INIT start" >>"$WIFI_LOG" 2>/dev/null
            sh "$WIFI_INIT" start >>"$WIFI_LOG" 2>&1
        else
            echo "usbmode: 等了 ${WIFI_WAIT}s 仍没有 wlan0（WiFi 模块没枚举出来？）→ 不补跑" >>"$WIFI_LOG" 2>/dev/null
        fi
    ) >/dev/null 2>&1 &
    return 0
}

# ---------- 主流程（严格顺序，最多重试 1 次）----------
set_mode() {   # $1 = device|host
    want=$1
    case "$want" in
        device) sel=0; want_role=usb_device ;;
        host)   sel=1; want_role=usb_host ;;
        *)      die "未知模式：$want（用 device|host|sync|status）" ;;
    esac
    # mux 极性：历史约定是 S=0→Type-C / S=1→USB-A；但**实测有的板子相反**
    # （2026-10-11：PF6=0 时 hub+WiFi 反而枚举得好好的）⇒ 用 usb_mux_probe.sh 实测后，
    # 若确为反的，就在 /etc 或调用处设 USBMODE_SELECT_INVERT=1 ✓（默认不翻转，保持历史行为）
    [ "$SEL_INVERT" = 1 ] && sel=$(( 1 - sel ))

    _cur=$(usb_role_get)
    # ★★2026-10-19：device → host 热切曾经"必失败"，根因已定位（dmesg 实锤）：
    #   BSP 的 host_chose() 在 device→host 时**不会**先 disable 主机控制器
    #   （do_usb_role_null() 只处理 insmod 标志，hw_rmmod_host 被 memset 掉了），
    #   于是 sunxi_usb_enable_ehci() 看到 sunxi_ehci->probe==1 就直接
    #   "ERR: sunxi_ehci is already enable, can not enable again" 返回
    #   ⇒ **usb_add_hcd() 根本没执行** ⇒ root hub 不重新扫端口 ⇒ hub/WiFi 不回来。
    #   修法见 host_ctrl_reset()：切角色前先写 ehci_enable/ohci_enable=0 把控制器真正拆掉。
    # ★必须用 gpio_peek（只 cat，不改 direction）：gpio_in 会把 PF6 变成**输入**，
    #   读完 S 脚就高阻 → 100k 下拉 → mux 退回 Type-C（2026-10-18 踩过：status 一跑 WiFi 就掉）。
    _nowsel=$(gpio_peek "$PIN_SELECT")

    # ★★ 2026-10-18 三处顺序修正（都有现场依据）：
    #   ① **先翻 mux、再动控制器**：mux 是纯 GPIO；先翻过去，控制器不用为了"翻线"被拆一次。
    #      开机时内核默认角色就是 usb_host（DT usb_port_type=1），只补 mux 就能让 hub 立刻枚举
    #      ——这正是"开机要等 S99 才有 WiFi"的根因。
    #   ② **角色已经是目标就绝不碰控制器**：`null → host` 会 usb_remove_hcd()+usb_add_hcd()，
    #      2026-09-24 就是这样把键盘/USB 网卡踢下线且没自己回来（那条事故链）。
    #   ③ **device 必须先起 adbd 再绑 UDC**：否则 ffs_func_bind() 返回 -19、
    #      ffs_data_put(): freeing → adbd 打开 ep0 失败退出 → UDC 永远 not attached。
    # ★direction 不是 out（= 高阻/输入）时，**即使电平恰好等于目标也要重写一次**：
    #   否则引脚一直是高阻，只是靠 100k 下拉"碰巧"读到目标值，mux 其实不受控。
    _ndir=$(gpio_dir "$PIN_SELECT")
    if [ "$_ndir" != "out" ] || { [ -n "$_nowsel" ] && [ "$_nowsel" != "$sel" ]; }; then
        trace "mux:${PIN_SELECT}=$sel"
        gpio_out "$PIN_SELECT" "$sel"
        if [ "$sel" = 1 ]; then _muxname="USB-A/主机侧"; else _muxname="Type-C/设备侧"; fi
        if [ "$_ndir" != "out" ]; then
            log "mux ${PIN_SELECT}: 引脚是高阻（读到 ${_nowsel:-?}）→ 驱动为 $sel（$_muxname）"
        else
            log "mux ${PIN_SELECT}: $_nowsel → $sel（$_muxname）"
        fi
    fi

    _need_role=0
    if [ "$_cur" = "$want_role" ]; then
        log "角色已是 $want_role，不动 USB 控制器"
    elif [ "$want" = "host" ] && host_already_ok; then
        log "角色节点是滞后值（$_cur），但实际已是 host（已枚举 $(host_count) 个设备）→ 不动 USB 控制器"
    else
        _need_role=1
    fi

    if [ "$_need_role" = 1 ]; then
        _try=0
        while [ "$_try" -lt 2 ]; do
            _try=$((_try + 1))
            [ "$_try" -gt 1 ] && log "重试第 $_try 次…"
            trace "adbd_stop";   adbd_stop        # 1) 占用 UDC 的进程先放手
            trace "gadget_down"; gadget_down      # 2) 有则解绑（保留 ffs 挂载，下次更快）
            trace "role:null";   role_set_guarded null
            # ★3) 切回 host 前把主机控制器真正拆一次：否则 enable 会被 "already enable" 挡掉，
            #     usb_add_hcd() 不执行 ⇒ root hub 不扫端口（device→host 热切"必失败"的真因）
            if [ "$want" = "host" ]; then
                host_ctrl_reset
            fi
            trace "role:$want_role"; role_set_guarded "$want_role"
            [ "$(usb_role_get)" = "$want_role" ] && break
            log "第 $_try 次角色切换没生效（当前 $(usb_role_get)）"
        done
    fi

    # host：热切后 hub/WiFi 通常 1~2 秒才枚举出来（**只对手动路径**等；开机路径不等，保持快）
    if [ "$want" = "host" ] && [ "$HINT_HOTSWITCH" = 1 ] && [ "$DRYRUN" != 1 ]; then
        _i=0
        while [ "$_i" -lt "$HOST_WAIT" ] && [ "$(host_count)" -eq 0 ]; do
            sleep 1; _i=$((_i + 1))
        done
    fi

    # 3) device：gadget 必须真的就位（角色对 ≠ ADB 能用）—— 顺序 prepare → adbd → bind
    if [ "$want" = "device" ]; then
        if gadget_bound; then
            log "ADB gadget 已绑定（UDC=$(cat "$G/UDC" 2>/dev/null)）"
        else
            trace "gadget_prepare"; gadget_prepare
            trace "adbd_start";     adbd_start
            trace "gadget_bind";    gadget_bind || log "gadget 绑定失败（看 $ADBD_LOG）"
        fi
    fi

    if check_mode "$want"; then
        log "已切到 $want ✓（mux S=$sel 角色=$(usb_role_get)）"
        # host 模式也保持 adbd 常驻：WiFi + USB HUB 同时可用时，无线 ADB 仍然可用
        if [ "$want" = "host" ]; then
            trace "adbd_tcp"
            adbd_start
        fi
        if [ "$want" = "host" ] && [ "$HINT_HOTSWITCH" = 1 ] && [ "$(host_count)" -eq 0 ]; then
            # 2026-10-19 起：device→host 已经能热切（先 ehci_enable/ohci_enable=0 再切角色）。
            # 走到这里说明控制器/PHY 还是没起来（比如没插设备、或驱动异常）⇒ 才建议重启。
            log "⚠️ 角色已是 host，但 ${HOST_WAIT}s 内没枚举到设备（没插 hub/键盘，或控制器没起来）"
            # ★★这里**绝对不能**写反引号！双引号里的反引号 = 命令替换 ⇒ 真的去执行 reboot
            #   ⇒ 2026-10-18 夜里 host 位开机无限重启就是这两行造成的（日志里 12 次）。
            log '   ⇒ 若插着设备仍如此：usbmode reboot（拨好开关后重启，S50usb 会在开机时按开关配置）'
        fi
        [ "$want" = "host" ] && wifi_kick    # host 生效后补跑 WiFi 拉起（后台，不阻塞）
        return 0
    fi

    log "切到 $want 失败 ✗"
    # ★同样：单引号，绝不能是反引号（否则"提示"变成了"立刻重启"）
    log '提示：① 拨好开关后用 usbmode reboot（会重启，最可靠） ② 拔掉 USB 线重试 ③ 直接重启'
    log "     （PF6 复位为高阻 → mux 自动回 Type-C → 一定能刷机）"
    if [ "$ALLOW_REBOOT" = 1 ]; then
        log "USBMODE_ALLOW_REBOOT=1：同步文件系统后软重启"
        sync; sleep 1; reboot
    fi
    return 1
}

# ---------- 读"用户意图"（USB_CTRL / PD19）----------
intent_of() {   # $1 = 电平（0/1）→ device|host（尊重 USBMODE_CTRL_INVERT）
    if [ "${USBMODE_CTRL_INVERT:-0}" = 1 ]; then
        [ "$1" = 0 ] && echo host || echo device
    else
        [ "$1" = 0 ] && echo device || echo host
    fi
}

read_intent() {   # 去抖后读（status / sync / reboot 用）；读不到回空
    _v=$(gpio_in_stable "$PIN_CTRL")
    [ -n "$_v" ] || { echo ""; return; }
    intent_of "$_v"
}

# watch 轮询用：**单次采样且不改 direction**（gpio_peek）。
# ★PD19 是输入脚，用 peek 读不会像 gpio_in 那样每秒写一次 direction。
# ★★结果放在全局 RAW_INTENT 里，**不要用 `$(read_intent_raw)` 调用**：
#   命令替换是子 shell，里面的 _sq_i/计数器不会累加（2026-10-19 单测 16b 抓到的坑）。
# 单测钩子 USBMODE_WATCH_INTENT_SEQ="1,0,1"：按顺序回放（确定性测去抖，不依赖真 GPIO 时序）。
RAW_INTENT=""
read_intent_raw() {
    RAW_INTENT=""
    if [ -n "${USBMODE_WATCH_INTENT_SEQ:-}" ]; then
        _sq_i=${_sq_i:-0}
        _sq_v=$(echo "$USBMODE_WATCH_INTENT_SEQ" | cut -d, -f$((_sq_i + 1)) 2>/dev/null)
        _sq_i=$((_sq_i + 1))
        [ -n "$_sq_v" ] || return 0
        case "$_sq_v" in 0|1) RAW_INTENT=$(intent_of "$_sq_v") ;; *) RAW_INTENT="" ;; esac
        return 0
    fi
    _v=$(gpio_peek "$PIN_CTRL")
    [ -n "$_v" ] || return 0
    RAW_INTENT=$(intent_of "$_v")
}

do_sync() {       # 按 PD19 自动选（apply 也走这里）
    mine=$(read_intent)
    if [ -z "$mine" ]; then
        # ★2026-10-18：读不到意图时**什么都别做**。PF6 是 100k 下拉（高阻=S=0=Type-C），
        #   保持不动就一定能 FEL/刷机；乱猜成 host 会把 Type-C 的 D+/D- 断开（FEL 就没了）。
        log "读不到 $PIN_CTRL（GPIO 后端不可用？）→ 保持硬件默认：PF6 高阻 = Type-C 侧，FEL 可用；不动 USB"
        return 1
    fi
    log "意图=$mine（$PIN_CTRL）"
    set_mode "$mine"
}

# ---------- 自动跟随（方案 ③）：拨开关就切，不用敲命令 ----------
# 为什么必须在用户态轮询：内核驱动**不认 PD19**（grep usb0_ctrl/ctrl_gpio = 0 条），
#   board.dts 里 usb_detect_type=0 / usb_detect_mode=0、id/vbus 是 "nocare"
#   ⇒ usb_hw_scan_init() 走 failed → __usb_hw_scan = null_hw_scan
#   ⇒ 那个 1 秒 kthread 是空转。所以只能由这里读 GPIO。
# 安全设计（都是 2026-10-19 讨论后定的）：
#   ① 连续 WATCH_DEBOUNCE 次（默认 2 次 × 1s）一致才动作 —— 机械抖动不触发；
#   ② 成功后冷却 WATCH_COOLDOWN 拍 —— 反复拨/触点抖动不会连环切；
#   ③ 失败退避：等 WATCH_RETRY_WAIT 秒重试，连续 WATCH_RETRY_MAX 次后**安静**，
#      等开关换个位置再试（不刷日志、不空转折腾控制器）；
#   ④ /mnt/UDISK/gui/usb_lock 存在 ⇒ 完全忽略开关（调试时锁定当前模式）；
#   ⑤ 与手动命令共用一把锁（mkdir），切换期间不会两边同时动控制器；
#   ⑥ 启动先 do_sync 一次（幂等：S50usb 已经 apply 过就不会动作；apply 失败时这里补救）。
watch() {
    [ "$DRYRUN" = 1 ] && { log "dryrun: watch"; return 0; }
    # PD19 是输入脚；先把 direction 设成 in，然后只用 peek，避免每秒写 sysfs
    gpio_in "$PIN_CTRL" >/dev/null 2>&1
    log "watch: 每 ${WATCH_SLEEP}s 采样 $PIN_CTRL；连续 ${WATCH_DEBOUNCE} 次一致才切；锁定文件 $LOCK_HOLD"

    _w_prev=""; _w_same=0; _w_cool=0; _w_fail=0; _w_fail_intent=""
    _w_locked=0; _w_n=0

    if [ -e "$LOCK_HOLD" ]; then
        log "watch: 存在 $LOCK_HOLD → 忽略开关（启动对齐也跳过）"
        _w_locked=1
    elif lock_acquire; then
        do_sync
        lock_release
    else
        log "watch: 启动对齐时锁被占用 → 跳过（由持锁者负责）"
    fi

    while :; do
        _w_n=$((_w_n + 1))
        if [ "$WATCH_MAX" -gt 0 ] && [ "$_w_n" -gt "$WATCH_MAX" ]; then
            log "watch: 达到 USBMODE_WATCH_MAX=$WATCH_MAX → 退出"
            break
        fi
        sleep "$WATCH_SLEEP"
        read_intent_raw
        _w_in=$RAW_INTENT
        if [ -z "$_w_in" ]; then
            _w_prev=""; _w_same=0
            continue
        fi

        # ① 去抖：连续 N 次一样才算稳定
        if [ "$_w_in" = "$_w_prev" ]; then _w_same=$((_w_same + 1)); else _w_prev=$_w_in; _w_same=1; fi
        [ "$_w_same" -lt "$WATCH_DEBOUNCE" ] && continue

        # ④ 锁定文件
        if [ -e "$LOCK_HOLD" ]; then
            if [ "$_w_locked" = 0 ]; then
                log "watch: 存在 $LOCK_HOLD → 忽略开关，保持 $(usb_role_get)"
                _w_locked=1
            fi
            continue
        fi
        _w_locked=0

        case "$_w_in" in
            host)   _w_role=usb_host ;;
            device) _w_role=usb_device ;;
        esac
        _w_now=$(usb_role_get)

        # 已经一致（或角色节点滞后但设备确实枚举着）⇒ 清失败计数、不动控制器
        if [ "$_w_now" = "$_w_role" ] || { [ "$_w_in" = "host" ] && host_already_ok; }; then
            _w_fail=0; _w_fail_intent=""
            continue
        fi

        # ③ 连续失败到上限：等开关换位置（否则每轮都重试、日志刷屏）
        if [ "$_w_fail" -ge "$WATCH_RETRY_MAX" ] && [ "$_w_fail_intent" = "$_w_in" ]; then
            continue
        fi

        # ② 冷却
        if [ "$_w_cool" -gt 0 ]; then _w_cool=$((_w_cool - 1)); continue; fi

        # ⑤ 互斥（不等待：watch 不能卡在锁上，否则开关变化就漏了）
        if ! lock_acquire; then
            log "watch: 有别的 usbmode 在切换 → 本轮跳过"
            continue
        fi
        log "watch: 开关=$_w_in，当前=$_w_now → 自动切换"
        trace "watch:$_w_in"
        set_mode "$_w_in"
        _w_rc=$?
        lock_release

        _w_after=$(usb_role_get)
        if [ "$_w_rc" = 0 ] || [ "$_w_after" = "$_w_role" ] || { [ "$_w_in" = "host" ] && host_already_ok; }; then
            log "watch: 已自动切到 $_w_in（角色=$_w_after）"
            _w_fail=0; _w_fail_intent=""
            _w_cool=$WATCH_COOLDOWN
        else
            _w_fail=$((_w_fail + 1)); _w_fail_intent=$_w_in
            log "watch: 自动切到 $_w_in 失败（第 ${_w_fail}/${WATCH_RETRY_MAX} 次，角色=$_w_after）"
            [ "$_w_fail" -lt "$WATCH_RETRY_MAX" ] && sleep "$WATCH_RETRY_WAIT"
        fi
    done
    return 0
}

# mux S 电平 → 人话（SEL_INVERT=1 时翻转，别让 status 骗人）
mux_name() {
    _s=$1
    [ "$SEL_INVERT" = 1 ] && _s=$(( 1 - _s ))
    [ "$_s" = 1 ] && echo "USB-A(主机侧)" || echo "Type-C(设备侧)"
}

# ---------- 开机提示（熔断器已删除，2026-10-19）----------
# 原来这里有一整套"连续 <90s 重启就跳过 USB 配置"的熔断。它连续两次把正常调试
# （换线材、翻面、拨开关）误判成"开机就死"，导致开机 role=null / PF6 高阻，
# 现场看起来像"host 和 device 都不工作" —— 用户判断"没用还容易误导"，已整体移除。
# 现在只有 S50usb 里一个 note_boot()：发现上次 <90s 重启就**打一行日志**，不改变任何行为。
# 救砖不依赖它：上电瞬间 PF6 高阻（100k 下拉）⇒ mux 在 Type-C，按住 FEL 上电永远能进。

# watch 是否在跑（S51usbwatch 写的 pid 文件；进程没了就当作没跑）
watch_running() {
    _wp=$(cat "$WATCH_PID" 2>/dev/null)
    [ -n "$_wp" ] && kill -0 "$_wp" 2>/dev/null
}

status() {
    echo "=== usbmode status ==="
    echo "控制器目录 : $USBC0"
    echo "当前角色   : $(usb_role_get)      (${USBC0}/otg_role)"
    echo "UDC        : $(udc_list)(空 = 内核 &udc 未开)"
    v=$(gpio_in "$PIN_CTRL");   echo "USB_CTRL   : $PIN_CTRL = ${v:-读不到}  → 意图 $(read_intent)"
    # ★PF6 是**输出**引脚：只能用 gpio_peek（读），否则 direction 被改成 in ⇒ mux 回 Type-C
    s=$(gpio_peek "$PIN_SELECT"); echo "USB_SELECT : $PIN_SELECT = ${s:-读不到}（$(gpio_dir "$PIN_SELECT")）  → mux $(mux_name "${s:-0}")$([ "$SEL_INVERT" = 1 ] && echo '  [SEL_INVERT=1 已翻转]')"
    echo "adbd       : $(ps | grep -c '[a]dbd') 个进程；监听 $(netstat -ltn 2>/dev/null | grep -c 5555) 个 5555"
    echo "主机侧设备 : $(host_count) 个（有 hub/键盘时 > 0）"
    if watch_running; then _ws="运行中（pid $(cat "$WATCH_PID" 2>/dev/null)）"; else _ws="未运行"; fi
    if [ -e "$LOCK_HOLD" ]; then _wl="有 → 忽略开关"; else _wl="无"; fi
    echo "自动跟随   : $_ws；锁定文件 $LOCK_HOLD：$_wl"
    echo "GPIO 后端  : $(gpio_mode)（$PIN_CTRL=$(pin_num "$PIN_CTRL" 2>/dev/null) $PIN_SELECT=$(pin_num "$PIN_SELECT" 2>/dev/null)）"
    # ★拨开关的生效方式取决于 watch 是否在跑：
    #   在跑 → 1~2 秒内自动切；没跑 → 必须敲命令（这就是"拨了开关 ADB 还连着"的根源）。
    _r0=$(usb_role_get)
    _i0=$(read_intent)
    case "$_i0" in
        host)   _i0r=usb_host ;;
        device) _i0r=usb_device ;;
        *)      _i0r="" ;;
    esac
    case "$_r0" in
        usb_host|usb_device)
            if [ -n "$_i0r" ] && [ "$_i0r" != "$_r0" ]; then
                if watch_running; then
                    echo "⚠️ 开关意图=$_i0，但当前=$_r0 → watch 约 1~2s 内会自动切（要立刻切：usbmode $_i0）"
                else
                    echo "⚠️ 开关意图=$_i0，但当前=$_r0 → 执行 usbmode $_i0（热切）或 usbmode reboot"
                fi
            fi
            ;;
    esac
}

# ---------- 重启生效（★推荐用法）----------
# 为什么需要：device→host **热切换不可靠**（实测：sunxi-ehci/ohci 驱动重新注册了，但没有控制器设备，
#   root hub 不重新扫端口 ⇒ hub/WiFi 不回来）。最稳的做法就是拨好开关 → 重启 → S50usb 按开关配置。
#   host→device 方向热切换是好的（UDC 重新绑定即可），但为了行为一致，切换一律推荐重启。
do_reboot() {
    _i=$(read_intent)
    log "重启以应用 USB 模式（$PIN_CTRL 意图=${_i:-读不到}；开机由 /etc/init.d/S50usb 按开关配置）"
    if [ "$DRYRUN" = 1 ]; then log "dryrun: reboot"; return 0; fi
    sync
    sleep 2
    reboot
}

do_null() {
    adbd_stop
    usb_role_set null
    log "控制器已松手（null），mux 未动"
}

case "${1:-status}" in
    status) status ;;
    device) with_lock set_mode device ;;
    host)   with_lock set_mode host ;;
    sync)   with_lock do_sync ;;
    apply)  with_lock do_sync ;;             # 开机早期调用：与 sync 同逻辑
    watch)  watch ;;                         # 自动跟随（S51usbwatch 后台起）
    null)   with_lock do_null ;;
    reboot) do_reboot ;;
    *)      echo "用法: $0 {status|device|host|sync|apply|watch|reboot|null}"; exit 1 ;;
esac

