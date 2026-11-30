# 内核 / 设备树改动（不在本仓库里，这里是**复现清单**）

本仓库（`v851s_ui`）只含用户态代码。所有内核/dts 改动都在 **Tina SDK** 里：

```
SDK/device/config/chips/v851s/configs/lizard/board.dts
```

> ⚠️ 这个 SDK 目录**不是 git 仓库**（实测 `git rev-parse` = `fatal: 不是一个 git 仓库`），
> 所以这里用「补丁记录」的方式保存改动，改完记得**重建 kernel+rootfs 再 pack**。
> 重建镜像后 `image_install.sh` 只负责把用户态塞进板级 overlay。

---

## 1. `&udc { status = "okay"; }` —— USB 设备模式（ADB over USB）必需

```diff
+&udc {
+	/* 2026-09-22 打开：USB 设备控制器（ADB over USB 需要它）。
+	 * 之前是 disabled → /sys/class/udc 为空、gadget 建不起来，
+	 * adbd 自己会打印 "cannot found udc dir, udc driver maybe not select"。 */
+	status = "okay";
+};
```

**为什么必须**：`tools/usbmode.sh device` / `tools/usb_adb.sh adb` 都要绑 UDC；
没有它 → `/sys/class/udc` 为空 → 会打印
`自检✗ /sys/class/udc 为空 —— 内核 &udc 还没开（要烧带 dts 补丁的镜像）`。

---

## 2. `&usbc0` 当前取值（老板＝固定 host；"键盘可用"就靠它）

```dts
&usbc0 {
	device_type   = "usbc0";
	usb_port_type = <1>;        /* 1 = HOST：开机即主机（老板就这样，USB 键盘直接能用）*/
	usb_detect_type = <0>;      /* 不做自动检测 */
	usb_detect_mode = <0>;
	usb_id_gpio     = "nocare";
	usb_det_vbus_gpio = "nocare";
	status = "okay";
};
```

**为什么不动它**：我们在用户态用 `otg_role` 切角色（那几个节点与 `usb_port_type` 无关），
所以**不需要**开内核的 ID/VBUS 自动检测 —— 一旦开了，内核会和 `usbmode.sh` **抢角色**
（而且手动切过一次后内核的检测线程会永久停掉）。

### 2.1 新板（2.0）可选：把默认角色改成"设备"

如果希望"**插上 PC 不用跑任何脚本就能 FEL/ADB**"（与硬件默认态 S=0 通 Type-C 完全一致）：

```diff
-	usb_port_type = <1>;   /* HOST */
+	usb_port_type = <0>;   /* DEVICE：开机即设备（配合 mux 默认通 Type-C，救砖优先）*/
```

改完的效果：上电 → 设备模式 + mux 在 Type-C 侧 → 直连 PC 就能刷机/`adb`；
要用键盘时 `usbmode host`（会在设 PF6=1 的同时把角色切成 host）。

---

## 3. `&gmac0` 与运行灯 PD21 的冲突（⚠️ 待用户决定）

```dts
&gmac0 {
	pinctrl-0 = <&gmac0_pins_a_rmii &gmac0_pins_a_mdc &gmac0_pins_a_mdio>;  /* MDC=PD20 MDIO=PD21 */
	use_ephy25m = <1>;      /* 内部 EPHY */
	status = "okay";
};
```

用户把系统运行灯接在 **PD21**（3.3V —1k— LED — PD21）。而 PD21 上面这段 pinctrl 把它配成 **MDIO**：
一旦用户态把 PD21 配成 GPIO 输出（`ui/statusled.py` 会这么做），**MAC 的 MDIO 就被抢走**
→ 有线网挂（现象：`udhcpc: no lease, forking to background`）。两种处理二选一：

