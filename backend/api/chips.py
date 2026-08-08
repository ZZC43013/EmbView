"""
芯片管理 / 示例数据 / 数据手册 / 关系图谱 / 全局搜索 API（阶段 A/B）

- GET  /api/samples                         列出可用芯片及文件完整度
- GET  /api/sample-files/{filename}         读取内置示例 JSON
- GET  /api/chips                           芯片列表
- GET  /api/chips/{chip_name}               芯片详情
- DELETE /api/chips/{chip_name}             删除芯片
- DELETE /api/chips/{chip_name}/vectors     清除向量库
- GET  /api/chips/{chip_name}/files/{file_key}  芯片文件内容
- GET  /api/chips/{chip_name}/graph         外设关系图谱（B4 新增）
- GET  /api/search                          全局检索（B2 新增）
- GET  /api/datasheets[/{chip}]             数据手册数据
"""
import json
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from .state import (
    settings,
    sys_log,
    SAMPLES_DIR,
    DATASHEETS_DIR,
    chip_manager,
    _resolve_managed_path,
)
from .common import ok

router = APIRouter(prefix="/api", tags=["chips"])


# ───────────────────────── 芯片 / 示例 ─────────────────────────

@router.get("/samples")
def list_samples():
    """列出可用芯片（V6：从 data/chips/{chip}/ 加载）

    寄存器数据从 registers_svd.json / registers_pdf.json / registers.json 加载，
    引脚与电气参数从 pins.json / electrical.json 加载。
    全新安装尚无芯片目录时，回退扫描 data/samples/。
    """
    files = []

    # V6.2: 优先扫描 data/chips/{chip}/，SVD 和 PDF 分别返回
    chips = chip_manager.list_chips()
    for chip in chips:
        for file_key, source, source_tag in [
            ("registers_svd_json", "svd", "SVD"),
            ("registers_pdf_json", "pdf", "PDF"),
        ]:
            reg_path = chip_manager.get_file_path(chip, file_key)
            if not reg_path.exists():
                continue

            label = chip
            stats = {}
            has_pin_data = False

            try:
                with open(reg_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    dev = data.get('device') or data.get('chip') or {}
                    if isinstance(dev, dict) and dev.get('name'):
                        label = dev['name']
                    stats = {
                        'peripheral_count': len(data.get('peripherals', [])),
                        'register_count': sum(len(p.get('registers', [])) for p in data.get('peripherals', [])),
                        'memory_region_count': len(data.get('memory_map', [])),
                        'interrupt_count': len(data.get('interrupts', [])),
                        'dma_channel_count': len(data.get('dma_channels', [])),
                        'clock_source_count': len(data.get('clock_tree', {}).get('sources', [])) if isinstance(data.get('clock_tree'), dict) else 0,
                        'bus_topology_count': len(data.get('bus_topology', [])),
                        'flash_sector_count': len(data.get('flash_sectors', [])),
                        'clock_enable_bit_count': len(data.get('clock_enable_bits', [])),
                        'boot_mode_count': len(data.get('boot_modes', [])),
                        'power_mode_count': len(data.get('power_modes', [])),
                        'group_count': len(data.get('groups', [])),
                        'relation_count': len(data.get('relations', [])),
                    }
                    packages = data.get('packages', [])
                    if packages and isinstance(packages, list) and len(packages) > 0:
                        pkg0 = packages[0] if isinstance(packages[0], dict) else {}
                        stats['package_type'] = pkg0.get('package_type') or pkg0.get('name') or ''
                        stats['pin_count'] = pkg0.get('pin_count') or len(pkg0.get('pins', []))
                        has_pin_data = len(pkg0.get('pins', [])) > 0
                    vendor = dev.get('vendor') if isinstance(dev, dict) else ''
                    if vendor:
                        stats['vendor'] = vendor
            except Exception as e:
                sys_log.warning("[samples] 读取 %s 失败: %s", reg_path, e)

            entry = {
                'name': f"{label} [{source_tag}]",
                'chip_name': label,
                'path': f"/api/chips/{chip}/files/{file_key}",
                'filename': f"{chip}.json",
                'source': source,
                'source_tag': source_tag,
                'stats': stats,
                'chip_dir': chip,
            }

            # V6: 引脚和电气参数从 data/chips/{chip}/ 加载
            pins_path = chip_manager.get_file_path(chip, "pins_json")
            if pins_path.exists():
                entry['pins'] = f"/api/chips/{chip}/files/pins_json"
                entry['has_datasheet'] = True
                entry['datasheet_pins'] = f"/api/chips/{chip}/files/pins_json"

            electrical_path = chip_manager.get_file_path(chip, "electrical_json")
            if electrical_path.exists():
                entry['has_datasheet'] = True
                entry['datasheet_electrical'] = f"/api/chips/{chip}/files/electrical_json"

            files.append(entry)

        # V6.2 兼容：若 registers_svd/pdf.json 都不存在，回退到 registers.json
        if not any(chip_manager.get_file_path(chip, k).exists()
                   for k in ("registers_svd_json", "registers_pdf_json")):
            reg_path = chip_manager.get_file_path(chip, "registers_json")
            if not reg_path.exists():
                continue
            source = 'pdf'
            stats = {}
            try:
                with open(reg_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    doc_source = data.get('source')
                    if doc_source in ('pdf', 'svd'):
                        source = doc_source
                    dev = data.get('device') or data.get('chip') or {}
                    if isinstance(dev, dict) and dev.get('name'):
                        label = dev['name']
                    stats = {
                        'peripheral_count': len(data.get('peripherals', [])),
                        'register_count': sum(len(p.get('registers', [])) for p in data.get('peripherals', [])),
                    }
            except Exception:
                pass
            source_tag = 'SVD' if source == 'svd' else 'PDF'
            files.append({
                'name': f"{chip} [{source_tag}]",
                'chip_name': chip,
                'path': f"/api/chips/{chip}/files/registers_json",
                'filename': f"{chip}.json",
                'source': source,
                'source_tag': source_tag,
                'stats': stats,
                'chip_dir': chip,
            })

    # 全新安装尚无芯片目录时，通过受控 API 暴露内置示例，不重新开放 data/ 静态目录。
    if not files:
        for reg_path in sorted(SAMPLES_DIR.glob('*.json')):
            try:
                with open(reg_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                dev = data.get('device') or data.get('chip') or {}
                chip_name = dev.get('name') if isinstance(dev, dict) else ''
                chip_name = chip_name or reg_path.stem.replace('.svd', '')
                source = data.get('source') if isinstance(data, dict) else ''
                source = source if source in ('pdf', 'svd') else ('svd' if '.svd.' in reg_path.name else 'pdf')
                source_tag = source.upper()
                files.append({
                    'name': f"{chip_name} [{source_tag}]",
                    'chip_name': chip_name,
                    'path': f"/api/sample-files/{reg_path.name}",
                    'filename': reg_path.name,
                    'source': source,
                    'source_tag': source_tag,
                    'stats': {
                        'peripheral_count': len(data.get('peripherals', [])),
                        'register_count': sum(
                            len(p.get('registers', [])) for p in data.get('peripherals', [])
                        ),
                    },
                    'chip_dir': '',
                })
            except Exception as e:
                sys_log.warning("[samples] 读取内置示例 %s 失败: %s", reg_path, e)

    return ok({'files': files})


@router.get("/sample-files/{filename}")
def get_sample_file(filename: str):
    """读取内置示例 JSON；路径必须是 data/samples 下的单个 JSON 文件。"""
    if Path(filename).name != filename:
        raise HTTPException(status_code=400, detail='示例文件名无效')
    path = _resolve_managed_path(str(SAMPLES_DIR / filename), [SAMPLES_DIR], ('.json',))
    return FileResponse(str(path), media_type="application/json", filename=path.name)


@router.get("/chips")
def list_chips():
    """列出所有芯片及其文件完备状态"""
    chips = chip_manager.list_chips()
    result = []
    for chip in chips:
        completeness = chip_manager.get_chip_completeness(chip)
        manifest = chip_manager.load_manifest(chip)
        result.append({
            'chip_name': chip,
            'completeness': completeness,
            'manifest': {
                'vectors': manifest.get('vectors', {}),
                'device_info': manifest.get('device_info', {}),
                'updated_at': manifest.get('updated_at', ''),
            },
        })
    return ok({'chips': result})


@router.get("/chips/{chip_name}")
def get_chip_detail(chip_name: str):
    """获取单个芯片的详细文件状态和 manifest"""
    if not chip_manager.chip_exists(chip_name):
        raise HTTPException(status_code=404, detail=f'芯片不存在: {chip_name}')
    file_status = chip_manager.get_file_status(chip_name)
    completeness = chip_manager.get_chip_completeness(chip_name)
    manifest = chip_manager.load_manifest(chip_name)
    return ok({
        'chip_name': chip_name,
        'file_status': file_status,
        'completeness': completeness,
        'manifest': manifest,
    })


@router.delete("/chips/{chip_name}")
def delete_chip(chip_name: str):
    """删除芯片整个目录（包括向量库）"""
    from .state import agent_engines, agent_engine_lock
    # 同时清除缓存的引擎
    with agent_engine_lock:
        agent_engines.pop(chip_name, None)
    ok_flag = chip_manager.delete_chip(chip_name)
    if not ok_flag:
        raise HTTPException(status_code=500, detail=f'删除失败: {chip_name}')
    return ok({'chip_name': chip_name}, message=f'芯片 {chip_name} 已删除')


@router.delete("/chips/{chip_name}/vectors")
def clear_chip_vectors(chip_name: str):
    """清除芯片向量库（保留其他文件）"""
    from .state import agent_engines, agent_engine_lock
    with agent_engine_lock:
        agent_engines.pop(chip_name, None)
    ok_flag = chip_manager.clear_vectors(chip_name)
    if not ok_flag:
        raise HTTPException(status_code=500, detail=f'清除向量库失败: {chip_name}')
    return ok({'chip_name': chip_name}, message=f'芯片 {chip_name} 向量库已清除')


@router.get("/chips/{chip_name}/files/{file_key}")
def get_chip_file(chip_name: str, file_key: str):
    """获取芯片某文件内容（JSON 文件返回 JSON，PDF 返回二进制流）"""
    if not chip_manager.chip_exists(chip_name):
        raise HTTPException(status_code=404, detail=f'芯片不存在: {chip_name}')
    try:
        path = chip_manager.get_file_path(chip_name, file_key)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not path.exists():
        raise HTTPException(status_code=404, detail=f'文件不存在: {file_key}')
    if path.suffix == '.pdf':
        return FileResponse(str(path), media_type="application/pdf", filename=path.name)
    return FileResponse(str(path), media_type="application/json", filename=path.name)


# ───────────────────────── 关系图谱（B4） ─────────────────────────

def _load_chip_registers(chip_name: str) -> dict:
    """按优先级读取芯片寄存器数据"""
    for file_key in ("registers_svd_json", "registers_pdf_json", "registers_json"):
        path = chip_manager.get_file_path(chip_name, file_key)
        if path.exists():
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict) and data.get('peripherals'):
                    return data
            except Exception:
                continue
    return {}


@router.get("/chips/{chip_name}/graph")
def get_chip_graph(chip_name: str):
    """外设关系图谱数据（B4）

    优先读取知识库构建的 graph.json；未构建时从寄存器数据推断轻量图谱
    （外设节点 + 寄存器包含边 + derived_from / interrupts / dma 关系）。
    """
    if not chip_manager.chip_exists(chip_name):
        raise HTTPException(status_code=404, detail=f'芯片不存在: {chip_name}')

    # 1) 优先读取 graph.json（知识库构建产物，位于芯片目录根）
    graph_path = chip_manager.chip_dir(chip_name) / "graph.json"
    if graph_path.exists():
        try:
            with open(graph_path, 'r', encoding='utf-8') as f:
                graph = json.load(f)
            nodes = graph.get('nodes') or {}
            edges = graph.get('edges') or []
            node_list = []
            for name, node in nodes.items():
                if not isinstance(node, dict):
                    continue
                node_list.append({
                    'id': name,
                    'name': name,
                    'type': node.get('type', 'term'),
                    'zh': node.get('zh') or [],
                    'en': node.get('en') or [],
                })
            return ok({
                'chip_name': chip_name,
                'source': 'knowledge_graph',
                'nodes': node_list,
                'edges': edges,
                'edge_types': sorted({e.get('type', '') for e in edges if isinstance(e, dict) and e.get('type')}),
            })
        except Exception as e:
            sys_log.warning("[graph] 读取 %s 失败，回退寄存器构图: %s", graph_path, e)

    # 2) 回退：从寄存器数据推断轻量图谱
    data = _load_chip_registers(chip_name)
    if not data:
        raise HTTPException(status_code=404, detail=f'芯片 {chip_name} 无寄存器数据，无法构图（请先上传 PDF/SVD 或构建知识库）')

    peripherals = data.get('peripherals', [])
    groups = {g.get('name'): g.get('members', []) for g in data.get('groups', []) if isinstance(g, dict)}
    group_of = {}
    for gname, members in groups.items():
        for m in members:
            group_of[m] = gname

    nodes = []
    edges = []
    reg_total = 0
    for p in peripherals:
        if not isinstance(p, dict):
            continue
        pname = p.get('name', '')
        if not pname:
            continue
        nodes.append({
            'id': pname,
            'name': pname,
            'type': 'peripheral',
            'group': group_of.get(pname, p.get('group_name', '')),
            'base_address': p.get('base_address'),
            'description': p.get('description', ''),
        })
        for r in p.get('registers', []):
            if not isinstance(r, dict) or not r.get('name'):
                continue
            reg_total += 1
            if reg_total > 600:
                break
            edges.append({'src': pname, 'dst': r['name'], 'type': 'contains', 'weight': 1.0})
            nodes.append({
                'id': r['name'],
                'name': r['name'],
                'type': 'register',
                'offset': r.get('address_offset'),
            })
        if reg_total > 600:
            break

    # derived_from / instance_of 关系
    seen_pairs = set()
    for p in peripherals:
        if not isinstance(p, dict):
            continue
        pname = p.get('name', '')
        for rel_key, rel_type in [('derived_from', 'derived_from'), ('instance_of', 'instance_of')]:
            ref = p.get(rel_key)
            if ref and ref != pname and (pname, ref) not in seen_pairs:
                seen_pairs.add((pname, ref))
                edges.append({'src': ref, 'dst': pname, 'type': rel_type, 'weight': 1.0})

    # 中断 / DMA 关联
    interrupts = data.get('interrupts', [])
    dma = data.get('dma_channels', [])
    for it in interrupts:
        if not isinstance(it, dict):
            continue
        for periph in peripherals:
            if not isinstance(periph, dict):
                continue
            if it.get('name') and it['name'] in periph.get('name', ''):
                edges.append({'src': periph['name'], 'dst': it['name'], 'type': 'interrupt', 'weight': 1.0})
                nodes.append({'id': it['name'], 'name': it['name'], 'type': 'interrupt'})
                break

    return ok({
        'chip_name': chip_name,
        'source': 'registers_fallback',
        'nodes': nodes,
        'edges': edges,
        'edge_types': sorted({e.get('type', '') for e in edges}),
        'note': '知识库图谱未构建，此图为寄存器数据推断的轻量图谱',
    })


# ───────────────────────── 全局搜索（B2） ─────────────────────────

@router.get("/search")
def global_search(
    q: str = Query(..., min_length=1, max_length=200),
    chip_name: str = "",
):
    """全局检索：外设 / 寄存器 / 位域 / 引脚 / 地址

    Args:
        q: 检索关键词（大小写不敏感，0x 前缀按十六进制地址匹配）
        chip_name: 限定芯片（可选，默认取第一个可用芯片）
    """
    query = q.strip()
    if not query:
        return ok({'results': []})

    # 选择芯片：显式指定 > 第一个存在寄存数据的芯片
    target_chip = chip_name or None
    if not target_chip or not chip_manager.chip_exists(target_chip):
        for chip in chip_manager.list_chips():
            if _load_chip_registers(chip):
                target_chip = chip
                break
    if not target_chip:
        return ok({'chip_name': '', 'results': [], 'message': '无可用芯片数据'})

    data = _load_chip_registers(target_chip)
    if not data:
        return ok({'chip_name': target_chip, 'results': [], 'message': '芯片无寄存器数据'})

    q_lower = query.lower()
    q_upper = query.upper()
    is_hex = query.lower().startswith('0x')
    try:
        q_addr = int(query, 16) if is_hex else None
    except ValueError:
        q_addr = None

    results = []
    seen = set()

    def add(kind, item):
        key = (kind, item.get('id'))
        if key not in seen:
            seen.add(key)
            results.append(item)

    peripherals = data.get('peripherals', [])
    for p in peripherals:
        if not isinstance(p, dict):
            continue
        pname = p.get('name', '')
        paddr = p.get('base_address')

        # 外设匹配：名称包含 / 地址匹配
        p_match = (q_upper in pname.upper()) if pname else False
        addr_match = paddr is not None and q_addr is not None and (paddr & 0xFFFFF) == (q_addr & 0xFFFFF)
        if p_match or addr_match:
            add('peripheral', {
                'id': f"periph:{pname}",
                'kind': 'peripheral',
                'name': pname,
                'group': p.get('group_name', ''),
                'base_address': paddr,
                'description': (p.get('description') or {}).get('zh') if isinstance(p.get('description'), dict) else p.get('description', ''),
            })

        for r in p.get('registers', []):
            if not isinstance(r, dict) or not r.get('name'):
                continue
            rname = r['name']
            roff = r.get('address_offset')
            rpath = f"{pname}.{rname}"

            r_match = q_upper in rname.upper() or q_lower in str(r.get('description', '')).lower()
            r_addr_match = roff is not None and q_addr is not None and (paddr is not None) and \
                (paddr + roff) == q_addr
            if r_match or r_addr_match:
                add('register', {
                    'id': f"reg:{rpath}",
                    'kind': 'register',
                    'name': rname,
                    'peripheral': pname,
                    'offset': roff,
                    'base_address': paddr,
                    'address': (paddr + roff) if (paddr is not None and roff is not None) else None,
                    'access': r.get('access', ''),
                    'description': (r.get('description') or {}).get('zh') if isinstance(r.get('description'), dict) else r.get('description', ''),
                })

            for bf in r.get('fields', []):
                if not isinstance(bf, dict) or not bf.get('name'):
                    continue
                bname = bf['name']
                if q_upper in bname.upper() or q_lower in str(bf.get('description', '')).lower():
                    add('bitfield', {
                        'id': f"bf:{rpath}.{bname}",
                        'kind': 'bitfield',
                        'name': bname,
                        'register': rname,
                        'peripheral': pname,
                        'bit_offset': bf.get('bit_offset'),
                        'bit_width': bf.get('bit_width'),
                        'access': bf.get('access', ''),
                        'description': (bf.get('description') or {}).get('zh') if isinstance(bf.get('description'), dict) else bf.get('description', ''),
                    })

    # 引脚搜索
    pins_path = chip_manager.get_file_path(target_chip, "pins_json")
    if pins_path.exists():
        try:
            with open(pins_path, 'r', encoding='utf-8') as f:
                pins_data = json.load(f)
            for pkg in pins_data.get('packages', []):
                for pin in pkg.get('pins', []):
                    pname = pin.get('name', '')
                    funcs = pin.get('functions', [])
                    pin_match = q_upper in pname.upper()
                    func_match = any(
                        q_upper in str(f.get('name', '')).upper()
                        or q_upper in str(f.get('peripheral', '')).upper()
                        for f in funcs if isinstance(f, dict)
                    )
                    if pin_match or func_match:
                        add('pin', {
                            'id': f"pin:{pkg.get('package_type', '')}:{pname}",
                            'kind': 'pin',
                            'name': pname,
                            'package': pkg.get('package_type', ''),
                            'functions': [{'name': f.get('name', ''), 'peripheral': f.get('peripheral', '')} for f in funcs if isinstance(f, dict)],
                        })
        except Exception:
            pass

    # 排序：外设 > 寄存器 > 位域 > 引脚（同类按名称）
    order = {'peripheral': 0, 'register': 1, 'bitfield': 2, 'pin': 3}
    results.sort(key=lambda x: (order.get(x.get('kind'), 9), x.get('name', '').lower()))
    return ok({'chip_name': target_chip, 'count': len(results), 'results': results})


# ───────────────────────── 数据手册 ─────────────────────────

@router.get("/datasheets/{chip}")
def get_datasheet_data(chip: str):
    """获取指定芯片的数据手册（DS）数据"""
    pins_path = DATASHEETS_DIR / f"{chip}.pins.json"
    electrical_path = DATASHEETS_DIR / f"{chip}.electrical.json"

    pins_data = None
    electrical_data = None

    if pins_path.exists():
        try:
            with open(pins_path, 'r', encoding='utf-8') as f:
                pins_data = json.load(f)
        except Exception:
            pass

    if electrical_path.exists():
        try:
            with open(electrical_path, 'r', encoding='utf-8') as f:
                electrical_data = json.load(f)
        except Exception:
            pass

    if pins_data is None and electrical_data is None:
        raise HTTPException(status_code=404, detail=f'未找到 {chip} 的数据手册数据')

    return ok({
        'chip': chip,
        'pins': pins_data,
        'electrical': electrical_data,
        'has_pins': pins_data is not None,
        'has_electrical': electrical_data is not None,
    })


@router.get("/datasheets")
def list_datasheets():
    """列出所有已提取的数据手册（DS）数据"""
    result = []
    if DATASHEETS_DIR.exists():
        chips = set()
        for p in DATASHEETS_DIR.glob('*.pins.json'):
            chips.add(p.name[:-len('.pins.json')])
        for p in DATASHEETS_DIR.glob('*.electrical.json'):
            chips.add(p.name[:-len('.electrical.json')])

        for chip in sorted(chips):
            pins_path = DATASHEETS_DIR / f"{chip}.pins.json"
            electrical_path = DATASHEETS_DIR / f"{chip}.electrical.json"

            entry = {
                'chip': chip,
                'has_pins': pins_path.exists(),
                'has_electrical': electrical_path.exists(),
            }

            if pins_path.exists():
                try:
                    with open(pins_path, 'r', encoding='utf-8') as f:
                        pins_data = json.load(f)
                    entry['package_count'] = len(pins_data.get('packages', []))
                    entry['pin_count'] = sum(
                        len(p.get('pins', []))
                        for p in pins_data.get('packages', [])
                    )
                    entry['source'] = pins_data.get('source', 'datasheet')
                except Exception:
                    pass

            if electrical_path.exists():
                try:
                    with open(electrical_path, 'r', encoding='utf-8') as f:
                        electrical_data = json.load(f)
                    entry['electrical_param_count'] = sum(
                        len(v) for v in electrical_data.get('categories', {}).values()
                    )
                except Exception:
                    pass

            result.append(entry)

    return ok({'datasheets': result})
