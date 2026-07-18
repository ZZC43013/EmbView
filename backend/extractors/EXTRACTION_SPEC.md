# SVD JSON 提取器输出规范

## 文档版本
v2.0

---

## 一、核心数据结构

### 1.1 Device（设备信息）
| 字段 | 类型 | 必填 | 说明 | 提取来源 |
|------|------|------|------|----------|
| name | string | ✅ | 芯片完整型号 | PDF标题页 |
| vendor | string | ✅ | 厂商名称 | 固定 "STMicroelectronics" |
| family | string | ✅ | 芯片系列 | PDF标题（如 "STM32F1"） |
| series | string | ✅ | 芯片子系列 | PDF标题（如 "STM32F103"） |
| core | string | ✅ | 内核类型 | PDF标题或章节 |
| width | int | ✅ | 数据总线位宽 | 固定 32 |
| description.en | string | ✅ | 英文描述 | PDF标题 |
| description.zh | string | ✅ | 中文描述 | PDF标题 |

### 1.2 Peripheral（外设）
| 字段 | 类型 | 必填 | 说明 | 提取来源 |
|------|------|------|------|----------|
| name | string | ✅ | 外设名称 | 章节标题（如 "GPIOA"） |
| base_address | int | ✅ | 基地址（十六进制） | PDF内存映射表或预定义映射 |
| group_name | string | ✅ | 分组名 | 预定义映射（GPIO/Timer/Analog等） |
| description.en | string | ✅ | 英文描述 | 章节标题 |
| description.zh | string | ✅ | 中文描述 | 章节标题 |
| registers | array | ✅ | 寄存器列表 | 章节中的寄存器描述表 |

### 1.3 Register（寄存器）
| 字段 | 类型 | 必填 | 说明 | 提取来源 |
|------|------|------|------|----------|
| name | string | ✅ | 寄存器名 | 表格或标题 |
| address_offset | int | ✅ | 地址偏移 | 表格 |
| size | int | ✅ | 位宽 | 表格或固定32 |
| access | string | ✅ | 访问类型 | 表格（read-write/read-only/write-only） |
| reset_value | int | ❌ | 复位值 | 表格 |
| description.en | string | ✅ | 英文描述 | 表格 |
| description.zh | string | ✅ | 中文描述 | 表格 |
| fields | array | ✅ | 位域列表 | 位域图和描述 |

### 1.4 Field（位域）
| 字段 | 类型 | 必填 | 说明 | 提取来源 |
|------|------|------|------|----------|
| name | string | ✅ | 位域名 | 位图或描述 |
| bit_offset | int | ✅ | 起始位偏移 | 位图 |
| bit_width | int | ✅ | 位宽 | 位图 |
| access | string | ✅ | 访问类型 | 描述 |
| description.en | string | ✅ | 英文描述 | 描述表格 |
| description.zh | string | ✅ | 中文描述 | 描述表格 |
| enumerated_values | array | ❌ | 枚举值列表 | 描述表格 |

### 1.5 Package & Pin（封装与引脚） ⚠️ 关键缺失
| 字段 | 类型 | 必填 | 说明 | 提取来源 |
|------|------|------|------|----------|
| packages[].name | string | ✅ | 封装名称 | PDF引脚配置章节 |
| packages[].package_type | string | ✅ | 封装类型 | lqfp/qfp/bga/qfn/sop |
| packages[].pin_count | int | ✅ | 引脚总数 | PDF引脚配置章节 |
| packages[].pins[].number | int | ✅ | 引脚编号（1-indexed） | 引脚图或表格 |
| packages[].pins[].name | string | ✅ | 引脚名称 | 引脚图或表格 |
| packages[].pins[].pin_type | string | ✅ | 引脚类型 | power/ground/gpio/reset/clock/debug/analog/boot |
| packages[].pins[].port | string | ❌ | GPIO端口（如 "GPIOA"） | 引脚名称推导 |
| packages[].pins[].bit_position | int | ❌ | GPIO位号（0-15） | 引脚名称推导 |
| packages[].pins[].description.en | string | ❌ | 英文描述 | 引脚描述 |
| packages[].pins[].description.zh | string | ❌ | 中文描述 | 引脚描述 |
| packages[].pins[].alternate_functions[] | array | ❌ | 复用功能列表 | 复用功能表 |

### 1.6 Memory Map（内存映射） ⚠️ 缺失
| 字段 | 类型 | 必填 | 说明 | 提取来源 |
|------|------|------|------|----------|
| memory_map[].name | string | ✅ | 区域名称 | 内存映射章节 |
| memory_map[].start_address | int | ✅ | 起始地址 | 内存映射表 |
| memory_map[].end_address | int | ✅ | 结束地址 | 内存映射表 |
| memory_map[].type | string | ✅ | 区域类型 | Flash/RAM/Peripheral/OTP |