```diff
 /* 方案 A：不用有线网 → 关掉以太网，PD20/PD21 归运行灯 */
 &gmac0 {
-	status = "okay";
+	status = "disabled";
 };
```
```sh
# 方案 B：保留有线网 → LED 换一个空闲 GPIO，然后用环境变量覆盖（无需改代码）
#   板上写入 /etc/init.d/S99gui 或用启动参数：
export STATUSLED_PIN=PXNN        # 例：PE8 / PG6 ……（先用 gpio_sw 读一下确认是空的）
```

---

## 4. 复现整套镜像的步骤（照这个顺序）

```sh
cd SDK
# ① 改 board.dts（上面 1 必需、2.1/3 按需）
# ② 用户态投放（出厂版 main.py + /usr/bin/gui + /etc/init.d/S99gui + /usr/bin/{usbmode,statusled}）
SDK=$PWD /path/to/v851s_ui/tools/image_install.sh
# ③ 重建 rootfs + 内核 + 打包
./build.sh openwrt_rootfs      # 或按你们流程
./build.sh kernel
pack -d
# ④ 产物：out/v851s/lizard/openwrt/v851s_linux_lizard_uart0.img
#    （2026-09-22 那次：52,249,600 B @ 04:29，含 0.5.0 + &udc 补丁）
```

**烧完板上验证（一条命令）**：
```sh
/usr/bin/usbmode status          # 意图(PD19)/mux(PF6)/角色/UDC 一致性
/usr/bin/statusled status        # 运行灯能不能写（PD21 或 STATUSLED_PIN 指定的脚）
tools/board_smoke.sh             # host 侧一条命令跑完所有断言（默认板子 192.168.1.13）
```

---

## 5. ⚠️ 2.0 板（新板）实测差异（2026-09-24）

1. **相机 / VIN 目前不可用**：预览样本 `sample_virvi2vo` 起不来（`ps` count=0）；而且
   **读 `/sys/kernel/debug/mpp/vi` 会让进程直接收 SIGSEGV**（内核侧读路径问题：VIN 没起来时踩坏指针）。
   用户态已经隔离掉（见 `ui/mpputil.py` 顶部），这属于**硬件/dts 层待查**。
   排查建议：`dmesg | grep -i -E 'vin|isp|mipi|sensor|gc|ov'`、`ls /dev/video*`、
   对比 sensor 的**供电/时钟/复位/PWDN 脚**与老板是否一致（2.0 换了板子，这几处最容易不一样）。
2. **`/sys/class/gpio_sw/` 不存在**：只有 `/sys/class/gpio`（`export` / `gpiochip0` / `unexport`）→
   `tools/usbmode.sh`、`tools/statusled.sh` 已做两条后端兜底（`gpio_sw` → `gpio`）。
3. **busybox 很精简**：没有 `tar` / `head` / `find` / `strings` / `base64` / `timeout`，而且 **`sleep` 不吃小数**。
   → 推包只能 `scp` 上传 + 板上 `python3 -c "import tarfile; tarfile.open('/tmp/x.tgz').extractall('.')'"`；
     脚本里的小睡一律 `usleep`。
4. **开关脚实测可读 ✓**：`USB_CTRL(PD19)=1`、`USB_SELECT(PF6)=0`（后端 sys，gpio 115/166）；
   `USBMODE_DRYRUN=1 /usr/bin/usbmode sync` 打出完整顺序 `停 adbd → null → PF6=1 → usb_host → 自检` ✓。
5. **`otg_role` 可能是 `null`** —— 而 hub/键鼠其实**枚举正常**（`/sys/bus/usb/devices` 8 项）：
   别只信 `otg_role`（本仓库 host 自检与 `board_smoke.sh` 都已放宽为"角色不符但已枚举到设备也算通过"）。
6. **adbd 监听 5037 而不是 5555**（`/proc/net/tcp` 实测 0x13AD）→ `adb connect IP:5555` 连不上，
   要连就试 `IP:5037`，或查板上 adbd 的启动参数/镜像里是否改过端口。
