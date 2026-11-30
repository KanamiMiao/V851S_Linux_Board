#!/bin/sh
# statusled.sh —— 系统运行指示灯（用户态驱动 GPIO）
#
# 为什么不用内核 leds-gpio / heartbeat 触发器：本板内核**没编** LED class
#   （CONFIG_NEW_LEDS / CONFIG_LEDS_GPIO / CONFIG_LEDS_TRIGGERS 全部未设置，已确认）→
#   要那套得重建内核；而用户态还能表达"UI 活着才闪"这个更准的语义，就选用户态。
#
# 硬件（2026-09-23 用户接线）：
#   3.3V —(1k)— 二极管/LED — PD21   → **低电平点亮（GPIO 灌电流）** = active low
#   ⚠️ PD21 在 board.dts 里被以太网的 MDIO 用了（gmac0_pins_a_mdio，且 &gmac0 = okay）：
#      · 想保留有线网 → 把 LED 换到空闲 GPIO，然后 STATUSLED_PIN=PXNN 覆盖；
#      · 确定不用有线网 → 把 board.dts 的 &gmac0 改 status = "disabled" 再用 PD21。
#      （不改的话：用户态一旦把 PD21 配成 GPIO，MAC 的 MDIO 就被抢走 → 以太网挂）
#
# 用法：
#   statusled.sh on | off | blink [周期ms] [次数] | status
#     blink 不写次数 = 一直闪（前台，用于调试）；S99gui 用的是 `blink 120 3`（闪 3 下）
#
# 环境覆盖：STATUSLED_PIN=PD21  STATUSLED_ACTIVE_LOW=1  STATUSLED_GPIO_MODE=sw|sys
#           STATUSLED_SW_ROOT=/sys/class/gpio_sw  STATUSLED_GPIO_ROOT=/sys/class/gpio
set -u

PIN=${STATUSLED_PIN:-PD21}
ACTIVE_LOW=${STATUSLED_ACTIVE_LOW:-1}
SW_ROOT=${STATUSLED_SW_ROOT:-/sys/class/gpio_sw}
GPIO_ROOT=${STATUSLED_GPIO_ROOT:-/sys/class/gpio}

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

mode() {
    if [ -n "${STATUSLED_GPIO_MODE:-}" ]; then echo "$STATUSLED_GPIO_MODE"; return; fi
    [ -d "$SW_ROOT" ] && { echo sw; return; }
    [ -d "$GPIO_ROOT" ] && { echo sys; return; }
    echo none
}

# $1 = 0/1（0 = 点亮，因为低电平点亮）
set_val() {   # $1 = 1 亮 / 0 灭（本板 active low → 亮 = 低电平）
    if [ "$ACTIVE_LOW" = 1 ]; then
        if [ "$1" = 1 ]; then v=0; else v=1; fi
    else
        v=$1
    fi
    case "$(mode)" in
        sw)
            d="$SW_ROOT/$PIN"
            [ -d "$d" ] || return 1
            echo out > "$d/direction" 2>/dev/null
            echo "$v" > "$d/data" 2>/dev/null ;;
        sys)
            n=$(pin_num "$PIN") || return 1
            d="$GPIO_ROOT/gpio$n"
            if [ ! -d "$d" ]; then
                echo "$n" > "$GPIO_ROOT/export" 2>/dev/null
                usleep 50000 2>/dev/null || sleep 1   # busybox 的 sleep 不吃小数
            fi
            [ -d "$d" ] || return 1
            echo out > "$d/direction" 2>/dev/null
            echo "$v" > "$d/value" 2>/dev/null ;;
        *)
            return 1 ;;
    esac
    return 0
}

on()  { set_val 1 || { echo "statusled: 点不亮（$PIN 不可用）"; return 1; }; echo "statusled: $PIN 亮"; }
off() { set_val 0 || { echo "statusled: 关不掉（$PIN 不可用）"; return 1; }; echo "statusled: $PIN 灭"; }

blink() {   # $1=周期ms(默认 500) $2=次数(空=无限)
    per=${1:-500}
    [ "$per" -lt 20 ] 2>/dev/null && per=20
    left=${2:-}
    while :; do
        set_val 1 || exit 1
        usleep $((per * 1000 / 2)) 2>/dev/null || sleep 1
        set_val 0 || exit 1
        usleep $((per * 1000 / 2)) 2>/dev/null || sleep 1
        [ -n "$left" ] || continue
        left=$((left - 1))
        [ "$left" -le 0 ] && break
    done
    return 0
}

status() {
    echo "statusled: PIN=$PIN active_low=$ACTIVE_LOW 后端=$(mode) gpio=$(pin_num "$PIN" 2>/dev/null)"
    case "$(mode)" in
        sw)  [ -r "$SW_ROOT/$PIN/data" ] && echo "  当前电平: $(cat "$SW_ROOT/$PIN/data" 2>/dev/null)（0=亮 1=灭）" ;;
        sys) [ -r "$GPIO_ROOT/gpio$(pin_num "$PIN")/value" ] && \
                 echo "  当前电平: $(cat "$GPIO_ROOT/gpio$(pin_num "$PIN")/value" 2>/dev/null)（0=亮 1=灭）" ;;
    esac
    # ★"到底能不能真的点亮"：能拿到引脚吗 + 写一次读回（2026-09-24 教训：
    #   运行灯不闪的真因是 **PD21 被以太网 MDIO 占着**，写入被静默丢弃，谁都看不出来 ✗）
    n=$(pin_num "$PIN" 2>/dev/null)
    if [ "$(mode)" = sys ] && [ -n "$n" ]; then
        d="$GPIO_ROOT/gpio$n"
        if [ ! -d "$d" ]; then
            echo "  gpio$n 未导出 → 试着导出："
            echo "$n" > "$GPIO_ROOT/export" 2>/dev/null
            usleep 50000 2>/dev/null || sleep 1
            if [ -d "$d" ]; then echo "   ✓ 导出成功（这个脚现在归我们了）"
            else echo "   ✗ 导出失败 → 引脚被别的驱动占着（PD21 = 以太网 MDIO 时正是这样；见本脚本头部说明）"; fi
        else
            echo "  gpio$n 已在 /sys/class/gpio 下 ✓"
        fi
        if [ -d "$d" ]; then
            echo out > "$d/direction" 2>/dev/null
            echo 0 > "$d/value" 2>/dev/null; a=$(cat "$d/value" 2>/dev/null)
            echo 1 > "$d/value" 2>/dev/null; b=$(cat "$d/value" 2>/dev/null)
            echo "  写 0 → 读回 $a ；写 1 → 读回 $b  $([ "$a" = 0 ] && [ "$b" = 1 ] && echo '（写入生效 ✓）' || echo '（写入没生效 ✗）')"
        fi
        echo "  占用检查: $(grep -h "$PIN " /sys/kernel/debug/pinctrl/*/pinmux-pins 2>/dev/null | sed -n 1p)"
    fi
    echo "  提示: PD21 与以太网 MDIO 冲突，见本脚本头部说明"
}

case "${1:-status}" in
    on)    on ;;
    off)   off ;;
    blink) blink "${2:-500}" "${3:-}" ;;
    status) status ;;
    *) echo "用法: $0 {on|off|blink [周期ms] [次数]|status}"; exit 1 ;;
esac
