import urllib.request
import json
import os

pdf_path = r'd:\桌面\嵌入式可视化工具\testpdf\cd00171190-stm32f101xx-stm32f102xx-stm32f103xx-stm32f105xx-and-stm32f107xx-advanced-arm-based-32-bit-mcus-stmicroelectronics.pdf'

print('=== 上传PDF ===')
boundary = '----WebKitFormBoundary7MA4YWxkTrZu0gW'

with open(pdf_path, 'rb') as f:
    file_content = f.read()

filename = os.path.basename(pdf_path)

body = (
    f'--{boundary}\r\n'
    f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
    f'Content-Type: application/pdf\r\n'
    f'\r\n'
).encode('utf-8') + file_content + f'\r\n--{boundary}--\r\n'.encode('utf-8')

req = urllib.request.Request(
    'http://localhost:8000/api/upload_pdf',
    data=body,
    headers={
        'Content-Type': f'multipart/form-data; boundary={boundary}',
    },
    method='POST'
)

with urllib.request.urlopen(req) as resp:
    upload_result = json.loads(resp.read().decode('utf-8'))
    print('状态码:', resp.status)
    print('file_id:', upload_result.get('file_id'))
    print('filename:', upload_result.get('filename'))
    print('total_pages:', upload_result.get('total_pages'))
    print('filepath:', upload_result.get('filepath'))
    print('message:', upload_result.get('message'))

print()
print('=== 解析SVD ===')
parse_data = json.dumps({'pdf_path': upload_result['filepath']}).encode('utf-8')
req2 = urllib.request.Request(
    'http://localhost:8000/api/parse_svd',
    data=parse_data,
    headers={'Content-Type': 'application/json'},
    method='POST'
)

with urllib.request.urlopen(req2) as resp:
    parse_result = json.loads(resp.read().decode('utf-8'))
    print('状态码:', resp.status)
    print('peripheral_count:', parse_result.get('peripheral_count'))
    print('register_count:', parse_result.get('register_count'))
    print('device_name:', parse_result.get('device_name'))
    print('message:', parse_result.get('message'))
    
    svd_json = parse_result.get('svd_json', {})
    periphs = svd_json.get('peripherals', [])
    print()
    print('外设列表:')
    for p in periphs[:10]:
        print(f'  - {p.get("name")}: {len(p.get("registers", []))} 个寄存器, group={p.get("group_name")}')
    if len(periphs) > 10:
        print(f'  ... 还有 {len(periphs) - 10} 个外设')