7. `udhcpc: no lease, forking to background` 来自 `S40network` 的 `udhcpc -b -R`（**无 `-i` = 默认 eth0**）：
   说的是**有线网口**没 DHCP，**跟 WiFi 无关** ✗（WiFi 的 DHCP 在 `rc.modules` 里的 `udhcpc -i wlan0`）。

---

## 6. ★以太网 `No PHY found!` 定位（2026-09-26）—— PHY 复位脚 / 电源

### 6.1 现象 + 已确认的硬件测量
- `dmesg`：`libphy: gmac0: probed` → `sunxi-gmac gmac0 eth0: No PHY found!`（MDIO 扫 32 个地址全无应答）
- **25MHz 晶振在振荡** ✓（旁证 3.3V 模拟域有电 ✓）
- **`VDDCR`（PHY pin6，1µF+100nF 去耦）实测只有 0.2V** ✗（手册 §5.4：VDDCR 规格 +1.14~+1.26V）
- `LED1/REGOFF`（pin3）= **5mV** ✓ ⇒ REGOFF=0 ⇒ 内部 1.2V 稳压器**应该**在工作
  （手册 §3.7.3.2：REGOFF 悬空靠内部下拉 PD = 稳压器 ON ✓）
- 用镊子把 pin3 强拉 GND 上电，VDDCR 仍 0.2V ⇒ **REGOFF / 黄灯不是原因** ✗

### 6.2 已修（本次改动）
1. `device/config/chips/v851s/configs/lizard/board.dts` → `&gmac0` 增加：
   `phy-rst = <&pio PH 12 1 1 1 0>;`
   - 2.0 板硬件：**ETH_nRST → PH12**，且有 10k 上拉到 3.3V ✓
   - 6 格格式 = `<&pio bank pin mul_sel pull drv data>`（官方 perf1 板同写法：`phy-rst = <&pio PD 19 1 1 1 0>`）
   - 驱动：`sunxi-gmac.c:2341` 解析 → `geth_phy_init()` 936-943 先输出 `data`(=0) 50ms 再取反 50ms = **一次完整复位脉冲** ✓
   - 意义：① 满足手册 **§5.5.3（line 4062）「上电后必须 assert 一次 nRST」** ✓
            ② 强制把 PH12 从 bootloader 残留复用切成 **gpio_out** ✓
2. `device/config/chips/v851s/configs/lizard/sys_config.fex` → `[jtag_para]` 的 `jtag_di = port:PH12<3>` 改成 `<0>`（gpio_in）
   - 原因：`pinctrl-sun8iw21p1.c:1517` 的 H12 表里 **mux3 = "rmii" = rmii_txen** ✗（**不是 jtag** ✗）
   - 若该行被 bootloader 应用 → SoC 的 GMAC **TXEN 输出**会一直把 ETH_nRST 按在低电平 = **PHY 常驻复位**
     ⇒ **晶振照跑但 MDIO 全死（No PHY found!）** ✓✓ —— 与所有现象自洽
   - PH9/PH10（调试串口）/PH11 保持原样（不动 console）✗

### 6.3 仍需硬件实测（探针落在**芯片脚/焊盘**上，不是电容上）
| 测点 | 期望 | 含义 |
|---|---|---|
| pin15 `nRST` | 3.3V ✓，上电瞬间有 低→高 | 0V ✗ = 被按住 ⇒ PHY 常驻复位 |
| pin1 `VDD2A` / pin19 `VDD1A` | 3.3V ✓ | 稳压器**唯一输入**是 VDD2A（§3.7.3.2 line 2024） |
| pin9 `VDDIO` | 3.3V ✓ | 手册：VDDIO 与 VDD2A 达标后才采样 REGOFF 并开稳压器（line 2009） |
| pin6 `VDDCR` | ≈1.2V ✓ | 0.2V ✗ ⇒ 短路（1µF 击穿最常见 ✓）/ 虚焊 / 芯片坏 |
| 断电 `VDDCR↔GND` 电阻 | 高阻 | **几 Ω = 电容击穿** ✓（拆掉 1µF 复测） |
| pin24 `RBIAS` | ≈1.2V ✓（§2.6） | ≈0V ⇒ 芯片本体 / 模拟域坏 ✗ |

