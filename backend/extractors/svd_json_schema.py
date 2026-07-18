"""
SVD-like JSON 数据格式规范

设计目标：
1. 贴近 ARM CMSIS SVD 标准格式
2. 支持中英文双语描述
3. 每个外设实例独立（GPIOA、GPIOB 各自有独立条目）
4. 基地址必填
5. 支持枚举值、中断、时钟等元数据
6. 可从PDF数据手册自动生成

格式结构：
{
  "$schema": "https://example.com/svd-json/v1.0/schema.json",
  "device": {
    "name": "STM32F103C8T6",
    "vendor": "STMicroelectronics",
    "family": "STM32F1",
    "series": "STM32F103",
    "core": "ARM Cortex-M3",
    "core_revision": "r2p0",
    "address_unit_bits": 8,
    "width": 32,
    "description": {
      "en": "STM32F103C8T6 ARM Cortex-M3 Microcontroller",
      "zh": "STM32F103C8T6 ARM Cortex-M3 微控制器"
    }
  },
  "peripherals": [
    {
      "name": "GPIOA",
      "version": "1.0",
      "description": {
        "en": "General-purpose I/O port A",
        "zh": "通用I/O端口A"
      },
      "group_name": "GPIO",
      "base_address": 0x40010800,
      "address_block": {
        "offset": 0x00000000,
        "size": 0x00000020,
        "usage": "registers"
      },
      "interrupts": [
        {
          "name": "EXTI0",
          "value": 6,
          "description": {
            "en": "External interrupt line 0",
            "zh": "外部中断线0"
          }
        }
      ],
      "registers": [
        {
          "name": "CRL",
          "description": {
            "en": "Port configuration register low",
            "zh": "端口配置寄存器低"
          },
          "address_offset": 0x00,
          "size": 32,
          "access": "read-write",
          "reset_value": 0x44444444,
          "reset_mask": 0xFFFFFFFF,
          "fields": [
            {
              "name": "CNF0",
              "description": {
                "en": "Port x configuration bits 0",
                "zh": "端口x配置位0"
              },
              "bit_offset": 0,
              "bit_width": 2,
              "access": "read-write",
              "enumerated_values": [
                {
                  "name": "ANALOG",
                  "value": 0,
                  "description": {
                    "en": "Analog mode",
                    "zh": "模拟模式"
                  }
                },
                {
                  "name": "FLOATING",
                  "value": 1,
                  "description": {
                    "en": "Floating input",
                    "zh": "浮空输入"
                  }
                },
                {
                  "name": "PULL",
                  "value": 2,
                  "description": {
                    "en": "Input with pull-up/pull-down",
                    "zh": "上拉/下拉输入"
                  }
                },
                {
                  "name": "ALT_PUSH_PULL",
                  "value": 3,
                  "description": {
                    "en": "Alternate function push-pull",
                    "zh": "复用推挽输出"
                  }
                }
              ]
            }
          ]
        }
      ]
    }
  ]
}
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import List, Optional, Dict, Any, Union


@dataclass
class Description:
    en: str = ""
    zh: str = ""

    def to_dict(self):
        return {"en": self.en, "zh": self.zh}

    @classmethod
    def from_dict(cls, data: dict) -> "Description":
        return cls(en=data.get("en", ""), zh=data.get("zh", ""))

    @classmethod
    def from_text(cls, text: str) -> "Description":
        """从混合文本中提取中英文描述"""
        en_parts = []
        zh_parts = []
        for char in text:
            if '\u4e00' <= char <= '\u9fff':
                zh_parts.append(char)
            else:
                en_parts.append(char)
        return cls(en=''.join(en_parts).strip(), zh=''.join(zh_parts).strip())


@dataclass
class AddressBlock:
    offset: int = 0
    size: int = 0
    usage: str = "registers"

    def to_dict(self):
        return asdict(self)


@dataclass
class Interrupt:
    name: str = ""
    value: int = 0
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "name": self.name,
            "value": self.value,
            "description": self.description.to_dict()
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Interrupt":
        return cls(
            name=data.get("name", ""),
            value=data.get("value", 0),
            description=Description.from_dict(data.get("description", {}))
        )


@dataclass
class EnumeratedValue:
    name: str = ""
    value: int = 0
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "name": self.name,
            "value": self.value,
            "description": self.description.to_dict()
        }

    @classmethod
    def from_dict(cls, data: dict) -> "EnumeratedValue":
        return cls(
            name=data.get("name", ""),
            value=data.get("value", 0),
            description=Description.from_dict(data.get("description", {}))
        )


@dataclass
class Field:
    name: str = ""
    description: Description = field(default_factory=Description)
    bit_offset: int = 0
    bit_width: int = 1
    access: str = "read-write"
    enumerated_values: List[EnumeratedValue] = field(default_factory=list)
    write_constraint: Optional[str] = None

    def to_dict(self):
        return {
            "name": self.name,
            "description": self.description.to_dict(),
            "bit_offset": self.bit_offset,
            "bit_width": self.bit_width,
            "access": self.access,
            "enumerated_values": [ev.to_dict() for ev in self.enumerated_values],
            "write_constraint": self.write_constraint
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Field":
        return cls(
            name=data.get("name", ""),
            description=Description.from_dict(data.get("description", {})),
            bit_offset=data.get("bit_offset", 0),
            bit_width=data.get("bit_width", 1),
            access=data.get("access", "read-write"),
            enumerated_values=[EnumeratedValue.from_dict(ev) for ev in data.get("enumerated_values", [])],
            write_constraint=data.get("write_constraint")
        )


@dataclass
class Register:
    name: str = ""
    description: Description = field(default_factory=Description)
    address_offset: int = 0
    size: int = 32
    access: str = "read-write"
    reset_value: Optional[int] = None
    reset_mask: Optional[int] = None
    fields: List[Field] = field(default_factory=list)

    def to_dict(self):
        result = {
            "name": self.name,
            "description": self.description.to_dict(),
            "address_offset": self.address_offset,
            "size": self.size,
            "access": self.access,
            "fields": [f.to_dict() for f in self.fields]
        }
        if self.reset_value is not None:
            result["reset_value"] = self.reset_value
        if self.reset_mask is not None:
            result["reset_mask"] = self.reset_mask
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "Register":
        return cls(
            name=data.get("name", ""),
            description=Description.from_dict(data.get("description", {})),
            address_offset=data.get("address_offset", 0),
            size=data.get("size", 32),
            access=data.get("access", "read-write"),
            reset_value=data.get("reset_value"),
            reset_mask=data.get("reset_mask"),
            fields=[Field.from_dict(f) for f in data.get("fields", [])]
        )


@dataclass
class Peripheral:
    name: str = ""
    version: str = "1.0"
    description: Description = field(default_factory=Description)
    group_name: str = ""
    base_address: int = 0
    address_block: AddressBlock = field(default_factory=AddressBlock)
    interrupts: List[Interrupt] = field(default_factory=list)
    registers: List[Register] = field(default_factory=list)
    derived_from: str = ""
    instance_of: str = ""

    def to_dict(self):
        result = {
            "name": self.name,
            "version": self.version,
            "description": self.description.to_dict(),
            "group_name": self.group_name,
            "base_address": self.base_address,
            "address_block": self.address_block.to_dict(),
            "interrupts": [i.to_dict() for i in self.interrupts],
            "registers": [r.to_dict() for r in self.registers],
        }
        if self.derived_from:
            result["derived_from"] = self.derived_from
        if self.instance_of:
            result["instance_of"] = self.instance_of
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "Peripheral":
        return cls(
            name=data.get("name", ""),
            version=data.get("version", "1.0"),
            description=Description.from_dict(data.get("description", {})),
            group_name=data.get("group_name", ""),
            base_address=data.get("base_address", 0),
            address_block=AddressBlock(**data.get("address_block", {})),
            interrupts=[Interrupt.from_dict(i) for i in data.get("interrupts", [])],
            registers=[Register.from_dict(r) for r in data.get("registers", [])],
            derived_from=data.get("derived_from", ""),
            instance_of=data.get("instance_of", ""),
        )


@dataclass
class Device:
    name: str = ""
    vendor: str = ""
    family: str = ""
    series: str = ""
    core: str = ""
    core_revision: str = ""
    address_unit_bits: int = 8
    width: int = 32
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "name": self.name,
            "vendor": self.vendor,
            "family": self.family,
            "series": self.series,
            "core": self.core,
            "core_revision": self.core_revision,
            "address_unit_bits": self.address_unit_bits,
            "width": self.width,
            "description": self.description.to_dict()
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Device":
        return cls(
            name=data.get("name", ""),
            vendor=data.get("vendor", ""),
            family=data.get("family", ""),
            series=data.get("series", ""),
            core=data.get("core", ""),
            core_revision=data.get("core_revision", ""),
            address_unit_bits=data.get("address_unit_bits", 8),
            width=data.get("width", 32),
            description=Description.from_dict(data.get("description", {}))
        )


@dataclass
class PeripheralGroup:
    """外设分组关联信息"""
    name: str = ""
    description: Description = field(default_factory=Description)
    members: List[str] = field(default_factory=list)

    def to_dict(self):
        return {
            "name": self.name,
            "description": self.description.to_dict(),
            "members": self.members,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PeripheralGroup":
        return cls(
            name=data.get("name", ""),
            description=Description.from_dict(data.get("description", {})),
            members=data.get("members", []),
        )


@dataclass
class PeripheralRelation:
    """外设间关联关系（由 Agent 推理生成）"""
    source: str = ""
    target: str = ""
    relation_type: str = ""  # depends_on / shares_bus / shares_interrupt / similar_function / shares_dma
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "source": self.source,
            "target": self.target,
            "relation_type": self.relation_type,
            "description": self.description.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PeripheralRelation":
        return cls(
            source=data.get("source", ""),
            target=data.get("target", ""),
            relation_type=data.get("relation_type", ""),
            description=Description.from_dict(data.get("description", {})),
        )


@dataclass
class BusTopology:
    """总线拓扑信息（由 Agent 推理生成）"""
    bus_name: str = ""       # AHB / APB1 / APB2
    bus_type: str = ""       # AHB / APB
    peripherals: List[str] = field(default_factory=list)
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "bus_name": self.bus_name,
            "bus_type": self.bus_type,
            "peripherals": self.peripherals,
            "description": self.description.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "BusTopology":
        return cls(
            bus_name=data.get("bus_name", ""),
            bus_type=data.get("bus_type", ""),
            peripherals=data.get("peripherals", []),
            description=Description.from_dict(data.get("description", {})),
        )


@dataclass
class MemoryRegion:
    """存储器区域（Flash / RAM / ROM / 外设寄存器空间等）"""
    name: str = ""                    # 如 "Flash", "SRAM", "Peripherals"
    region_type: str = ""             # flash / ram / rom / peripheral / otp / option_bytes
    base_address: int = 0
    size: int = 0                     # 字节数
    access: str = "read-write"        # read-only / write-only / read-write
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "name": self.name,
            "region_type": self.region_type,
            "base_address": self.base_address,
            "size": self.size,
            "access": self.access,
            "description": self.description.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "MemoryRegion":
        return cls(
            name=data.get("name", ""),
            region_type=data.get("region_type", ""),
            base_address=data.get("base_address", 0),
            size=data.get("size", 0),
            access=data.get("access", "read-write"),
            description=Description.from_dict(data.get("description", {})),
        )


@dataclass
class PinAlternateFunction:
    """引脚复用功能"""
    name: str = ""                    # 如 "SPI2_NSS"
    peripheral: str = ""              # 关联的外设在 peripherals 列表中的 name
    function_num: int = 0             # AF 编号（如 AF0, AF1），0 表示主功能
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "name": self.name,
            "peripheral": self.peripheral,
            "function_num": self.function_num,
            "description": self.description.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PinAlternateFunction":
        return cls(
            name=data.get("name", ""),
            peripheral=data.get("peripheral", ""),
            function_num=data.get("function_num", 0),
            description=Description.from_dict(data.get("description", {})),
        )


@dataclass
class Pin:
    """芯片引脚定义"""
    number: int = 0                   # 引脚号（从 1 开始）
    name: str = ""                    # 引脚名，如 "PA0" / "PB12" / "VDD"
    pin_type: str = ""                # power / ground / gpio / reset / clock / debug / analog / boot / nc
    port: str = ""                    # GPIO 端口，如 "GPIOA"；非 GPIO 留空
    bit_position: int = -1            # 在端口中的 bit 位（0-15），非 GPIO 为 -1
    analog_channel: str = ""          # 模拟通道号（如 ADC1_IN0）
    description: Description = field(default_factory=Description)
    alternate_functions: List[PinAlternateFunction] = field(default_factory=list)

    def to_dict(self):
        result = {
            "number": self.number,
            "name": self.name,
            "pin_type": self.pin_type,
            "port": self.port,
            "bit_position": self.bit_position,
            "analog_channel": self.analog_channel,
            "description": self.description.to_dict(),
            "alternate_functions": [af.to_dict() for af in self.alternate_functions],
        }
        return result

    @classmethod
    def from_dict(cls, data: dict) -> "Pin":
        return cls(
            number=data.get("number", 0),
            name=data.get("name", ""),
            pin_type=data.get("pin_type", ""),
            port=data.get("port", ""),
            bit_position=data.get("bit_position", -1),
            analog_channel=data.get("analog_channel", ""),
            description=Description.from_dict(data.get("description", {})),
            alternate_functions=[PinAlternateFunction.from_dict(af) for af in data.get("alternate_functions", [])],
        )


@dataclass
class Package:
    """封装定义"""
    name: str = ""                    # 如 "LQFP48", "QFP100", "BGA144"
    package_type: str = ""            # lqfp / qfp / bga / qfn / sop / dip / wlcsp
    pin_count: int = 0
    description: Description = field(default_factory=Description)
    pins: List[Pin] = field(default_factory=list)

    def to_dict(self):
        return {
            "name": self.name,
            "package_type": self.package_type,
            "pin_count": self.pin_count,
            "description": self.description.to_dict(),
            "pins": [p.to_dict() for p in self.pins],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Package":
        return cls(
            name=data.get("name", ""),
            package_type=data.get("package_type", ""),
            pin_count=data.get("pin_count", 0),
            description=Description.from_dict(data.get("description", {})),
            pins=[Pin.from_dict(p) for p in data.get("pins", [])],
        )


@dataclass
class GlobalInterrupt:
    """全局中断向量表条目（比 per-peripheral interrupt 更完整）"""
    irq_num: int = 0                  # IRQ 编号
    name: str = ""                    # 中断名，如 "EXTI0_IRQn"
    description: Description = field(default_factory=Description)
    peripheral: str = ""              # 关联外设
    position: int = 0                 # 在向量表中的位置

    def to_dict(self):
        return {
            "irq_num": self.irq_num,
            "name": self.name,
            "description": self.description.to_dict(),
            "peripheral": self.peripheral,
            "position": self.position,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "GlobalInterrupt":
        return cls(
            irq_num=data.get("irq_num", 0),
            name=data.get("name", ""),
            description=Description.from_dict(data.get("description", {})),
            peripheral=data.get("peripheral", ""),
            position=data.get("position", 0),
        )


@dataclass
class DmaChannel:
    """DMA 通道映射"""
    dma_name: str = ""                # 如 "DMA1"
    channel: int = 0                  # 通道号（1-7 等）
    request_source: str = ""          # DMA 请求来源，如 "SPI2_RX"
    peripheral: str = ""              # 关联外设
    direction: str = ""               # peripheral_to_memory / memory_to_peripheral / memory_to_memory
    priority: str = ""                # low / medium / high / very_high
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "dma_name": self.dma_name,
            "channel": self.channel,
            "request_source": self.request_source,
            "peripheral": self.peripheral,
            "direction": self.direction,
            "priority": self.priority,
            "description": self.description.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "DmaChannel":
        return cls(
            dma_name=data.get("dma_name", ""),
            channel=data.get("channel", 0),
            request_source=data.get("request_source", ""),
            peripheral=data.get("peripheral", ""),
            direction=data.get("direction", ""),
            priority=data.get("priority", ""),
            description=Description.from_dict(data.get("description", {})),
        )


@dataclass
class ClockSource:
    """时钟源"""
    name: str = ""                    # 如 "HSE", "HSI", "LSE", "LSI", "PLL"
    frequency: int = 0                # 频率 Hz
    type: str = ""                    # internal / external / pll / rtc / audio
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "name": self.name,
            "frequency": self.frequency,
            "type": self.type,
            "description": self.description.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ClockSource":
        return cls(
            name=data.get("name", ""),
            frequency=data.get("frequency", 0),
            type=data.get("type", ""),
            description=Description.from_dict(data.get("description", {})),
        )


@dataclass
class ClockTree:
    """时钟树"""
    sources: List[ClockSource] = field(default_factory=list)
    core_clock: int = 0               # 内核时钟频率 Hz（SYSCLK）
    bus_clocks: Dict[str, int] = field(default_factory=dict)  # 如 {"AHB": 72000000, "APB1": 36000000, "APB2": 72000000}
    peripheral_clocks: Dict[str, int] = field(default_factory=dict)  # 外设时钟频率 {"GPIOA": 72000000, ...}
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "sources": [s.to_dict() for s in self.sources],
            "core_clock": self.core_clock,
            "bus_clocks": self.bus_clocks,
            "peripheral_clocks": self.peripheral_clocks,
            "description": self.description.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ClockTree":
        return cls(
            sources=[ClockSource.from_dict(s) for s in data.get("sources", [])],
            core_clock=data.get("core_clock", 0),
            bus_clocks=data.get("bus_clocks", {}),
            peripheral_clocks=data.get("peripheral_clocks", {}),
            description=Description.from_dict(data.get("description", {})),
        )


@dataclass
class FlashSector:
    """Flash 扇区/页组织"""
    name: str = ""                    # 如 "Sector 0" / "Page 0"
    sector_type: str = ""             # sector / page / block
    offset: int = 0                   # 相对 Flash 基地址的偏移
    size: int = 0                     # 字节数
    address: int = 0                  # 绝对地址
    protection: str = ""              # none / read_protected / write_protected / read_write_protected
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "name": self.name,
            "sector_type": self.sector_type,
            "offset": self.offset,
            "size": self.size,
            "address": self.address,
            "protection": self.protection,
            "description": self.description.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "FlashSector":
        return cls(
            name=data.get("name", ""),
            sector_type=data.get("sector_type", ""),
            offset=data.get("offset", 0),
            size=data.get("size", 0),
            address=data.get("address", 0),
            protection=data.get("protection", ""),
            description=Description.from_dict(data.get("description", {})),
        )


@dataclass
class ClockEnableBit:
    """外设时钟使能位映射"""
    peripheral: str = ""              # 外设名，如 "USART1"
    register: str = ""                # 时钟使能寄存器名，如 "RCC_APB2ENR"
    bit_position: int = 0             # bit 位置（0-31）
    bit_name: str = ""                # bit 名称，如 "USART1EN"
    bus: str = ""                     # 所在总线，如 "APB2"
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "peripheral": self.peripheral,
            "register": self.register,
            "bit_position": self.bit_position,
            "bit_name": self.bit_name,
            "bus": self.bus,
            "description": self.description.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ClockEnableBit":
        return cls(
            peripheral=data.get("peripheral", ""),
            register=data.get("register", ""),
            bit_position=data.get("bit_position", 0),
            bit_name=data.get("bit_name", ""),
            bus=data.get("bus", ""),
            description=Description.from_dict(data.get("description", {})),
        )


@dataclass
class BootMode:
    """启动模式"""
    name: str = ""                    # 如 "Flash boot" / "System memory boot"
    mode: str = ""                    # flash / system_memory / sram / usb / none
    config: Dict[str, Any] = field(default_factory=dict)  # 如 {"BOOT0": 0, "BOOT1": 0}
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "name": self.name,
            "mode": self.mode,
            "config": self.config,
            "description": self.description.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "BootMode":
        return cls(
            name=data.get("name", ""),
            mode=data.get("mode", ""),
            config=data.get("config", {}),
            description=Description.from_dict(data.get("description", {})),
        )


@dataclass
class PowerMode:
    """低功耗模式"""
    name: str = ""                    # 如 "Sleep" / "Stop" / "Standby"
    mode: str = ""                    # sleep / stop / standby / shutdown / deep_sleep
    entry: str = ""                   # 进入方式，如 "WFI" / "WFE" / "SLEEPDEEP"
    wakeup_sources: List[str] = field(default_factory=list)  # 唤醒源
    description: Description = field(default_factory=Description)

    def to_dict(self):
        return {
            "name": self.name,
            "mode": self.mode,
            "entry": self.entry,
            "wakeup_sources": self.wakeup_sources,
            "description": self.description.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PowerMode":
        return cls(
            name=data.get("name", ""),
            mode=data.get("mode", ""),
            entry=data.get("entry", ""),
            wakeup_sources=data.get("wakeup_sources", []),
            description=Description.from_dict(data.get("description", {})),
        )


@dataclass
class SvdJsonDocument:
    schema: str = "https://trae-cn.mchost.guru/svd-json/v2.0/schema.json"
    device: Device = field(default_factory=Device)
    peripherals: List[Peripheral] = field(default_factory=list)
    # 提取来源标识："pdf"（从PDF手册LLM提取）或 "svd"（从SVD XML正则+LLM提取）
    source: str = ""
    groups: List[PeripheralGroup] = field(default_factory=list)
    relations: List[PeripheralRelation] = field(default_factory=list)
    bus_topology: List[BusTopology] = field(default_factory=list)
    memory_map: List[MemoryRegion] = field(default_factory=list)
    flash_sectors: List[FlashSector] = field(default_factory=list)
    packages: List[Package] = field(default_factory=list)
    interrupts: List[GlobalInterrupt] = field(default_factory=list)
    dma_channels: List[DmaChannel] = field(default_factory=list)
    clock_tree: ClockTree = field(default_factory=ClockTree)
    clock_enable_bits: List[ClockEnableBit] = field(default_factory=list)
    boot_modes: List[BootMode] = field(default_factory=list)
    power_modes: List[PowerMode] = field(default_factory=list)

    def to_dict(self):
        result = {
            "$schema": self.schema,
            "device": self.device.to_dict(),
            "peripherals": [p.to_dict() for p in self.peripherals],
            "source": self.source,
            "groups": [g.to_dict() for g in self.groups],
            "relations": [r.to_dict() for r in self.relations],
            "bus_topology": [b.to_dict() for b in self.bus_topology],
            "memory_map": [m.to_dict() for m in self.memory_map],
            "flash_sectors": [f.to_dict() for f in self.flash_sectors],
            "packages": [p.to_dict() for p in self.packages],
            "interrupts": [i.to_dict() for i in self.interrupts],
            "dma_channels": [d.to_dict() for d in self.dma_channels],
            "clock_tree": self.clock_tree.to_dict(),
            "clock_enable_bits": [c.to_dict() for c in self.clock_enable_bits],
            "boot_modes": [b.to_dict() for b in self.boot_modes],
            "power_modes": [p.to_dict() for p in self.power_modes],
        }
        return result

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict) -> "SvdJsonDocument":
        return cls(
            schema=data.get("$schema", ""),
            device=Device.from_dict(data.get("device", {})),
            peripherals=[Peripheral.from_dict(p) for p in data.get("peripherals", [])],
            source=data.get("source", ""),
            groups=[PeripheralGroup.from_dict(g) for g in data.get("groups", [])],
            relations=[PeripheralRelation.from_dict(r) for r in data.get("relations", [])],
            bus_topology=[BusTopology.from_dict(b) for b in data.get("bus_topology", [])],
            memory_map=[MemoryRegion.from_dict(m) for m in data.get("memory_map", [])],
            flash_sectors=[FlashSector.from_dict(f) for f in data.get("flash_sectors", [])],
            packages=[Package.from_dict(p) for p in data.get("packages", [])],
            interrupts=[GlobalInterrupt.from_dict(i) for i in data.get("interrupts", [])],
            dma_channels=[DmaChannel.from_dict(d) for d in data.get("dma_channels", [])],
            clock_tree=ClockTree.from_dict(data.get("clock_tree", {})),
            clock_enable_bits=[ClockEnableBit.from_dict(c) for c in data.get("clock_enable_bits", [])],
            boot_modes=[BootMode.from_dict(b) for b in data.get("boot_modes", [])],
            power_modes=[PowerMode.from_dict(p) for p in data.get("power_modes", [])],
        )

    @classmethod
    def from_json(cls, json_str: str) -> "SvdJsonDocument":
        return cls.from_dict(json.loads(json_str))

    @classmethod
    def from_file(cls, filepath: Union[str, Path]) -> "SvdJsonDocument":
        with open(filepath, 'r', encoding='utf-8') as f:
            return cls.from_json(f.read())

    def save(self, filepath: Union[str, Path]):
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(self.to_json())

    def get_peripheral(self, name: str) -> Optional[Peripheral]:
        for p in self.peripherals:
            if p.name == name:
                return p
        return None

    def get_register(self, periph_name: str, reg_name: str) -> Optional[Register]:
        periph = self.get_peripheral(periph_name)
        if periph:
            for r in periph.registers:
                if r.name == reg_name:
                    return r
        return None

    def all_registers(self) -> List[Dict[str, Any]]:
        """返回所有寄存器的扁平列表（含完整地址）"""
        result = []
        for periph in self.peripherals:
            for reg in periph.registers:
                result.append({
                    "peripheral": periph.name,
                    "group": periph.group_name,
                    "name": reg.name,
                    "address": periph.base_address + reg.address_offset,
                    "offset": reg.address_offset,
                    "size": reg.size,
                    "access": reg.access,
                    "reset_value": reg.reset_value,
                    "description": reg.description.to_dict(),
                    "periph_description": periph.description.to_dict()
                })
        return result
