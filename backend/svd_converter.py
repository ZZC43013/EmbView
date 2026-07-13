#!/usr/bin/env python3
import os
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

SVD_DATA_DIR = Path(__file__).parent.parent / "cmsis-svd-data" / "data"
CHIPS_DIR = Path(__file__).parent.parent / "chips"

GROUP_MAPPING = {
    'GPIO': 'GPIO',
    'ADC': 'Analog',
    'DAC': 'Analog',
    'TIM': 'Timer',
    'USART': 'Connectivity',
    'UART': 'Connectivity',
    'SPI': 'Connectivity',
    'I2C': 'Connectivity',
    'CAN': 'Connectivity',
    'USB': 'Connectivity',
    'ETH': 'Connectivity',
    'FSMC': 'Memory',
    'SRAM': 'Memory',
    'FLASH': 'Memory',
    'RCC': 'System',
    'CRC': 'System',
    'NVIC': 'System',
    'SCB': 'System',
    'SysTick': 'System',
    'WWDG': 'Watchdog',
    'IWDG': 'Watchdog',
}

def hex_to_int(value):
    if value is None:
        return None
    v = str(value).strip()
    if v.startswith('0x') or v.startswith('0X'):
        return int(v, 16)
    try:
        return int(v)
    except ValueError:
        return None

def normalize_access(access):
    if access is None:
        return 'RW'
    access = access.lower().strip()
    if access in ('read-write', 'read_write', 'rw'):
        return 'RW'
    if access in ('read-only', 'read_only', 'ro'):
        return 'RO'
    if access in ('write-only', 'write_only', 'wo'):
        return 'WO'
    return 'RW'

def get_group_from_name(name):
    for prefix, group in GROUP_MAPPING.items():
        if name.startswith(prefix):
            return group
    return 'Other'

def svd_to_chip_json(svd_path):
    tree = ET.parse(svd_path)
    root = tree.getroot()

    chip_info = {
        'format_version': '1.0',
        'chip': {
            'name': root.findtext('name') or 'Unknown',
            'vendor': '',
            'family': '',
            'core': '',
            'description': root.findtext('description') or ''
        },
        'peripherals': {}
    }

    device_name = chip_info['chip']['name']
    match = re.match(r'([A-Za-z0-9]+[A-Za-z])(\d+)', device_name)
    if match:
        chip_info['chip']['family'] = match.group(1)

    for peripheral_elem in root.findall('peripherals/peripheral'):
        p_name = peripheral_elem.findtext('name')
        p_group = peripheral_elem.findtext('groupName') or get_group_from_name(p_name)
        p_base = hex_to_int(peripheral_elem.findtext('baseAddress'))
        p_desc = peripheral_elem.findtext('description') or ''

        peripheral = {
            'name': p_name,
            'base_address': p_base,
            'description': p_desc,
            'group': p_group,
            'registers': []
        }

        for register_elem in peripheral_elem.findall('registers/register'):
            r_name = register_elem.findtext('name')
            r_offset = hex_to_int(register_elem.findtext('addressOffset'))
            r_desc = register_elem.findtext('description') or ''
            r_access = normalize_access(register_elem.findtext('access'))
            r_reset = hex_to_int(register_elem.findtext('resetValue'))
            r_size = hex_to_int(register_elem.findtext('size'))
            r_width = r_size // 8 if r_size else 32

            bitfields = []
            for field_elem in register_elem.findall('fields/field'):
                f_name = field_elem.findtext('name')
                f_desc = field_elem.findtext('description') or ''
                f_access = normalize_access(field_elem.findtext('access'))
                f_offset = hex_to_int(field_elem.findtext('bitOffset'))
                f_width = hex_to_int(field_elem.findtext('bitWidth'))
                f_reset = hex_to_int(field_elem.findtext('resetValue'))

                enum_values = {}
                for enum_elem in field_elem.findall('enumeratedValues/enumeratedValue'):
                    enum_name = enum_elem.findtext('name')
                    enum_value = hex_to_int(enum_elem.findtext('value'))
                    if enum_name and enum_value is not None:
                        enum_values[str(enum_value)] = enum_name

                if f_offset is not None and f_width is not None:
                    bitfields.append({
                        'name': f_name,
                        'bits': [f_offset, f_offset + f_width - 1],
                        'description': f_desc,
                        'access': f_access,
                        'reset_value': f_reset,
                        'enum_values': enum_values if enum_values else None
                    })

            peripheral['registers'].append({
                'name': r_name,
                'offset': r_offset,
                'description': r_desc,
                'access': r_access,
                'reset_value': r_reset,
                'width': r_width,
                'bitfields': bitfields if bitfields else None
            })

        chip_info['peripherals'][p_name] = peripheral

    return chip_info

def convert_all_svd():
    chip_index = []
    processed = 0

    for vendor_dir in sorted(SVD_DATA_DIR.iterdir()):
        if not vendor_dir.is_dir():
            continue

        for svd_file in sorted(vendor_dir.glob('*.svd')):
            try:
                chip_data = svd_to_chip_json(svd_file)
                chip_name = chip_data['chip']['name']

                output_dir = CHIPS_DIR / f"{chip_name.lower()}_svd"
                output_dir.mkdir(parents=True, exist_ok=True)

                with open(output_dir / 'chip.json', 'w', encoding='utf-8') as f:
                    json.dump(chip_data, f, indent=2, ensure_ascii=False)

                chip_index.append({
                    'name': chip_name,
                    'vendor': vendor_dir.name,
                    'family': chip_data['chip']['family'],
                    'source': 'svd',
                    'path': str(output_dir.relative_to(CHIPS_DIR))
                })

                processed += 1
                if processed % 20 == 0:
                    print(f"Processed {processed} SVD files...")

            except Exception as e:
                print(f"Failed to process {svd_file}: {e}")

    index_path = CHIPS_DIR / '.index' / 'chips.json'
    index_path.parent.mkdir(parents=True, exist_ok=True)

    with open(index_path, 'w', encoding='utf-8') as f:
        json.dump(chip_index, f, indent=2, ensure_ascii=False)

    print(f"\nDone! Processed {processed} SVD files.")

def convert_single_svd(svd_path):
    svd_path = Path(svd_path)
    if not svd_path.exists():
        print(f"File not found: {svd_path}")
        return

    chip_data = svd_to_chip_json(svd_path)
    chip_name = chip_data['chip']['name']

    output_dir = CHIPS_DIR / f"{chip_name.lower()}_svd"
    output_dir.mkdir(parents=True, exist_ok=True)

    with open(output_dir / 'chip.json', 'w', encoding='utf-8') as f:
        json.dump(chip_data, f, indent=2, ensure_ascii=False)

    print(f"Successfully converted {svd_path} to {output_dir / 'chip.json'}")
    print(f"Chip: {chip_name}")
    print(f"Peripherals: {len(chip_data['peripherals'])}")

    periph_count = sum(len(p['registers']) for p in chip_data['peripherals'].values())
    print(f"Registers: {periph_count}")

if __name__ == '__main__':
    import sys
    if len(sys.argv) > 1:
        convert_single_svd(sys.argv[1])
    else:
        print("Usage: python svd_converter.py <svd_file_path>")
        print("Or run without args to convert all SVD files")
        convert_all_svd()