### 6.4 验证命令
```sh
ifconfig eth0 up; sleep 3; dmesg | tail -8   # 期望识别到 PHY，不再 No PHY found!
cat /sys/class/net/eth0/carrier              # 插网线 = 1
udhcpc -i eth0 -n -q
cat /sys/kernel/debug/pinctrl/*/pinmux-pins | grep -i ph12   # 看 PH12 当前复用（决定性）
```

### 6.5 2026-09-26 追加实测（刷机后）—— 结论改写 ✗
| 测点 | 实测 | 判定 |
|---|---|---|
| PHY `pin15 nRST` | **3.3V** ✓ | **PH12 / 复位这条排除** ✗（软件改动仍保留，符合 §5.5.3 ✓） |
| PH12 当前 mux | `pin 236 (PH12): (MUX UNCLAIMED)` ✓ | 没人占用它 ✓（也说明 bootloader 没把它设成 rmii_txen） |
| PHY `pin6 VDDCR` | **0.2V** ✗ | 内部 1.2V 稳压器**没有输出**（规格 +1.14~+1.26V） |
| PHY `pin24 RBIAS` | **≈0V** ✗ | 手册 §2.6/Fig 3.16：该脚经 **12.1k 1% 到 GND**，常态 **1.2V** ⇒ 偏置/模拟域没工作 |
| 25MHz 晶振 | 现在**测不到** ✗ | 若确为停振 ⇒ 模拟域/芯片问题（见下） |

**新排序的怀疑对象**（三选一，且都能单独解释"全死"）：
1. **VDD2A(pin1) / VDD1A(pin19) 没真正到芯片脚** ✗ —— Fig 3.16：稳压器 **IN = VDD2A** ⇒ 缺 VDD2A 则
   VDDCR 起不来 ✓、RBIAS 没偏置 ✓、振荡器不跑 ✓ —— **单点解释全部现象** ✓✓
2. **EPAD(VSS) 虚焊** ✗ —— QFN 地焊盘没焊好，同样能让整片死 ✓
3. **芯片本体坏** ✗（ESD / 之前镊子操作）⇒ 换片 ✓

**另需确认**：pin24 的 **12.1kΩ 1%** 是否焊了/焊对（断电量 pin24↔GND 应 = 12.1kΩ ✓）——
漏掉它手册明确说 "This pin requires connection of a 12.1k ohm (1%) resistor to ground" ✓

**测量注意**：晶振**万用表测不出频率是正常的** ✓（表只会显示 ~1–1.6V 直流平均值 ✗）；
示波器必须用 **10x 探头**量 `pin4 XTAL2`（1x 探头电容会把晶振拉停 ✗），期望 ~25MHz / 0.8–1.5Vpp ✓

**确认烧的是新镜像**：`ls -l /proc/device-tree/*/*ethernet*/phy-rst 2>/dev/null` ✓（有该文件 = 新 dtb ✓）

