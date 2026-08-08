import json
from pathlib import Path
from collections import Counter

PROJECT_ROOT = Path(__file__).resolve().parent.parent
C8_REAL = {'GPIOA','GPIOB','GPIOC','GPIOD','AFIO','EXTI','USART1','USART2','SPI1','SPI2','I2C1','I2C2','TIM1','TIM2','TIM3','TIM4','ADC1','ADC2','DMA1','RCC','PWR','BKP','CRC','RTC','IWDG','WWDG','FLASH','NVIC','SCB','STK','USB','CAN'}
C8_GHOST_KNOWN = {'SPI3','ADC3','DMA2','FSMC','SDIO','TIM8','TIM9','TIM10','TIM11','TIM12','TIM13','TIM14','TIM5','TIM6','TIM7','UART4','UART5','GPIOF','GPIOG','DAC','DBG','ETH','OTG_FS'}
C8_ALL = C8_REAL | C8_GHOST_KNOWN

stm32 = PROJECT_ROOT / 'data' / 'chips' / 'STM32F103xx'

print('=== STM32F103C8T6 虚假外设深度检测 ===')
print(f'项目根: {PROJECT_ROOT}')
print(f'芯片目录: {stm32}')
print()

for fname in ['registers_svd.json','registers_pdf.json','registers.json']:
    fp = stm32 / fname
    if not fp.exists():
        print(f'{fname}: 不存在')
        continue
    with open(fp, 'r', encoding='utf-8') as f:
        data = json.load(f)
    periphs = data.get('peripherals', [])
    names = [p['name'] for p in periphs]

    print(f'--- {fname} ({len(names)} 个外设) ---')

    ghost_known = [n for n in names if n.upper() in C8_GHOST_KNOWN]
    unknown = [n for n in names if n.upper() not in C8_ALL]
    dupes = {n: c for n, c in Counter(names).items() if c > 1}
    generic = [n for n in names if n.upper() in ('SPI', 'I2C', 'USART', 'GPIOX', 'BXCAN')]

    if ghost_known:
        print(f'  [WARN] C8T6不存在的外设({len(ghost_known)}): {ghost_known}')
    if unknown:
        print(f'  [FAIL] 无法识别的外设名({len(unknown)}): {unknown}')
    if dupes:
        print(f'  [FAIL] 重复外设: {dupes}')
    if generic:
        print(f'  [FAIL] 通用名(应为具体实例): {generic}')
    if not ghost_known and not unknown and not dupes and not generic:
        print(f'  [OK] 数据质量良好')

    real_count = sum(1 for n in names if n.upper() in C8_REAL)
    ghost_count = sum(1 for n in names if n.upper() in C8_GHOST_KNOWN)
    print(f'  真实: {real_count}, 虚假(C8T6无): {ghost_count}, 未知: {len(unknown)}')
    print()
