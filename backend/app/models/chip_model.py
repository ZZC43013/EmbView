from pydantic import BaseModel, Field, field_validator
from typing import List, Dict, Optional, Literal, Union
from datetime import datetime


def _parse_int(v) -> Optional[int]:
    if v is None:
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        v = v.strip()
        if not v:
            return None
        v = v.replace(" ", "").replace("_", "")
        if v.startswith(("0x", "0X")):
            try:
                return int(v, 16)
            except ValueError:
                return None
        if v.startswith(("0b", "0B")):
            try:
                return int(v, 2)
            except ValueError:
                return None
        try:
            return int(v, 0)
        except ValueError:
            return None
    try:
        return int(v)
    except (ValueError, TypeError):
        return None


HexInt = int


class ChipInfo(BaseModel):
    name: str = Field(description="芯片型号，如 STM32F103C8")
    vendor: Optional[str] = Field(None, description="厂商，如 STMicroelectronics")
    family: Optional[str] = Field(None, description="系列，如 STM32F1")
    core: Optional[str] = Field(None, description="内核，如 ARM Cortex-M3")
    description: Optional[str] = Field(None, description="芯片描述")


class BitField(BaseModel):
    name: str = Field(description="位域名称")
    bits: List[int] = Field(description="位范围 [start, end]，从低位算起，包含两端")
    description: str = Field("", description="位域功能描述")
    access: Optional[Literal["RO", "RW", "WO", "mixed", "rc_w1", "rc_w0", "rt_w1"]] = Field(None)
    reset_value: Optional[int] = Field(None, description="复位值（仅该位域）")
    enum_values: Optional[Dict[str, str]] = Field(
        None,
        description="枚举值 {字符串形式的数值: 描述}，如 {'0': '输入模式', '1': '输出模式'}"
    )

    @field_validator("reset_value", mode="before")
    @classmethod
    def _parse_reset_value(cls, v):
        return _parse_int(v)

    @field_validator("bits", mode="before")
    @classmethod
    def _parse_bits(cls, v):
        if isinstance(v, list):
            return [_parse_int(x) for x in v]
        return v


class Register(BaseModel):
    name: str = Field(description="寄存器名称")
    offset: int = Field(description="相对于外设基地址的偏移，单位字节")
    description: str = Field("", description="寄存器描述")
    access: Literal["RO", "RW", "WO", "mixed"] = Field("RW")
    reset_value: Optional[int] = Field(None, description="复位值，整数形式")
    width: int = Field(32, description="寄存器位宽，默认32位")
    bitfields: List[BitField] = Field(default_factory=list)

    @field_validator("offset", "reset_value", "width", mode="before")
    @classmethod
    def _parse_ints(cls, v):
        return _parse_int(v)


class Peripheral(BaseModel):
    name: str = Field(description="外设名称，如 GPIOA, USART1, RCC")
    base_address: Optional[int] = Field(None, description="基地址")
    description: str = Field("", description="外设描述")
    group: Optional[str] = Field(None, description="分组，如 GPIO, UART, SPI, RCC")
    registers: List[Register] = Field(default_factory=list)

    @field_validator("base_address", mode="before")
    @classmethod
    def _parse_base_addr(cls, v):
        return _parse_int(v)


class PeripheralDependency(BaseModel):
    from_peripheral: str = Field(description="源外设（控制方）")
    to_peripheral: str = Field(description="目标外设（被控制方）")
    type: Literal[
        "clock_enable",
        "clock_source",
        "reset",
        "power",
        "irq",
        "dma",
        "data_path",
        "other"
    ] = Field(description="依赖类型")
    control_register: Optional[str] = Field(
        None,
        description="控制寄存器路径，如 RCC.APB2ENR"
    )
    control_bit: Optional[str] = Field(
        None,
        description="控制位名称，如 IOPAEN"
    )
    description: str = Field("", description="关系描述")


class RegisterInteraction(BaseModel):
    trigger_register: str = Field(description="触发寄存器路径，如 RCC.CR.HSION")
    trigger_bitfield: Optional[str] = Field(None, description="触发位域")
    trigger_action: Optional[str] = Field(None, description="触发动作：set/clear/write")

    affected_register: str = Field(description="受影响寄存器路径")
    affected_bitfield: Optional[str] = Field(None, description="受影响位域")
    effect: str = Field("", description="影响描述")

    delay: Optional[str] = Field(None, description="延迟，如 '1 cycle'")