### 6.6 2026-09-26 换片后：MDIO 新定位 —— MDC 分频 ✗（已改，待示波器确认）
**换掉 PHY 之后的实测**（决定性地证明了旧片是坏的 ✗）：
| 测点 | 结果 | 判定 |
|---|---|---|
| pin1 VDD2A / pin19 VDD1A / pin9 VDDIO | 3.3V ✓ | 供电到位 ✓ |
| **pin6 VDDCR** | **1.25V** ✓ | 内部 1.2V 稳压器工作（规格 1.14~1.26V ✓） |
| **25MHz 晶振** | **起振** ✓ | 芯片模拟域活着 ✓（旧片时测不到 ✗ ⇒ 旧片死 ✓） |
| pin24 RBIAS（12.1k ✓） | — | 偏置网络在位 ✓ |
| pin15 nRST | 3.3V ✓ | 复位正常 ✓ |
| **LED1/REGOFF(pin3)** | ≈0V ✓ | REGOFF=0 ⇒ 稳压器 ON ✓ |
| **LED2/nINTSEL(pin2)** | ≈0V ✓ | **nINTSEL=0 = REF_CLK Out 模式** ✓✓（nINTSEL=1 时 LED2 是 active-low、无 link 应为高 ✗）⇒ **和 25M 晶振正好匹配** ✓ |
（EPAD 那个"测不到"是焊盘在芯片肚子下探不到 ✗，现在整片都能工作 ⇒ 地/供电肯定是通的 ✓）

**但仍然 `No PHY found!`** ⇒ 故障面只剩 SoC↔PHY 的 MDC/MDIO 这段 ✓
**已改**：`kernel/linux-4.9/drivers/net/ethernet/allwinner/sunxi-gmac.c:2478`
`sunxi_geth_register(..., 0x03)` → **`0x05`**
- 依据：`sunxi_gmac_ops.c:114-121` 的分频表 —— `011` 假设 **AHB1 = 35~60MHz**（⇒ /26）✗
  若 V851s 的 gmac 总线时钟是 150~300MHz ⇒ MDC = 5.8~11.5MHz ✗ > **LAN8720A 上限 2.5MHz**（§3.5：MDC 最小周期 400ns）
- 现象高度吻合：`sunxi_gmac_ops.c:174-179` 读写**死等 MII_BUSY、无超时** ✓ ⇒ 事务能完成（否则驱动卡死 ✗），
  但 PHY 不答 ⇒ `No PHY found!` ✓✓
- `0x05` = `101` ⇒ /124 ⇒ 300MHz→2.42MHz ✓ / 200MHz→1.6MHz ✓ / 40MHz→0.32MHz ✓
  （MDC **没有下限** ✓，且无超时 ⇒ 任何时钟配置下都安全 ✓）

**待示波器/板上确认**：
1. `while true; do ifconfig eth0 up; sleep 1; done &` 期间量 **PE8(MDC)**：频率 ≤2.5MHz？
2. 同期间量 **PE9(MDIO)**：有没有 PHY 应答的活动？
3. `cat /sys/kernel/debug/clk/clk_summary | grep -i gmac` ⇒ gmac 总线时钟 = ?（用于算 MDC ✓）
4. `cat /sys/kernel/debug/pinctrl/*/pinmux-pins | grep -iE "PE8|PE9"` ⇒ 应显示 mux 3(rgmii) ✓
5. 原理图：PHY 的 MDC/MDIO 是否真接 **PE8/PE9** ✓ + MDIO 有没有 **1.5k~10k 上拉** ✓

### 6.7 2026-09-26 两个硬结论（gmac=200MHz / MDIO 只在 probe 扫）

**A. gmac 总线时钟实测 = 200MHz** ✓（`cat /sys/kernel/debug/clk/clk_summary | grep -i gmac`）
```
gmac        0  0  200000000
gmac_25m    0  0   25000000
```
⇒ 旧 `mdc_div=0x03`(/26) ⇒ **MDC = 7.7MHz** ✗（LAN8720A 上限 2.5MHz，超 3 倍 ✗✓✓）
⇒ §6.6 改成 `0x05`(/124) ⇒ **200/124 = 1.61MHz** ✓✓ **方向正确** ✓

