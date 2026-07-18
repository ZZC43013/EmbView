# 电气参数数据文件格式规范 (Electrical File Format)

## 文档版本
v1.0

## 适用范围
数据手册（Datasheet, DS）中提取的电气特性、时序参数、温度范围等物理参数，独立存放于 `data/datasheets/` 目录。

与 `{chip}.pins.json`（引脚封装）并列，同属 DS 提取产物。

---

## 一、文件命名

```
data/datasheets/{chip}.electrical.json
```

示例：
- `STM32F103xx.electrical.json`

---

## 二、顶层结构

```json
{
  "$schema": "electrical/v1.0",
  "device": { ... },
  "source": "datasheet",
  "source_files": ["cd00171190.pdf"],
  "extracted_at": "2026-07-17T22:00:00",
  "categories": {
    "power": { ... },
    "gpio": { ... },
    "clock": { ... },
    "thermal": { ... },
    "reset": { ... },
    "current_consumption": { ... },
    "input_output": { ... },
    "adc": { ... },
    "debug": { ... }
  }
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `$schema` | string | ✅ | 固定值 `"electrical/v1.0"` |
| `device` | Device | ✅ | 芯片基本信息（同 pins.json） |
| `source` | string | ✅ | 来源：`datasheet` / `manual` |
| `source_files` | string[] | ✅ | 来源 PDF 文件名列表 |
| `extracted_at` | string | ❌ | 提取时间 ISO 8601 |
| `categories` | object | ✅ | 参数分类，键为分类名 |

---

## 三、参数分类 (categories)

### 3.1 分类总览

| 分类键 | 说明 | 典型参数 |
|--------|------|---------|
| `power` | 供电电压与功耗 | VDD 范围、功耗、上电电流 |
| `gpio` | GPIO 电气特性 | 输入/输出电压阈值、驱动电流 |
| `clock` | 时序参数 | 时钟频率、建立/保持时间 |
| `thermal` | 温度范围 | 工作/存储温度、结温 |
| `reset` | 复位参数 | 复位阈值、复位脉冲宽度 |
| `current_consumption` | 功耗电流 | 各模式电流（Run/Stop/Standby） |
| `input_output` | IO 特性 | 漏电流、上下拉电阻、电容 |
| `adc` | ADC 特性 | 分辨率、采样率、INL/DNL |
| `debug` | 调试接口 | SWD/JTAG 电压、频率 |

每个分类下是 `Parameter` 对象数组，允许分类为空数组。

---

## 四、Parameter 结构

每个分类下的参数项统一结构：

```json
{
  "name": "VDD",
  "symbol": "VDD",
  "description": { "en": "Supply voltage", "zh": "供电电压" },
  "min": 2.0,
  "typ": 3.3,
  "max": 3.6,
  "unit": "V",
  "conditions": "VDD = 2.0 to 3.6V, TA = -40 to +85°C",
  "notes": "..."
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| name | string | ✅ | 参数名（英文标识，如 `VDD`） |
| symbol | string | ❌ | 数据手册中的符号（含下标如 `I_DD`） |
| description | Description | ❌ | 双语描述 |
| min | number \| null | ❌ | 最小值，无下限为 null |
| typ | number \| null | ❌ | 典型值 |
| max | number \| null | ❌ | 最大值，无上限为 null |
| unit | string | ❌ | 单位（V/mA/μA/MHz/°C/Ω/pF/ns） |
| conditions | string | ❌ | 测试条件 |
| notes | string | ❌ | 附加说明 |

**值类型约定**：
- 数值字段统一为 `number` 或 `null`，不混用字符串
- 科学计数法允许：`1.2e-6` 表示 1.2 μA
- 禁止使用 `"2.0 to 3.6"` 这种范围字符串，必须拆分为 `min`/`max`

---

## 五、各分类参数清单

### 5.1 power（供电电压与功耗）

| name | 说明 | unit |
|------|------|------|
| `VDD` | 主供电电压 | V |
| `VDDA` | 模拟供电电压 | V |
| `VBAT` | 备份电源电压 | V |
| `VPP` | 编程电压 | V |
| `P_total` | 总功耗 | W |
| `I_powerup` | 上电电流 | mA |

### 5.2 gpio（GPIO 电气特性）

| name | 说明 | unit |
|------|------|------|
| `V_IL` | 输入低电平 | V |
| `V_IH` | 输入高电平 | V |
| `V_OL` | 输出低电平 | V |
| `V_OH` | 输出高电平 | V |
| `I_sink` | 灌电流 | mA |
| `I_source` | 拉电流 | mA |
| `I_leak` | 输入漏电流 | μA |
| `R_pullup` | 内部上拉电阻 | kΩ |
| `R_pulldown` | 内部下拉电阻 | kΩ |

### 5.3 clock（时序参数）

| name | 说明 | unit |
|------|------|------|
| `f_HSE` | 外部高速时钟频率 | MHz |
| `f_HSI` | 内部高速时钟频率 | MHz |
| `f_LSE` | 外部低速时钟频率 | kHz |
| `f_LSI` | 内部低速时钟频率 | kHz |
| `f_SYS` | 系统时钟最大频率 | MHz |
| `f_APB1` | APB1 最大频率 | MHz |
| `f_APB2` | APB2 最大频率 | MHz |
| `t_su` | 建立时间 | ns |
| `t_hd` | 保持时间 | ns |
| `t_pd` | 传播延迟 | ns |

### 5.4 thermal（温度范围）

| name | 说明 | unit |
|------|------|------|
| `T_operating` | 工作温度范围 | °C |
| `T_storage` | 存储温度范围 | °C |
| `T_junction` | 最大结温 | °C |
| `θ_ja` | 结到环境热阻 | °C/W |
| `θ_jc` | 结到外壳热阻 | °C/W |

### 5.5 reset（复位参数）

| name | 说明 | unit |
|------|------|------|
| `V_POR` | 上电复位阈值 | V |
| `V_PDR` | 掉电复位阈值 | V |
| `t_POR` | 上电复位脉冲宽度 | μs |
| `V_BOR` | 掉电复位阈值 | V |
| `t_NRST` | NRST 最小脉冲宽度 | ns |

### 5.6 current_consumption（功耗电流）

| name | 说明 | unit |
|------|------|------|
| `I_Run` | Run 模式电流 | mA |
| `I_Sleep` | Sleep 模式电流 | mA |
| `I_Stop` | Stop 模式电流 | μA |
| `I_Standby` | Standby 模式电流 | μA |
| `I_VBAT` | VBAT 模式电流 | μA |
| `I_Backup` | 备份域电流 | μA |

### 5.7 input_output（IO 特性）

| name | 说明 | unit |
|------|------|------|
| `C_io` | 引脚电容 | pF |
| `I_input_leak` | 输入漏电流 | μA |
| `R_output` | 输出阻抗 | Ω |

### 5.8 adc（ADC 特性）

| name | 说明 | unit |
|------|------|------|
| `resolution` | ADC 分辨率 | bit |
| `f_sample` | 最大采样率 | MSPS |
| `INL` | 积分非线性 | LSB |
| `DNL` | 微分非线性 | LSB |
| `V_ref` | 参考电压 | V |

### 5.9 debug（调试接口）

| name | 说明 | unit |
|------|------|------|
| `V_SWD` | SWD 电压 | V |
| `f_SWD` | SWD 最大频率 | MHz |
| `f_JTAG` | JTAG 最大频率 | MHz |

---

## 六、提取策略

### 6.1 LLM 提取流程

1. **章节定位**：ChapterWalker 识别 `electrical` / `thermal` / `timing` 章节类型
2. **表格优先**：电气参数表格是结构化数据，LLM 提取后直接填充 `min`/`typ`/`max`/`unit`
3. **文本补充**：部分参数在正文描述中（如 "The maximum system clock frequency is 72 MHz"），需 LLM 识别

### 6.2 单位标准化

提取时统一为 SI 单位：
- 电压：V
- 电流：μA（小于 1mA）/ mA（大于等于 1mA）/ A（大于 1A）
- 频率：Hz / kHz / MHz / GHz
- 时间：ns / μs / ms / s
- 温度：°C
- 电阻：Ω / kΩ / MΩ
- 电容：pF / nF / μF

### 6.3 缺失值处理

| 场景 | 填充值 |
|------|--------|
| 数据手册未给出 | `null` |
| 参数不适用本芯片 | 整个 Parameter 项不出现 |
| 无最小值（如 VDD 无下限） | `min: null` |
| 无最大值（如理想情况） | `max: null` |

---

## 七、与前端的关系

1. **只读展示**：电气参数为静态数据，前端只渲染不编辑
2. **表格呈现**：按分类（power/gpio/clock...）分 Tab 展示
3. **条件高亮**：超出 min/max 范围的值用红色标记
4. **加载流程**：与 pins.json 一起从 `data/datasheets/` 加载

---

## 八、示例文件

参见 `data/datasheets/STM32F103xx.electrical.json`。
