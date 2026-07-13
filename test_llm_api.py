import json
import urllib.request
import urllib.parse

PDF_PATH = r"D:\桌面\嵌入式可视化工具\backend\uploads\12224d28_cd00171190-stm32f101xx-stm32f102xx-stm32f103xx-stm32f105xx-and-stm32f107xx-advanced-arm-based-32-bit-mcus-stmicroelectronics.pdf"

def test_regex_mode():
    print("=== 测试快速模式（正则解析）===")
    data = json.dumps({
        "pdf_path": PDF_PATH,
        "mode": "regex"
    }).encode('utf-8')
    
    req = urllib.request.Request(
        'http://localhost:8000/api/parse_svd',
        data=data,
        headers={'Content-Type': 'application/json'}
    )
    
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            result = json.loads(resp.read().decode('utf-8'))
            print(f"状态码: {resp.status}")
            print(f"peripheral_count: {result['peripheral_count']}")
            print(f"register_count: {result['register_count']}")
            print(f"device_name: {result['device_name']}")
            print(f"mode: {result.get('mode', 'N/A')}")
            print(f"外设列表 ({result['peripheral_count']}个):")
            for p in result['svd_json']['peripherals'][:5]:
                print(f"  - {p['name']}: {len(p.get('registers', []))}个寄存器, group={p.get('group')}")
            print(f"  ... 还有 {result['peripheral_count'] - 5} 个外设")
    except Exception as e:
        print(f"错误: {e}")

def test_llm_mode():
    print("\n=== 测试AI智能模式（LLM Agent）===")
    data = json.dumps({
        "pdf_path": PDF_PATH,
        "mode": "llm"
    }).encode('utf-8')
    
    req = urllib.request.Request(
        'http://localhost:8000/api/parse_svd',
        data=data,
        headers={'Content-Type': 'application/json'}
    )
    
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            result = json.loads(resp.read().decode('utf-8'))
            print(f"状态码: {resp.status}")
            print(f"peripheral_count: {result['peripheral_count']}")
            print(f"register_count: {result['register_count']}")
            print(f"device_name: {result['device_name']}")
            print(f"mode: {result.get('mode', 'N/A')}")
            print(f"外设列表 ({result['peripheral_count']}个):")
            for p in result['svd_json']['peripherals'][:5]:
                print(f"  - {p['name']}: {len(p.get('registers', []))}个寄存器, group={p.get('group')}")
            print(f"  ... 还有 {result['peripheral_count'] - 5} 个外设")
    except Exception as e:
        print(f"错误: {e}")

if __name__ == '__main__':
    test_regex_mode()
    test_llm_mode()