**B. `ifconfig eth0 up` 不会重跑 MDIO 扫描** ✗✓✓
- 扫描只在 **probe** 时发生一次（`No PHY found!` 只在 boot 出现 ✓）
- probe 失败后 `open()` 直接返回 `SIOCSIFFLAGS: Invalid argument` ✗
- ⇒ `while true; do ifconfig eth0 up; done &` **不产生任何 MDC** ✗ ⇒ **"测不到 MDC 波形"那次是空跑，结论不成立** ✗
- 正确做法：**unbind/bind 触发 probe** ✓（`CONFIG_SUNXI_GMAC=y` 是内建 ⇒ 不能 rmmod ✓）
  - 驱动名 `sunxi-gmac` ✓（sunxi-gmac.c:2558）
  - 设备：dts `gmac0: eth@4500000` ⇒ `ls /sys/bus/platform/drivers/sunxi-gmac/` 看实际名字（`gmac0` 或 `4500000.eth`）

**C. 新嫌疑：nINTSEL 锁存成了 1（REF_CLK In 模式）** ✗✓✓
- 手册表 2.2：`nINTSEL` = **IS(PU) = 内部上拉** ✓ ⇒ 绿灯那串 1k 拆掉后 **悬空 ⇒ 锁存 1** ✗
- 佐证：**PE1 上没有 50MHz** ✓ —— In 模式时 nINT/REFCLKO 是**中断输出**，本来就不出 50M ✓✓
- In 模式还要求 XTAL1/CLKIN 上送 **50MHz** ✗（板上是 25MHz 晶振 ✗）⇒ PHY 缺少正确的参考时钟
  ⇒ **SMI(MDIO) 不应答** ✓✓✓ —— 与"芯片活着/晶振在跑/VDDCR=1.25V 正常/MDIO 全死"完全吻合 ✓
- **动作：pin2(LED2/nINTSEL) 焊 10k 到 GND** ✓✓✓ 然后**整机断电重上电**（strap 在 POR/nRST 锁存 ✓）
  - 顺带：REF_CLK Out 模式下 LED2 是 active-high 输出 ⇒ 绿灯要接成 `pin2→1k→LED→GND` ✓（现在是 3.3V→LED→pin2 ✗，方向反了，灯不会正常亮 ✓）

### 6.8 ★★ 2026-09-26 根因（剩余那一个）：MDIO 缺外部上拉 —— PHY 是开漏输出 ✗✓✓

**手册硬证据**（桌面 `phy datasheet.pdf`）：
- **line 921**：`VOD8 = Variable voltage **open-drain** output with 8mA sink`
- **Table 2.3（line 696）**：`MDIO` 的 buffer type = **`VIS/VOD8`** ⇒ **PHY 的 MDIO 是开漏**
  ⇒ 它**只能拉低**，所有 "1" 都必须由外部上拉提供 ✓
- **line 925-927**："Internal pull-up resistors prevent unconnected inputs from floating.
  **Do not rely on internal resistors to drive signals external to the device.** When connected to
  a load that must be pulled high, **an external resistor must be added.**"
- 内部上拉只有 **50uA（line 923）** ✗ —— 板上实测 `/sys/kernel/debug/pinctrl/pio/pinconf-pins`：
  `pin 137 (PE9): input bias pull up` ✗ 这就是"唯一的上拉"（SoC 内部，约 50~100kΩ）
  ⇒ 1.6MHz 位宽 620ns + 走线约 20pF ⇒ **RC ≈ 2µs** ✗ ⇒ PHY 连命令帧都采不对、应答的 1 也拉不起来
  ⇒ 读回全 0 ⇒ **`No PHY found!`** ✓✓✓

**修法（1 颗电阻）**：MDIO 网络上加 **1.5kΩ（或 2.2k）到 3.3V** ✓✓（IEEE 802.3 标准值 = 1.5k）
- 位置随意：PHY 的 **pin12(MDIO)** 旁，或 SoC 的 **PE9** 旁，同一个网络 ✓
- MDC 不需要（SoC 推挽输出 ✓）

**同时建议（同样 1 颗电阻，Out 模式必须）**：**pin2(LED2/nINTSEL) 加 10kΩ 到 GND** ✓
- 手册 §3.7（line 1883-1887）："Configuration straps include internal resistors in order to prevent the
  signal from floating when unconnected. **If a particular configuration strap is connected to a load,
  an external pull-up or pull-down resistor should be used to augment the internal resistor...**"
