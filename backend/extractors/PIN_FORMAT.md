# 引脚数据文件格式规范 (Pin File Format)

## 文档版本
v1.0

## 适用范围
数据手册（Datasheet, DS）中提取的封装与引脚信息，独立存放于 `data/datasheets/` 目录。

参考手册（RM）中的寄存器/外设数据仍存于 `data/samples/`，两份数据在前端运行时按 GPIO 名（PA0/PB3）join 合并，存储层不解耦不合并。

---

## 一、文件命名

```
data/datasheets/{chip}.pins.json
```

示例：
- `STM32F103xx.pins.json`
- `GD32F303RGT6.pins.json`

---

## 二、顶层结构

```json
{
  "$schema": "pinout/v1.0",
  "device": { ... },
  "source": "datasheet",
  "source_files": ["cd00171190.pdf"],
  "extracted_at": "2026-07-17T22:00:00",
  "merge_summary": null,
  "packages": [ ... ]
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `$schema` | string | ✅ | 固定值 `"pinout/v1.0"` |
| `device` | Device | ✅ | 芯片基本信息 |
| `source` | string | ✅ | 来源：`datasheet` / `reference_manual` / `merged` / `manual` |
| `source_files` | string[] | ✅ | 来源 PDF 文件名列表 |
| `extracted_at` | string | ❌ | 提取时间 ISO 8601 |
| `merge_summary` | MergeSummary \| null | ❌ | 合并统计，仅 `source=merged` 时有值 |
| `packages` | Package[] | ✅ | 封装数组，支持多封装 |

### 2.1 Device

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| name | string | ✅ | 芯片完整型号（与 samples/ 下主 JSON 的 device.name 对应） |
| vendor | string | ❌ | 厂商名 |
| family | string | ❌ | 芯片系列（如 STM32F1） |

### 2.2 MergeSummary

| 字段 | 类型 | 说明 |
|------|------|------|
| ds_pins | int | DS 提取的引脚总数（含电源/时钟等非 GPIO） |
| rm_gpio_pins | int | RM 提取的 GPIO 引脚数（仅 GPIO） |
| matched | int | 按 name 成功匹配的引脚数 |
| unmatched_ds | int | DS 独有（通常是 VDD/GND/NRST 等非 GPIO） |
| unmatched_rm | int | RM 独有（理论上应为 0，DS 覆盖所有物理引脚） |

---

## 三、Package

```json
{
  "name": "LQFP48",
  "package_type": "lqfp",
  "pin_count": 48,
  "description": { "en": "...", "zh": "..." },
  "pins": [ ... ]
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| name | string | ✅ | 封装名（LQFP48/QFN48/BGA144/SOP8） |
| package_type | string | ✅ | 枚举见下表 |
| pin_count | int | ✅ | 引脚总数 |
| description | Description | ❌ | 双语描述 |
| pins | Pin[] | ✅ | 引脚数组 |

### package_type 枚举

| 值 | 说明 | 引脚分布特征 |
|----|------|-------------|
| `lqfp` | 低轮廓四边扁平 | 四边均匀 |
| `qfp` | 四边扁平 | 四边均匀 |
| `qfn` | 四方扁平无引脚 | 四边或底部 |
| `bga` | 球栅阵列 | 网格矩阵 |
| `sop` | 小外形 | 两边 |
| `dip` | 双列直插 | 两边 |
| `wlcsp` | 晶圆级芯片封装 | 底部网格 |

---

## 四、Pin

```json
{
  "number": 10,
  "name": "PA0",
  "pin_type": "gpio",
  "port": "GPIOA",
  "bit_position": 0,
  "analog_channel": "ADC1_IN0",
  "description": { "en": "...", "zh": "..." },
  "alternate_functions": [ ... ],
  "merge_status": "matched"
}
```

| 字段 | 类型 | 必填 | 说明 | 来源 |
|------|------|------|------|------|
| number | int | ✅ | 物理引脚号（从 1 开始） | DS |
| name | string | ✅ | 引脚名（PA0/PB12/VDD） | DS + RM（**join key**） |
| pin_type | string | ✅ | 引脚类型枚举 | DS |
| port | string | ❌ | GPIO 端口名（GPIOA），非 GPIO 为空 | RM |
| bit_position | int | ❌ | 端口中的 bit 位（0-15），非 GPIO 为 -1 | RM |
| analog_channel | string | ❌ | 模拟通道号（ADC1_IN0） | RM |
| description | Description | ❌ | 双语描述 | DS / RM |
| alternate_functions | PinAlternateFunction[] | ❌ | 复用功能数组 | RM |
| merge_status | string | ❌ | 合并状态枚举 | 合并器 |

### pin_type 枚举（含前端颜色）

| 值 | 说明 | 前端颜色 |
|----|------|---------|
| `power` | 电源（VDD/VBAT） | #f5576c |
| `ground` | 地（VSS/VSSA） | #555 |
| `gpio` | 通用 IO | #667eea |
| `reset` | 复位（NRST） | #f59e0b |
| `clock` | 时钟（OSC/PC14） | #43e97b |
| `debug` | 调试（SWD/JTAG） | #f093fb |
| `analog` | 模拟（VREF/ADC） | #4facfe |
| `boot` | 启动配置（BOOT0） | #fa709a |
| `nc` | 未连接 | #ccc |

### merge_status 枚举

| 值 | 说明 |
|----|------|
| `matched` | DS 和 RM 都有，已按 name 匹配合并 |
| `ds_only` | 仅 DS 有（VDD/GND/NRST 等非 GPIO 引脚） |
| `rm_only` | 仅 RM 有（理论不应出现，DS 应覆盖所有物理引脚） |

---

## 五、PinAlternateFunction

```json
{
  "name": "USART2_CTS",
  "peripheral": "USART2",
  "function_num": 7,
  "description": { "en": "...", "zh": "..." }
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| name | string | ✅ | 复用功能名（SPI2_NSS/TIM2_CH1） |
| peripheral | string | ✅ | 关联外设名（与 samples/ 主 JSON 的 peripheral.name 对应） |
| function_num | int | ❌ | AF 编号（AF0=0, AF1=1...），0 表示主功能 |
| description | Description | ❌ | 双语描述 |

---

## 六、合并逻辑（按 name join）

```
DS pins  (物理引脚号 + name + pin_type)
                ↓ name 作为 key
RM pins  (name + port + bit_position + alternate_functions)
                ↓
merge_result = {
  matched:   DS ∩ RM → 完整 Pin（物理号 + GPIO 信息 + 复用功能）
  ds_only:   DS - RM → 电源/地/复位等非 GPIO 引脚（alternate_functions=[]）
  rm_only:   RM - DS → 理论不存在，DS 应覆盖所有物理引脚
}
```

**Join 规则**：
1. name 完全匹配（大小写敏感，`PA0` ≠ `pa0`）
2. 匹配后 RM 的 `port`/`bit_position`/`analog_channel`/`alternate_functions` 合并到 DS 引脚上
3. DS 的 `number`/`pin_type` 保留
4. `description` 优先使用 RM 的（描述更详细），RM 为空则用 DS 的

---

## 七、source 枚举语义

| source 值 | 含义 | merge_status 分布 |
|-----------|------|-------------------|
| `datasheet` | 仅从 DS 提取 | 全部 `ds_only`，无复用功能 |
| `reference_manual` | 仅从 RM 提取 | 全部 `rm_only`，number 为 0 |
| `merged` | DS + RM 合并 | `matched` + `ds_only` 混合 |
| `manual` | 手动编辑/导入 | 任意 |

---

## 八、与前端的关系

1. **几何渲染**：pin 文件**不存**几何位置（side/position），前端按 `package_type` + `pin_count` 自动计算布局
2. **多封装切换**：前端读 `packages[]` 数组，提供下拉切换
3. **联动**：点击引脚 → 按 `port`/`alternate_functions[].peripheral` 跳转外设树
4. **加载流程**：
   - 先加载 `data/samples/{chip}.json`（寄存器外设）
   - 再 fetch `data/datasheets/{chip}.pins.json`（引脚封装）
   - 前端运行时按 name 关联两份数据

---

## 九、示例文件

参见 `data/datasheets/STM32F103xx.pins.json`。