class ConfigStep(BaseModel):
    register_path: str = Field(description="寄存器路径，如 RCC.APB2ENR")
    bitfield: Optional[str] = Field(None, description="位域名称（操作位域时填）")
    action: Literal["set", "clear", "write", "read", "mask"] = Field("write")
    value: Optional[int] = Field(None, description="要写入的值（整数）")
    value_description: Optional[str] = Field(None, description="值的含义描述")
    condition: Optional[str] = Field(None, description="前置条件")

    @field_validator("value", mode="before")
    @classmethod
    def _parse_value(cls, v):
        return _parse_int(v)


class ConfigSequence(BaseModel):
    name: str = Field(description="流程名称")
    description: str = Field("", description="流程描述")
    purpose: Optional[str] = Field(None, description="用途，如 'GPIO 输出初始化'")
    steps: List[ConfigStep] = Field(default_factory=list)


class PinFunction(BaseModel):
    """引脚复用功能"""
    name: str = Field(description="功能名称，如 TIM2_CH1, USART1_TX, ADC_IN0")
    type: Literal["gpio", "af", "analog", "debug", "power", "ground", "reset", "clock", "boot"] = Field("af")
    peripheral: Optional[str] = Field(None, description="关联外设名，如 TIM2, USART1")
    description: str = Field("", description="功能描述")


class Pin(BaseModel):
    """芯片引脚"""
    number: int = Field(description="引脚编号")
    name: str = Field(description="主名称，如 PA0, PB10, VDD, NRST")
    type: Literal["power", "ground", "gpio", "reset", "clock", "debug", "analog", "boot"] = Field(
        "gpio", description="引脚类型"
    )
    port: Optional[str] = Field(None, description="GPIO端口，如 GPIOA, GPIOB")
    functions: List[PinFunction] = Field(default_factory=list, description="复用功能列表")
    description: str = Field("", description="引脚描述")


class PackageInfo(BaseModel):
    """芯片封装信息"""
    package_type: str = Field("LQFP48", description="封装类型，如 LQFP48, QFN32")
    pin_count: int = Field(48, description="引脚总数")
    pins: List[Pin] = Field(default_factory=list)


class ConfigRelations(BaseModel):
    peripheral_dependencies: List[PeripheralDependency] = Field(default_factory=list)
    register_interactions: List[RegisterInteraction] = Field(default_factory=list)
    config_sequences: List[ConfigSequence] = Field(default_factory=list)


class ExtractionMetadata(BaseModel):
    source_file: str = Field("", description="来源 PDF 文件名")
    extraction_time: str = Field(
        default_factory=lambda: datetime.now().isoformat()
    )
    llm_model: str = Field("", description="使用的 LLM 模型")
    total_tokens_used: int = Field(0)
    extraction_steps: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    confidence: float = Field(1.0, description="整体置信度 0-1")


class ChipDescription(BaseModel):
    """
    芯片完整描述 - 统一配置文件格式
    每个芯片对应一个这样的 JSON 文件
    """
    format_version: str = Field("1.0", description="配置文件格式版本")
    chip: ChipInfo
    peripherals: Dict[str, Peripheral] = Field(default_factory=dict)
    config_relations: ConfigRelations = Field(default_factory=ConfigRelations)
    package: Optional[PackageInfo] = Field(None, description="封装与引脚信息")
    metadata: ExtractionMetadata = Field(default_factory=ExtractionMetadata)

    def get_register(self, path: str) -> Optional[tuple]:
        """
        通过路径获取寄存器，如 'GPIOA.CRL'
        返回 (peripheral, register) 元组
        """
        parts = path.split(".")
        if len(parts) < 2:
            return None
        periph_name = parts[0]
        reg_name = parts[1]
        if periph_name not in self.peripherals:
            return None
        periph = self.peripherals[periph_name]
        for reg in periph.registers:
            if reg.name == reg_name:
                return (periph, reg)
        return None

    def get_bitfield(self, path: str) -> Optional[tuple]:
        """
        通过路径获取位域，如 'GPIOA.CRL.MODE0'
        返回 (peripheral, register, bitfield) 元组
        """
        parts = path.split(".")
        if len(parts) < 3:
            return None
        result = self.get_register(f"{parts[0]}.{parts[1]}")
        if result is None:
            return None
        periph, reg = result
        bf_name = parts[2]
        for bf in reg.bitfields:
            if bf.name == bf_name:
                return (periph, reg, bf)
        return None