- `nINTSEL` = **IS(PU)**（Table 2.2）⇒ 绿灯那串 1k 拆掉后**悬空 = 锁存 1 = REF_CLK In** ✗
  ⇒ 没有 REFCLKO（**与实测 PE1 无 50MHz 吻合** ✓）、link 也起不来

**板上已核对（ssh 实测）**：
- 跑的就是新镜像 ✓：`/proc/device-tree/soc@03000000/eth@4500000/phy-rst` 存在 ✓
- `/sys/kernel/debug/gpio`：`gpio-236 (|phy-rst) in lo` ✓ ⇒ **phy-rst 已被驱动认领** ✓
- `pinconf-pins`：`PH12: input bias disabled` ✓（nRST 靠板上 10k 拉高 = 3.3V ✓）
- `pinmux-pins`：`PE8/PE9: gmac0 function rgmii` ✓
- **`libphy: gmac0: probed` / `No PHY found!` 只在 `eth0 up` 时打印** ✓ ⇒ **每次 up 都会真的跑一遍 MDIO 扫描** ✓
  （⇒ 之前"MDC 没测到波形"是采样/触发方式问题 ✗，不是没发出 ✓）
- `/dev/mem` 在本内核上读回全 0 ✗（连 CCU 都是 0）⇒ **devmem 通道不可用** ✗，改用内核路径 ✓
- 设备名 = **`gmac0`**；驱动名 = **`sunxi-gmac`**（`CONFIG_SUNXI_GMAC=y` 内建 ⇒ 不能 rmmod，用 unbind/bind）✓
- gmac 总线时钟 = **200MHz** ✓ ⇒ 旧 0x03(/26)=**7.7MHz** ✗ / 新 0x05(/124)=**1.61MHz** ✓

### 6.9 ★★ 2026-09-27 收尾：两个真根因（CCU 复位极性 + PH12 被 24MHz 时钟占用）

**根因 ①（软件，必改）：`geth_clk_enable()` 的 CCU 补丁把 GMAC 的模块复位按住了 ✗**
- 判据链：MAC 寄存器读回全 0 ⇒ `sunxi_mdio_read()` 对 32 个地址全返 `0x0000`
  ⇒ 被 `sunxi-gmac.c:989` 的 `phy_id != 0x00` 过滤 ⇒ 永远 `No PHY found!`（且**无洪泛卡死** ✓ 自洽）
- 依据：`clk-sun8iw21.c:438` 的 `SUNXI_CLK_PERIPH(gmac, …, _reset_reg=GMAC_GATE, _reset_shift=16,
  _bus_gate_reg=GMAC_GATE, _bus_gate_shift=0, …)` + `clk-periph.c` enable 路径**写 1**
  ⇒ **bit16：1 = 释放复位 / 0 = 按住复位**（旧注释把它写反了）
- 旧补丁 `gmac_gate &= ~(0x01 << 16)` = **按住复位** ✗✗
- **零重编现场验证**：`devmem2 0x0200197c w 0x00010001` 之后 MDIO 读回立刻从 `0x0000`
  变成 `0x1fff`/`0xFFFF`（BUSY 能清零、数据线空闲高）⇒ **MAC 侧完全正常** ✓
- 已改 `sunxi-gmac.c:1502` → `gmac_gate |= (0x01 << 16);`，并在 `:1507` 加回读 `pr_info`
  ⇒ 下次开机会看到 `gmac: CCU 0x97C=0x00010001 (bit16=1 = 复位已释放)` ✓

