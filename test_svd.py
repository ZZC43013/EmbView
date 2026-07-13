import json

d = json.load(open(r'd:\桌面\嵌入式可视化工具\chips\stm32f103xx_svd\chip.json', 'r', encoding='utf-8'))
gpioa = d['peripherals']['GPIOA']
print('GPIOA base:', hex(gpioa['base_address']))
print('Registers:')
for r in gpioa['registers']:
    rv = hex(r['reset_value']) if r['reset_value'] is not None else None
    print(f"  {r['name']}: offset={hex(r['offset'])}, access={r['access']}, reset={rv}")
    if r['bitfields']:
        print(f"    Bitfields: {len(r['bitfields'])}")
        for bf in r['bitfields'][:3]:
            print(f"      {bf['name']}: bits[{bf['bits'][0]}-{bf['bits'][1]}], access={bf['access']}")
        if len(r['bitfields']) > 3:
            print(f"      ... ({len(r['bitfields'])-3} more)")
