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
import re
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
class SvdJsonDocument:
    schema: str = "https://trae-cn.mchost.guru/svd-json/v1.0/schema.json"
    device: Device = field(default_factory=Device)
    peripherals: List[Peripheral] = field(default_factory=list)
    groups: List[PeripheralGroup] = field(default_factory=list)
    relations: List[PeripheralRelation] = field(default_factory=list)
    bus_topology: List[BusTopology] = field(default_factory=list)

    def to_dict(self):
        result = {
            "$schema": self.schema,
            "device": self.device.to_dict(),
            "peripherals": [p.to_dict() for p in self.peripherals],
        }
        if self.groups:
            result["groups"] = [g.to_dict() for g in self.groups]
        if self.relations:
            result["relations"] = [r.to_dict() for r in self.relations]
        if self.bus_topology:
            result["bus_topology"] = [b.to_dict() for b in self.bus_topology]
        return result

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict) -> "SvdJsonDocument":
        return cls(
            schema=data.get("$schema", ""),
            device=Device.from_dict(data.get("device", {})),
            peripherals=[Peripheral.from_dict(p) for p in data.get("peripherals", [])],
            groups=[PeripheralGroup.from_dict(g) for g in data.get("groups", [])],
            relations=[PeripheralRelation.from_dict(r) for r in data.get("relations", [])],
            bus_topology=[BusTopology.from_dict(b) for b in data.get("bus_topology", [])],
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
