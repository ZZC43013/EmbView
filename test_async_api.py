"""测试异步解析任务"""
import sys
import json
import time
import urllib.request
from pathlib import Path

BASE = "http://localhost:8000"

def get(path):
    with urllib.request.urlopen(BASE + path) as resp:
        return json.loads(resp.read().decode('utf-8'))

def post(path, data):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode('utf-8'),
        headers={'Content-Type': 'application/json'}
    )
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode('utf-8'))

print("1. 测试配置接口...")
config = get("/api/config")
print(f"   LLM可用: {config['llm_available']}")
print(f"   模式: {[m['name'] for m in config['modes']]}")

print("\n2. 查找测试PDF...")
uploads = Path('backend/uploads')
pdf_file = None
if uploads.exists():
    for f in uploads.glob('*.pdf'):
        pdf_file = str(f.resolve())
        break

if not pdf_file:
    print("   未找到测试PDF，跳过解析测试")
    sys.exit(0)

print(f"   PDF: {Path(pdf_file).name}")

print("\n3. 创建异步解析任务（快速模式）...")
result = post("/api/parse_svd_async", {
    "pdf_path": pdf_file,
    "mode": "regex"
})
task_id = result['task_id']
print(f"   任务ID: {task_id}")
print(f"   状态: {result['status']}")

print("\n4. 轮询任务状态...")
for i in range(30):
    time.sleep(1)
    task = get(f"/api/task/{task_id}")
    pct = int(task['progress'] * 100)
    print(f"   [{i+1}s] {pct}% - {task['message']} (状态: {task['status']})")
    
    if task['status'] == 'completed':
        print("\n✅ 解析完成!")
        r = task['result']
        print(f"   外设数: {r['peripheral_count']}")
        print(f"   寄存器数: {r['register_count']}")
        print(f"   设备名: {r['device_name']}")
        print(f"   耗时: {task['duration']:.1f}s" if task.get('duration') else "")
        break
    
    if task['status'] == 'failed':
        print(f"\n❌ 解析失败: {task['error']['message']}")
        break

print("\n5. 查看日志条数...")
task = get(f"/api/task/{task_id}")
print(f"   日志条数: {len(task.get('logs', []))}")
if task.get('logs'):
    print("   最近3条:")
    for log in task['logs'][-3:]:
        print(f"     [{log['step']}] {log['message']}")

print("\n✅ 测试完成!")