### 1.7 Global Interrupt（全局中断） ⚠️ 缺失
| 字段 | 类型 | 必填 | 说明 | 提取来源 |
|------|------|------|------|----------|
| interrupts[].name | string | ✅ | 中断名称 | 中断向量表章节 |
| interrupts[].irq_num | int | ✅ | IRQ编号 | 中断向量表 |
| interrupts[].peripheral | string | ❌ | 关联外设 | 中断向量表 |

### 1.8 DMA Channel（DMA通道） ⚠️ 缺失
| 字段 | 类型 | 必填 | 说明 | 提取来源 |
|------|------|------|------|----------|
| dma_channels[].channel | int | ✅ | 通道号 | DMA章节 |
| dma_channels[].stream | int | ❌ | 流编号 | DMA章节 |
| dma_channels[].peripheral | string | ✅ | 关联外设 | DMA映射表 |

---

## 二、提取优先级

### P0 - 核心功能（必须实现）
1. ✅ Device 设备信息
2. ✅ Peripheral 外设列表
3. ✅ Register 寄存器定义
4. ✅ Field 位域定义
5. ⚠️ **Package & Pin 封装引脚信息** ← 当前缺失，前端引脚视图依赖

### P1 - 增强功能（建议实现）
1. ⚠️ Memory Map 内存映射
2. ⚠️ Global Interrupt 全局中断
3. ⚠️ DMA Channels DMA通道
4. ⚠️ Clock Tree 时钟树

### P2 - 扩展功能（可选）
1. Groups 外设分组
2. Relations 外设关系
3. Flash Sectors Flash扇区
4. Boot Modes 启动模式
5. Power Modes 电源模式

---

## 三、引脚提取规范

### 3.1 引脚类型分类
| 类型 | 含义 | 颜色 | 示例引脚 |
|------|------|------|----------|
| power | 电源引脚 | #f5576c | VDD, VCC, VBAT |
| ground | 地引脚 | #555555 | VSS, GND |
| gpio | 通用IO引脚 | #667eea | PA0-PA15, PB0-PB15 |
| reset | 复位引脚 | #f59e0b | NRST |
| clock | 时钟引脚 | #43e97b | OSC_IN, OSC_OUT, LSE |
| debug | 调试引脚 | #f093fb | PA13(JTMS), PA14(JTCK), PA15(JTDI) |
| analog | 模拟引脚 | #4facfe | VREF+, VREF-, ADC_IN |
| boot | 启动配置引脚 | #fa709a | BOOT0, BOOT1 |

### 3.2 复用功能提取
每个GPIO引脚需要提取其复用功能：
```json
{
  "name": "PA9",
  "pin_type": "gpio",
  "port": "GPIOA",
  "bit_position": 9,
  "alternate_functions": [
    {
      "name": "USART1_TX",
      "peripheral": "USART1",
      "description": { "en": "USART1 Transmit", "zh": "USART1发送" }
    },
    {
      "name": "TIM1_CH2",
      "peripheral": "TIM1",
      "description": { "en": "TIM1 Channel 2", "zh": "TIM1通道2" }
    }
  ]
}
```

---

## 四、输出文件格式

### 4.1 文件命名
```
{芯片型号}.svd.json
示例：STM32F103xx.svd.json
```

### 4.2 完整JSON结构示例
```json
{
  "$schema": "https://trae-cn.mchost.guru/svd-json/v2.0/schema.json",
  "device": { ... },
  "peripherals": [ ... ],
  "packages": [
    {
      "name": "LQFP48",
      "package_type": "lqfp",
      "pin_count": 48,
      "pins": [
        {
          "number": 1,
          "name": "VDD",
          "pin_type": "power",
          "description": { "en": "Power supply", "zh": "电源" }
        },
        {
          "number": 2,
          "name": "PA0",
          "pin_type": "gpio",
          "port": "GPIOA",
          "bit_position": 0,
          "alternate_functions": [...]
        }
      ]
    }
  ],
  "memory_map": [...],
  "interrupts": [...],
  "dma_channels": [...],
  "clock_tree": {...},
  "groups": [...],
  "relations": [...],
  "flash_sectors": [...],
  "clock_enable_bits": [...],
  "boot_modes": [...],
  "power_modes": [...]
}
```

---

## 五、当前问题总结

| 问题 | 严重程度 | 影响 |
|------|----------|------|
| 引脚数据完全缺失 | 🔴 高 | 前端引脚视图无法正常工作 |
| 内存映射缺失 | 🟡 中 | RAG检索基地址信息不完整 |
| 中断信息缺失 | 🟡 中 | 中断配置无法查询 |
| DMA通道缺失 | 🟡 中 | DMA配置无法查询 |
| 时钟树缺失 | 🟡 中 | 时钟配置无法查询 |

---

## 六、改进建议

1. **优先实现引脚提取**：在 `pdf_to_svd_json.py` 中添加 `_extract_packages` 方法，从PDF的引脚配置章节提取完整的引脚数据
2. **实现内存映射提取**：添加 `_extract_memory_map` 方法
3. **实现中断提取**：添加 `_extract_interrupts` 方法
4. **统一提取流程**：在 `extract_from_parsed` 中调用所有提取方法，生成完整的 SvdJsonDocument