**根因 ②（引脚复用，必改）：PH12 = ETH_nRST，却被 CSI 的 `mclk1` 组打成 mux7 = clk_fanout1（24MHz）✗**
- 实测 `PH` 的 `CFG1(0x02000154) = 0xFFFF755F` ⇒ PH12 的 mux = **7** = `clk_fanout1`
  （父时钟由 `sun8iw21p1-clk.dtsi:651` 设为 `fanout_24m` = **24MHz** ✗）
- 谁打的：`sun8iw21p1.dtsi:1169-1175` 的 `vind0` 把 `csi_mclk1_pins_a/b` 用作
  `"mclk1-default"/"mclk1-sleep"`；触发者是 VIN 的 sensor1（front，`sensor1_mclk_id=1`）上电流程：
  `utility/vin_supply.c:162` / `modules/sensor_power/sensor_power.c:249` 里
  `sprintf(pin_name, "mclk%d-default", mclk_id)` ⇒ `pinctrl_select_state` ✗
- 后果：**24MHz 方波直灌 PHY(LAN8720A) 的 nRST** ⇒ PHY 常驻/反复复位 ⇒ MDIO 全 `0xFFFF`、
  PE1 无 REF_CLKO ✓ —— 也解释了 09-27 那次"手工把 PH12 切 gpio_out 打复位脉冲"为何无效：
  随后又被 `mclk1-default` **覆盖回 mux7** ✗
- **已改 `lizard/board.dts:469-503`**：`csi_mclk1_pins_a/b` 由 `"clk"`/mux7 改为
  `"gpio_out"`/mux1 + `allwinner,data = <1>` + `allwinner,pull = <1>`
  - 依据 `pinctrl-sunxi.c:619`（`gpio_out` = mux1）、`:795`（`SUNXI_PINCFG_TYPE_DAT` 写 PIO DAT）、
    `:661`（`.gpio_set_direction` 钩子 ⇒ gmac 的 `gpio_direction_output` 也会强改 mux ✓）
  - 效果：**该状态再被选中时，PH12 只会被驱动为高 = nRST 释放** ✓✓
- 同时 `sys_config.fex:119`：`jtag_di = port:PH12<1><1><0><1>`（mux1 输出高 + 上拉）
  ⇒ 从上电起 nRST 即保持释放 ✓
- 反编译核对（新 `board.dtb`）：`csi_mclk1@0/@1` = `PH12 + gpio_out + muxsel 1 + pull 1 + data 1` ✓、
  `phy-rst = <&pio 0x7 0xc 1 1 1 0>` ✓

**本次一并放宽的诊断能力**：`sunxi-gmac.c:455/501` 用 `#if 0` 包住 `netif_running` 检查
⇒ **eth0 down 时也能读 `mii_read`**：
```sh
echo "0 2" > /sys/devices/platform/soc/gmac0/mii_read; cat /sys/devices/platform/soc/gmac0/mii_read
```

**⚠️ 更正旧结论**：
- 「`/dev/mem` 读回全 0 ⇒ devmem 通道不可用」（§6.8）✗ ⇒ **`devmem2`（非 busybox `devmem`）完全可用** ✓
  本次所有关键定位（CCU bit16、MDIO 扫描、CFG1 复用）都靠它**零重编**完成 ✓
- 「MDIO 缺外部上拉是唯一剩余根因」（§6.8）✗ ⇒ 上拉仍是**建议补的硬件项**，但真凶是上面两条 ✓

**刷完新镜像后的验证**：
```sh
ifconfig eth0 up; sleep 3; dmesg | tail -8
# 期望: "gmac: CCU 0x97C=0x00010001 (bit16=1 = 复位已释放)"，且不再 "No PHY found!"
cat /sys/class/net/eth0/carrier                     # 期望 1
udhcpc -i eth0 -n -q
cat /sys/kernel/debug/pinctrl/pio/pinmux-pins | grep -i ph12   # 绝不应再出现 mux7/clk_fanout1
grep -i "pin 236" /sys/kernel/debug/pinctrl/pio/pinconf-pins   # PH12 = gpio 236
```

