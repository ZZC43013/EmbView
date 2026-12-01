// ========== 全局状态 ==========
let chipData = null;
let currentPeriph = null;
let currentReg = null;
let currentRegValue = 0;
let bitfieldChart = null;
let _bitfieldResizeBound = false;
let currentView = 'peripheral';
let selectedPeriphName = null;
let highlightedPeriphNames = [];
let highlightedRegisters = [];
let pinData = null;
let electricalData = null;  // 电气参数数据（从 data/datasheets/ 加载）
let selectedPinNum = null;
let parsedSvdData = null;
let uploadedPdfPath = null;
let uploadedChipName = '';
let _currentTaskId = null;
let _pollingInterval = null;
// 任务状态：'idle'（空闲）| 'running'（运行中）| 'completed'（已完成）| 'failed'（失败）
// 用于控制切换 tab / 关闭对话框时是否清空进度面板，避免运行中任务丢失 UI 状态
let _taskStatus = 'idle';
let _logsExpanded = false;
let _lastLogCount = 0;
let _pendingFile = null;
let _pendingUploadType = '';
const API_BASE = '';


// ========== 颜色方案 ==========
const BF_COLORS = [
  '#667eea', '#764ba2', '#f093fb', '#f5576c',
  '#4facfe', '#00f2fe', '#43e97b', '#38f9d7',
  '#fa709a', '#fee140', '#30cfd0', '#6dd5ed',
  '#ff9a9e', '#a18cd1', '#fbc2eb', '#84fab0'
];

// ========== 已知芯片基地址映射表 ==========
const KNOWN_BASE_ADDR_MAPS = {
  'STM32F1': {
    'CRC':   0x40023000,
    'PWR':   0x40007000,
    'BKP':   0x40006C00,
    'RCC':   0x40021000,
    'GPIO':  0x40010800, 'GPIOA': 0x40010800, 'GPIOB': 0x40010C00,
    'GPIOC': 0x40011000, 'GPIOD': 0x40011400, 'GPIOE': 0x40011800,
    'AFIO':  0x40010000,
    'EXTI':  0x40010400,
    'DMA':   0x40020000, 'DMA1':  0x40020000, 'DMA2': 0x40020400,
    'NVIC':  0xE000E100,
    'SCB':   0xE000ED00,
    'STK':   0xE000E010,
    'FLASH': 0x40022000,
    'USART': 0x40013800, 'USART1': 0x40013800, 'USART2': 0x40004400, 'USART3': 0x40004800,
    'UART':  0x40004C00, 'UART4': 0x40004C00, 'UART5': 0x40005000,
    'SPI':   0x40013000, 'SPI1': 0x40013000, 'SPI2': 0x40003800, 'SPI3': 0x40003C00,
    'I2C':   0x40005400, 'I2C1': 0x40005400, 'I2C2': 0x40005800,
    'TIM':   0x40012C00,
    'TIM1':  0x40012C00, 'TIM2': 0x40000000, 'TIM3': 0x40000400,
    'TIM4':  0x40000800, 'TIM5': 0x40000C00, 'TIM6': 0x40001000,
    'TIM7':  0x40001400, 'TIM8': 0x40013400, 'TIM9': 0x40012C00,
    'TIM1 and TIM8': 0x40012C00,
    'TIM6 and TIM7': 0x40001000,
    'ADC':   0x40012400, 'ADC1': 0x40012400, 'ADC2': 0x40012800, 'ADC3': 0x40013C00,
    'DAC':   0x40007400,
    'CAN':   0x40006400, 'CAN1': 0x40006400,
    'RTC':   0x40002800,
    'IWDG':  0x40003000,
    'WWDG':  0x40002C00,
    'FSMC':  0xA0000000,
    'SDIO':  0x40018000,
    'USB':   0x40005C00,
    'OTG_FS':0x40005C00,
    'ETH':   0x40028000,
    'DBGMCU':0xE0042000,
  }
};

// ========== 外设分组配色方案 ==========
const GROUP_COLORS = {
  'System':       { primary: '#f093fb', light: 'rgba(240,147,251,0.12)', border: '#f093fb' },
  'GPIO':         { primary: '#667eea', light: 'rgba(102,126,234,0.12)', border: '#667eea' },
  'Analog':       { primary: '#4facfe', light: 'rgba(79,172,254,0.12)', border: '#4facfe' },
  'Timer':        { primary: '#43e97b', light: 'rgba(67,233,123,0.12)', border: '#43e97b' },
  'UART':         { primary: '#fa709a', light: 'rgba(250,112,154,0.12)', border: '#fa709a' },
  'SPI':          { primary: '#ff9a44', light: 'rgba(255,154,68,0.12)', border: '#ff9a44' },
  'I2C':          { primary: '#ff6b6b', light: 'rgba(255,107,107,0.12)', border: '#ff6b6b' },
  'I2S':          { primary: '#ee5a6f', light: 'rgba(238,90,111,0.12)', border: '#ee5a6f' },
  'CAN':          { primary: '#feca57', light: 'rgba(254,202,87,0.12)', border: '#feca57' },
  'USB':          { primary: '#48dbfb', light: 'rgba(72,219,251,0.12)', border: '#48dbfb' },
  'SDIO':         { primary: '#a29bfe', light: 'rgba(162,155,254,0.12)', border: '#a29bfe' },
  'Ethernet':     { primary: '#54a0ff', light: 'rgba(84,160,255,0.12)', border: '#54a0ff' },
  'Memory':       { primary: '#f59e0b', light: 'rgba(245,158,11,0.12)', border: '#f59e0b' },
  'Watchdog':     { primary: '#f5576c', light: 'rgba(245,87,108,0.12)', border: '#f5576c' },
  'DMA':          { primary: '#30cfd0', light: 'rgba(48,207,208,0.12)', border: '#30cfd0' },
  'Core':         { primary: '#a8edea', light: 'rgba(168,237,234,0.12)', border: '#a8edea' },
  'Debug':        { primary: '#c79081', light: 'rgba(199,144,129,0.12)', border: '#c79081' },
  'Security':     { primary: '#5f27cd', light: 'rgba(95,39,205,0.12)', border: '#5f27cd' },
  'Display':      { primary: '#222f3e', light: 'rgba(34,47,62,0.12)', border: '#222f3e' },
  'Camera':       { primary: '#ff6348', light: 'rgba(255,99,72,0.12)', border: '#ff6348' },
  'Audio':        { primary: '#1dd1a1', light: 'rgba(29,209,161,0.12)', border: '#1dd1a1' },
  'Other':        { primary: '#888888', light: 'rgba(136,136,136,0.12)', border: '#888888' },
};

// V6.3.2: 外设分组规范化映射（按协议细分）
// 把各种变体（USART/UART/SPI/I2C 等）映射到规范分组名
// 防止 SVD 厂商标签或 LLM 自由生成导致外设被分到错误分组
const GROUP_NORMALIZE_MAP = {
  // 串口
  'USART': 'UART', 'UART': 'UART',
  // SPI
  'SPI': 'SPI',
  // I2C / I2S
  'I2C': 'I2C', 'I2S': 'I2S',
  // CAN
  'CAN': 'CAN',
  // USB（含 OTG）
  'USB': 'USB', 'OTG': 'USB',
  // SDIO
  'SDIO': 'SDIO',
  // Ethernet
  'ETH': 'Ethernet', 'Ethernet': 'Ethernet',
  // 存储
  'QUADSPI': 'Memory', 'FSMC': 'Memory', 'FMC': 'Memory',
  // DMA
  'DMAMUX': 'DMA',
  // 内核
  'FPU': 'Core', 'MPU': 'Core',
  // 系统
  'SYSCFG': 'System', 'SysTick': 'System', 'STK': 'System',
  // GPIO
  'AFIO': 'GPIO', 'EXTI': 'GPIO',
  // 定时器 / 看门狗
  'RTC': 'Timer', 'IWDG': 'Watchdog', 'WWDG': 'Watchdog',
  // 模拟
  'COMP': 'Analog', 'OPAMP': 'Analog', 'DAC': 'Analog',
  // 调试
  'DBGMCU': 'Debug', 'DBG': 'Debug',
  // 安全 / 加密
  'CRYP': 'Security', 'HASH': 'Security', 'RNG': 'Security',
  // 显示 / 摄像头 / 音频
  'LTDC': 'Display', 'DCMI': 'Camera', 'SAI': 'Audio',
};

function normalizeGroup(group, periphName) {
  // 1. 先尝试按外设名前缀映射
  if (periphName) {
    const upper = periphName.toUpperCase();
    for (const [prefix, norm] of Object.entries(GROUP_NORMALIZE_MAP)) {
      if (upper.startsWith(prefix)) return norm;
    }
  }
  // 2. 再尝试按 group 名本身映射
  if (group) {
    const upper = group.toUpperCase();
    if (GROUP_NORMALIZE_MAP[upper]) return GROUP_NORMALIZE_MAP[upper];
    for (const [prefix, norm] of Object.entries(GROUP_NORMALIZE_MAP)) {
      if (upper.startsWith(prefix)) return norm;
    }
    // 已是规范名
    if (GROUP_COLORS[group]) return group;
  }
  return group || 'Other';
}

function getGroupColor(group) {
  return GROUP_COLORS[group] || GROUP_COLORS['Other'];
}

// ========== 芯片文件列表 ==========
// 启动时从 /api/samples 动态加载，以下为兜底默认列表
// 命名约定：PDF 提取 → {chip}.json；SVD 提取 → {chip}.svd.json
let chipFiles = [
  { name: 'STM32F103xx [SVD]', path: '../data/samples/STM32F103xx.svd.json', source: 'svd' },
];

// 从后端拉取 data/samples/ 下的芯片文件列表，刷新下拉框
async function loadChipFileList(selectPath) {
  try {
    const data = await fetchApiJson(`${API_BASE}/api/samples`);
    if (data.files && data.files.length > 0) {
      chipFiles = data.files;
    }
  } catch (e) {
    console.log('加载芯片列表失败，使用默认列表', e);
    return;
  }
  const selector = document.getElementById('chipSelector');
  if (!selector) return;
  const prev = selectPath || selector.value;
  selector.innerHTML = '';
  chipFiles.forEach(c => {
    const opt = document.createElement('option');
    opt.value = c.path;
    opt.textContent = c.name;
    // V6: 存储干净的芯片型号（无 [PDF]/[SVD] 后缀），供 chat 请求使用
    opt.dataset.chipName = c.chip_name || c.name.replace(/\s*\[(PDF|SVD|DS)\]\s*$/i, '').replace(/\s*\(上传[^)]*\)\s*$/, '').trim();
    selector.appendChild(opt);
  });
  if (prev && chipFiles.some(c => c.path === prev)) {
    selector.value = prev;
  }
}

// ========== 引脚类型颜色 ==========
const PIN_TYPE_COLORS = {
  'power':  '#f5576c',
  'ground': '#555555',
  'gpio':   '#667eea',
  'reset':  '#f59e0b',
  'clock':  '#43e97b',
  'debug':  '#f093fb',
  'analog': '#4facfe',
  'boot':   '#fa709a',
};
const PIN_TYPE_LABELS = {
  'power': '电源', 'ground': '地', 'gpio': 'GPIO',
  'reset': '复位', 'clock': '时钟', 'debug': '调试',
  'analog': '模拟', 'boot': '启动',
};

// ========== 加载数据 ==========
async function loadChipData(jsonPath) {
  const selector = document.getElementById('chipSelector');
  if (jsonPath) selector.value = jsonPath;

  const targetPath = jsonPath || selector.value || chipFiles[0].path;
  try {
    const resp = await fetch(targetPath);
    const rawData = await resp.json();
    chipData = adaptSvdJsonToOldFormat(rawData);
    postProcessChipData();
    // 从主配置文件中读取引脚数据（优先用内嵌 packages，其次回退到独立 _pins.json）
    pinData = extractPinData(rawData);

    // 若主 JSON 无引脚数据，尝试从 data/datasheets/ 加载 DS 提取的引脚数据
    if (!pinData) {
      const chipFile = chipFiles.find(c => c.path === targetPath);
      if (chipFile) {
        // 优先：/api/samples 返回的 datasheet_pins 路径（指向 data/datasheets/）
        if (chipFile.datasheet_pins) {
          try {
            const pinResp = await fetch(chipFile.datasheet_pins);
            const dsPinsData = await pinResp.json();
            pinData = extractPinDataFromDs(dsPinsData);
            console.log('从 data/datasheets/ 加载引脚数据成功');
          } catch (e) {
            console.log('DS 引脚数据加载失败', e);
          }
        }
        // 回退：samples 下的独立 _pins.json（兼容旧格式）
        if (!pinData && chipFile.pins) {
          try {
            const pinResp = await fetch(chipFile.pins);
            pinData = await pinResp.json();
          } catch (e) {
            console.log('引脚数据加载失败', e);
          }
        }
      }
    }

    // 加载电气参数数据（从 data/datasheets/）
    electricalData = null;
    const chipFile2 = chipFiles.find(c => c.path === targetPath);
    if (chipFile2 && chipFile2.datasheet_electrical) {
      try {
        const elecResp = await fetch(chipFile2.datasheet_electrical);
        electricalData = await elecResp.json();
        console.log('电气参数数据加载成功:', Object.keys(electricalData.categories || {}).length, '个分类');
      } catch (e) {
        console.log('电气参数数据加载失败', e);
      }
    }

    initApp();

    // V6: 芯片切换后刷新 AI 对话视图的 PDF 列表（联动）
    if (typeof loadChatPdfList === 'function') {
      loadChatPdfList();
    }
  } catch (e) {
    console.log('fetch失败，等待内联数据...');
  }
}

// 从 DS pins.json 提取引脚数据（多封装，取第一个有引脚的封装）
function extractPinDataFromDs(dsPinsJson) {
  if (!dsPinsJson || !dsPinsJson.packages || dsPinsJson.packages.length === 0) return null;
  // 选择引脚数最多的封装作为默认显示
  let bestPkg = null;
  let maxPins = 0;
  for (const pkg of dsPinsJson.packages) {
    if (pkg.pins && pkg.pins.length > maxPins) {
      maxPins = pkg.pins.length;
      bestPkg = pkg;
    }
  }
  if (!bestPkg || !bestPkg.pins || bestPkg.pins.length === 0) return null;

  // 保留所有封装信息，供前端切换
  const allPackages = dsPinsJson.packages.map(pkg => ({
    name: pkg.name,
    package_type: pkg.package_type || pkg.name || '',
    pin_count: pkg.pin_count || (pkg.pins ? pkg.pins.length : 0),
    pins: (pkg.pins || []).map(p => ({
      number: p.number,
      name: p.name,
      type: p.pin_type || p.type || 'gpio',
      port: p.port || '',
      bit_position: p.bit_position,
      analog_channel: p.analog_channel || '',
      description: (p.description && (p.description.zh || p.description.en)) || '',
      functions: (p.alternate_functions || []).map(af => ({
        name: af.name,
        peripheral: af.peripheral,
        function_num: af.function_num,
        description: (af.description && (af.description.zh || af.description.en)) || '',
      })),
      merge_status: p.merge_status || '',
    })),
  }));

  const pins = allPackages[0].pins;  // 默认显示第一个
  return {
    package_type: bestPkg.package_type || bestPkg.name || '',
    pin_count: bestPkg.pin_count || pins.length,
    pins: pins,
    all_packages: allPackages,  // 多封装数据，供前端切换
  };
}

function extractPinData(svdJson) {
  if (!svdJson || !svdJson.packages || svdJson.packages.length === 0) return null;
  const pkg = svdJson.packages[0];
  if (!pkg.pins || pkg.pins.length === 0) return null;
  const pins = pkg.pins.map(p => ({
    number: p.number,
    name: p.name,
    type: p.pin_type || p.type || 'gpio',
    port: p.port || '',
    description: (p.description && (p.description.zh || p.description.en)) || '',
    functions: (p.alternate_functions || []).map(af => ({
      name: af.name,
      peripheral: af.peripheral,
      description: (af.description && (af.description.zh || af.description.en)) || '',
    })),
  }));
  return {
    package_type: pkg.package_type || pkg.name || '',
    pin_count: pkg.pin_count || pins.length,
    pins: pins,
  };
}

// ========== SVD JSON 格式适配层 ==========
function adaptSvdJsonToOldFormat(data) {
  if (!data || !data.device || !data.peripherals) {
    return data;
  }

  const oldFormat = {
    format_version: "1.0",
    chip: {
      name: data.device.name || '',
      vendor: data.device.vendor || '',
      family: data.device.family || '',
      series: data.device.series || '',
      core: data.device.core || '',
      width: data.device.width || 32,  // MCU数据总线位宽，作为寄存器默认位宽
      description: data.device.description ?
        (data.device.description.zh || data.device.description.en || '') : ''
    },
    peripherals: {},
    config_relations: {},
    metadata: {}
  };

  // MCU默认位宽（位），寄存器size缺失时使用
  const defaultRegSize = data.device.width || 32;

  data.peripherals.forEach(p => {
    const oldPeriph = {
      name: p.name,
      base_address: p.base_address || 0,
      description: p.description ?
        (p.description.zh || p.description.en || '') : '',
      group: normalizeGroup(p.group_name || 'Other', p.name),
      registers: []
    };

    p.registers.forEach(r => {
      const oldReg = {
        name: r.name,
        offset: r.address_offset || 0,
        description: r.description ?
          (r.description.zh || r.description.en || '') : '',
        access: r.access === 'read-write' ? 'RW' :
                r.access === 'read-only' ? 'RO' :
                r.access === 'write-only' ? 'WO' : 'RW',
        reset_value: r.reset_value,
        width: r.size || defaultRegSize,  // size已是位宽（CMSIS-SVD标准）；缺失时用MCU默认位宽
        bitfields: []
      };

      if (r.fields) {
        r.fields.forEach(f => {
          const oldBf = {
            name: f.name,
            bits: [f.bit_offset, f.bit_offset + f.bit_width - 1],
            description: f.description ?
              (f.description.zh || f.description.en || '') : '',
            access: f.access === 'read-write' ? 'RW' :
                    f.access === 'read-only' ? 'RO' :
                    f.access === 'write-only' ? 'WO' :
                    (r.access === 'read-write' ? 'RW' :
                     r.access === 'read-only' ? 'RO' : 'WO'),
            reset_value: f.reset_value,
            enum_values: null
          };

          if (f.enumerated_values && f.enumerated_values.length > 0) {
            oldBf.enum_values = {};
            f.enumerated_values.forEach(ev => {
              const desc = ev.description ?
                (ev.description.zh || ev.description.en || ev.name) : ev.name;
              oldBf.enum_values[ev.value.toString()] = desc;
            });
          }

          oldReg.bitfields.push(oldBf);
        });
      }

      oldPeriph.registers.push(oldReg);
    });

    oldFormat.peripherals[p.name] = oldPeriph;
  });

  return oldFormat;
}

// ========== 数据后处理 ==========
// 1) 补全缺失的 base_address
// 2) 规范化 register_interactions 路径
// 3) 若 peripheral_dependencies 为空，从 interactions 推导
function postProcessChipData() {
  if (!chipData) return;

  // 1) 补全 base_address
  const family = (chipData.chip && chipData.chip.family) || '';
  const chipName = (chipData.chip && chipData.chip.name) || '';
  let baseMap = null;
  if (family && KNOWN_BASE_ADDR_MAPS[family]) baseMap = KNOWN_BASE_ADDR_MAPS[family];
  else {
    // 按 chip name 前缀匹配
    for (const key of Object.keys(KNOWN_BASE_ADDR_MAPS)) {
      if (chipName.startsWith(key) || family.startsWith(key)) {
        baseMap = KNOWN_BASE_ADDR_MAPS[key];
        break;
      }
    }
  }
  if (baseMap) {
    Object.values(chipData.peripherals).forEach(p => {
      if (p.base_address == null) {
        if (baseMap[p.name] != null) {
          p.base_address = baseMap[p.name];
        }
      }
    });
  }

  // 2) 规范化 register_interactions 路径
  if (chipData.config_relations && chipData.config_relations.register_interactions) {
    chipData.config_relations.register_interactions.forEach(i => {
      if (i.trigger_register) i.trigger_register = normalizeRegPath(i.trigger_register);
      if (i.affected_register) i.affected_register = normalizeRegPath(i.affected_register);
    });
  }

  // 3) 推导 peripheral_dependencies
  if (chipData.config_relations) {
    const deps = chipData.config_relations.peripheral_dependencies || [];
    if (deps.length === 0 && chipData.config_relations.register_interactions) {
      const periphNames = Object.keys(chipData.peripherals);
      const derived = new Map(); // key: from->to
      chipData.config_relations.register_interactions.forEach(i => {
        const tr = i.trigger_register || '';
        const ar = i.affected_register || '';
        if (!tr || !ar) return;
        const tp = tr.split('.')[0];
        const ap = ar.split('.')[0];
        if (!tp || !ap || tp === ap) return;
        // 必须是已存在外设
        if (!periphNames.includes(tp) || !periphNames.includes(ap)) return;
        const key = tp + '->' + ap;
        if (!derived.has(key)) {
          derived.set(key, {
            from_peripheral: tp,
            to_peripheral: ap,
            type: 'data_path',
            control_register: tr,
            control_bit: i.trigger_bitfield || null,
            description: i.effect || ''
          });
        }
      });
      chipData.config_relations.peripheral_dependencies = Array.from(derived.values());
    }
  }
}

// 规范化寄存器路径为 "PERIPH.REG[.BF]" 形式
// 处理: GPIOx_BSRR, GPIOx.BSRR, TIMx_EGR, DMACCxConfig, CRC.CRC_CR.RESET, GPIOA.ODR 等
function normalizeRegPath(path) {
  if (!path) return path;
  let s = String(path).trim();
  if (!s) return s;

  // 1) 下划线 → 点 (GPIOx_BSRR → GPIOx.BSRR; TIMx_EGR → TIMx.EGR)
  //    但仅当下划线前是字母+数字组合且后面是大写段时
  s = s.replace(/_/g, '.');

  // 2) 去掉通配符 x/X (GPIOx → GPIO, TIMx → TIM, DMAx → DMA)
  //    仅当 x 后面跟 . 或位于末尾
  s = s.replace(/([A-Z]+)x\./g, '$1.');
  s = s.replace(/([A-Z]+)x$/g, '$1');

  // 3) 处理 DMA 寄存器: DMACCR → DMA.CCR, DMAISR → DMA.ISR 等
  //    如果以 DMA 开头且没有点，在第4个字符后插入点
  const parts = s.split('.').filter(p => p.length > 0);
  if (parts.length >= 1) {
    const first = parts[0];
    // CRC.CRC_CR → CRC.CR (去重复外设名前缀)
    if (parts.length >= 2) {
      // 形如 CRC.CRC_CR → CRC.CR (移除第二段开头的重复外设名)
      if (parts[1].startsWith(first + '_')) {
        parts[1] = parts[1].slice(first.length + 1);
      } else if (parts[1].startsWith(first)) {
        // 形如 DAC.DAC_CR → DAC.CR
        const rest = parts[1].slice(first.length);
        if (rest.length > 0 && rest !== parts[1]) {
          parts[1] = rest.replace(/^_/, '');
        }
      }
    }
    s = parts.join('.');
  }

  // 4) 大写外设名提取: 如果没有点，尝试在第一个大写字母边界分割
  //    例: DMACCR → DMA.CCR (DMA 后跟 CCR)
  if (!s.includes('.')) {
    // 常见外设前缀
    const prefixes = ['GPIO','USART','UART','SPI','I2C','TIM','ADC','DAC','CAN','DMA','RCC','PWR','BKP','CRC','RTC','IWDG','WWDG','FSMC','SDIO','USB','ETH','EXTI','AFIO','NVIC','FLASH','SCB','STK','DBGMCU'];
    for (const pf of prefixes) {
      if (s.startsWith(pf) && s.length > pf.length) {
        s = pf + '.' + s.slice(pf.length);
        break;
      }
    }
  }

  return s;
}

// 从寄存器路径提取外设名（规范化后）
function periphOfRegPath(path) {
  if (!path) return '';
  const n = normalizeRegPath(path);
  return (n.split('.')[0] || '').toUpperCase();
}

// ========== 初始化 ==========
function initApp() {
  document.getElementById('periphCount').textContent = Object.keys(chipData.peripherals).length + ' 个外设';
  renderPeriphTree();
  renderAddressTable();
  renderPeriphCards();
  renderPinView();

  const firstPeriph = Object.keys(chipData.peripherals)[0];
  if (firstPeriph) {
    selectPeripheral(firstPeriph);
  }

  initViewSwitch();
}

// ========== 视图切换 ==========
let _viewSwitchInitialized = false;
function initViewSwitch() {
  if (_viewSwitchInitialized) return;
  _viewSwitchInitialized = true;
  document.querySelectorAll('.nav-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      currentView = btn.dataset.view;

      document.getElementById('viewPeripheral').style.display = currentView === 'peripheral' ? 'flex' : 'none';
      document.getElementById('viewAddress').style.display = currentView === 'address' ? 'flex' : 'none';
      document.getElementById('viewPin').style.display = currentView === 'pin' ? 'flex' : 'none';
      document.getElementById('viewChat').style.display = currentView === 'chat' ? 'flex' : 'none';

      if (currentView === 'peripheral') {
        if (bitfieldChart) bitfieldChart.resize();
      }
      // 切换到 AI 对话视图时，手动触发 PDF 页面渲染
      //（IntersectionObserver 在视图隐藏时不会触发）
      if (currentView === 'chat') {
        // V6.4.2: 多级触发确保 PDF 渲染
        // 1. 若 PDF 未加载，先加载
        if (!_chatPdfDoc) {
          const sel = document.getElementById('chatPdfSelector');
          if (sel && sel.value) {
            console.log('[ChatPDF] 视图切换时 PDF 未加载，重新加载:', sel.value);
            loadChatPdf(sel.value);
            return;
          }
        }
        // 2. 立即触发一次渲染
        triggerChatPdfRender();
        // 3. 延迟再触发一次（确保布局稳定后）
        setTimeout(() => triggerChatPdfRender(), 100);
        // 4. 再延迟一次兜底（处理较慢的布局）
        setTimeout(() => triggerChatPdfRender(), 500);
      }
    });
  });
}

// ========== 视图1: 外设树视图 ==========

function renderPeriphTree() {
  const container = document.getElementById('peripheralTree');
  const groups = {};
  Object.values(chipData.peripherals).forEach(p => {
    const g = p.group || 'Other';
    if (!groups[g]) groups[g] = [];
    groups[g].push(p);
  });

  let html = '';
  Object.keys(groups).sort().forEach(groupName => {
    html += `<div class="periph-group">
      <div class="periph-group-title">${groupName}</div>`;
    groups[groupName].forEach(p => {
      html += `<div class="periph-item" data-name="${p.name}">
        <div class="periph-icon"></div>
        <span>${p.name}</span>
      </div>`;
    });
    html += '</div>';
  });
  container.innerHTML = html;

  container.querySelectorAll('.periph-item').forEach(item => {
    item.addEventListener('click', () => selectPeripheral(item.dataset.name));
  });

  const filter = document.getElementById('peripheralFilter');
  if (filter && filter.value) filterPeripheralTree(filter.value);
}

function filterPeripheralTree(query) {
  const container = document.getElementById('peripheralTree');
  if (!container) return;
  const needle = String(query || '').trim().toLowerCase();
  let visibleCount = 0;
  container.querySelectorAll('.empty-filter-result').forEach(el => el.remove());
  container.querySelectorAll('.periph-group').forEach(group => {
    let groupMatches = 0;
    group.querySelectorAll('.periph-item').forEach(item => {
      const matches = !needle || (item.dataset.name || '').toLowerCase().includes(needle);
      item.style.display = matches ? '' : 'none';
      if (matches) groupMatches += 1;
    });
    group.style.display = groupMatches ? '' : 'none';
    visibleCount += groupMatches;
  });
  if (needle && visibleCount === 0) {
    container.insertAdjacentHTML('beforeend', '<div class="empty-filter-result">没有匹配的外设</div>');
  }
}

function selectPeripheral(name) {
  currentPeriph = chipData.peripherals[name];
  selectedPeriphName = name;
  highlightedPeriphNames = getRelatedPeripherals(name);

  document.querySelectorAll('.periph-item').forEach(i => {
    i.classList.toggle('active', i.dataset.name === name);
  });

  renderRegList();
  if (currentPeriph.registers.length > 0) {
    selectRegister(currentPeriph.registers[0].name);
  }

  updatePeriphCardsHighlight();
  highlightPinsByPeripheral();
}

function renderRegList() {
  const container = document.getElementById('regList');
  const count = currentPeriph.registers.length;
  document.getElementById('regCount').textContent = count;

  let html = '';
  currentPeriph.registers.forEach(reg => {
    const accessClass = getAccessClass(reg.access);
    html += `<div class="reg-item" data-name="${reg.name}">
      <div class="reg-name">${reg.name}</div>
      <div class="reg-offset">0x${reg.offset.toString(16).toUpperCase().padStart(2, '0')} · <span class="${accessClass}">${reg.access}</span></div>
    </div>`;
  });
  container.innerHTML = html;

  container.querySelectorAll('.reg-item').forEach(item => {
    item.addEventListener('click', () => selectRegister(item.dataset.name));
  });

  const filter = document.getElementById('registerFilter');
  if (filter && filter.value) filterRegisterList(filter.value);
}

function filterRegisterList(query) {
  const container = document.getElementById('regList');
  if (!container) return;
  const needle = String(query || '').trim().toLowerCase();
  const items = Array.from(container.querySelectorAll('.reg-item'));
  let visibleCount = 0;
  container.querySelectorAll('.empty-filter-result').forEach(el => el.remove());
  items.forEach(item => {
    const matches = !needle || item.textContent.toLowerCase().includes(needle);
    item.style.display = matches ? '' : 'none';
    if (matches) visibleCount += 1;
  });
  const count = document.getElementById('regCount');
  if (count) count.textContent = needle ? `${visibleCount}/${items.length}` : items.length;
  if (needle && visibleCount === 0) {
    container.insertAdjacentHTML('beforeend', '<div class="empty-filter-result">没有匹配的寄存器</div>');
  }
}

function selectRegister(name) {
  currentReg = currentPeriph.registers.find(r => r.name === name);
  document.querySelectorAll('.reg-item').forEach(i => {
    i.classList.toggle('active', i.dataset.name === name);
  });
  currentRegValue = Number(currentReg.reset_value || 0) >>> 0;
  renderRegDetail();
}

function renderRegDetail() {
  const reg = currentReg;
  const width = Number(reg.width || 32);
  const baseAddress = Number(currentPeriph.base_address || 0);
  const offset = Number(reg.offset || 0);
  const absoluteAddress = baseAddress + offset;
  document.getElementById('regName').textContent = reg.name;
  document.getElementById('regDesc').textContent = reg.description || '暂无说明，可先从下方位域名称了解它控制的功能。';

  const baseStr = formatHex(baseAddress, 8);
  const offsetStr = formatHex(offset, Math.max(2, Math.ceil(width / 8)));
  const absoluteStr = formatHex(absoluteAddress, 8);
  const resetStr = formatHex(Number(reg.reset_value || 0) >>> 0, Math.ceil(width / 4));
  const accessClass = getAccessClass(reg.access);

  document.getElementById('regMeta').innerHTML = `
    <span class="meta-tag">外设：${escapeHtml(currentPeriph.name || '—')}</span>
    <span class="meta-tag">寄存器：${escapeHtml(reg.name || '—')}</span>
    <span class="meta-tag ${accessClass}">${getAccessName(reg.access)}</span>
  `;
  document.getElementById('regPurpose').textContent = reg.description ||
    `${reg.name} 属于 ${currentPeriph.name} 外设。它的具体作用可结合下方位域名称和说明理解。`;
  document.getElementById('regBaseAddress').textContent = baseStr;
  document.getElementById('regOffsetValue').textContent = offsetStr;
  document.getElementById('regAbsoluteAddress').textContent = absoluteStr;
  document.getElementById('regAccessName').textContent = getAccessName(reg.access);
  document.getElementById('regAccessHelp').textContent = accessDesc(reg.access);
  document.getElementById('regResetValue').textContent = resetStr;
  document.getElementById('regWidthValue').textContent = `${width} bit`;

  renderBitfieldChart();
  renderBitfieldList();
  updateValueDisplay();
}

function formatHex(value, digits) {
  const numeric = Number(value || 0);
  return '0x' + numeric.toString(16).toUpperCase().padStart(digits, '0');
}

function getAccessClass(access) {
  const a = (access || '').toLowerCase();
  if (a === 'ro' || a === 'read-only' || a === 'r') return 'ro';
  if (a === 'wo' || a === 'write-only' || a === 'w') return 'wo';
  if (a === 'mixed') return 'mixed';
  return 'rw';
}

function getAccessName(access) {
  const a = (access || '').toLowerCase();
  if (a === 'ro' || a === 'read-only' || a === 'r') return '只读';
  if (a === 'wo' || a === 'write-only' || a === 'w') return '只写';
  if (a === 'mixed') return '混合访问';
  return '可读写';
}

function getAccessIcon(access) {
  const a = (access || '').toLowerCase();
  if (a === 'ro' || a === 'read-only' || a === 'r') return '👁️';
  if (a === 'wo' || a === 'write-only' || a === 'w') return '✏️';
  if (a === 'mixed') return '🔀';
  return '✍️';
}

function accessDesc(access) {
  const a = (access || '').toLowerCase();
  if (a === 'ro' || a === 'read-only' || a === 'r') return '只读寄存器 - 只能读取，不能写入';
  if (a === 'wo' || a === 'write-only' || a === 'w') return '只写寄存器 - 只能写入，读取行为由芯片手册定义';
  if (a === 'mixed') return '混合访问 - 部分位只读，部分位可写';
  return '可读写寄存器 - 允许软件读取和修改';
}

function renderBitfieldChart() {
  const chartDom = document.getElementById('bitfieldChart');
  if (!bitfieldChart) {
    bitfieldChart = echarts.init(chartDom);
  } else {
    bitfieldChart.dispose();
    bitfieldChart = echarts.init(chartDom);
  }

  const reg = currentReg;
  const width = reg.width;
  const rootStyles = getComputedStyle(document.documentElement);
  const reservedColor = rootStyles.getPropertyValue('--bg-tertiary').trim() || '#ded8cc';
  const axisColor = rootStyles.getPropertyValue('--text-dim').trim() || '#8a8175';
  const bitfields = reg.bitfields.slice().sort((a, b) => b.bits[0] - a.bits[0]);

  const data = [];
  let colorIdx = 0;
  let nextBit = width - 1;

  bitfields.forEach(bf => {
    const start = bf.bits[0];
    const end = bf.bits.length > 1 && bf.bits[1] != null ? bf.bits[1] : bf.bits[0];
    const high = Math.max(start, end);
    const low = Math.min(start, end);

    if (nextBit > high) {
      data.push({
        name: '',
        value: nextBit - high,
        itemStyle: { color: reservedColor },
        isReserved: true,
        startBit: high + 1,
        endBit: nextBit
      });
    }

    data.push({
      name: bf.name,
      value: high - low + 1,
      itemStyle: { color: BF_COLORS[colorIdx % BF_COLORS.length] },
      bitfield: bf,
      startBit: low,
      endBit: high
    });
    colorIdx++;
    nextBit = low - 1;
  });

  if (nextBit >= 0) {
    data.push({
      name: '',
      value: nextBit + 1,
      itemStyle: { color: reservedColor },
      isReserved: true,
      startBit: 0,
      endBit: nextBit
    });
  }

  const option = {
    tooltip: {
      trigger: 'item',
      formatter: function(params) {
        if (params.data.isReserved) {
          return `保留位<br/>bit ${params.data.endBit} ~ ${params.data.startBit}`;
        }
        const bf = params.data.bitfield;
        return `<b>${bf.name}</b><br/>
          bit ${params.data.endBit} ~ ${params.data.startBit}<br/>
          ${escapeHtml(bf.description || '暂无说明')}<br/>
          访问: ${getAccessName(bf.access || reg.access)}`;
      }
    },
    grid: { left: 10, right: 10, top: 20, bottom: 20 },
    xAxis: { type: 'value', max: width, show: false },
    yAxis: { type: 'category', data: [''], show: false },
    series: data.map(segment => ({
      type: 'bar',
      stack: 'total',
      data: [segment],
      barWidth: 30,
      label: {
        show: true,
        position: 'inside',
        formatter: function(params) {
          if (params.data.isReserved) return '';
          if (params.value <= 2) return '';
          return params.name;
        },
        color: '#fff',
        fontSize: 10,
        fontWeight: 500
      },
      itemStyle: { borderRadius: [0, 0, 0, 0] },
    })),
    graphic: Array.from({ length: width }, (_, i) => i).filter(i => i % 4 === 0 || i === width - 1 || i === 0).map(b => ({
      type: 'text',
      left: `${(1 - b / width) * 100}%`,
      bottom: 5,
      style: { text: b, fill: axisColor, fontSize: 9, textAlign: 'center' }
    }))
  };

  bitfieldChart.setOption(option);

  bitfieldChart.on('click', function(params) {
    if (!params.data.isReserved && params.data.bitfield) {
      const bfName = params.data.bitfield.name;
      const el = document.querySelector(`.bf-item[data-name="${CSS.escape(bfName)}"]`);
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        document.querySelectorAll('.bf-item').forEach(i => i.classList.remove('active'));
        el.classList.add('active');
      }
    }
  });

  if (!_bitfieldResizeBound) {
    _bitfieldResizeBound = true;
    window.addEventListener('resize', () => {
      if (bitfieldChart) bitfieldChart.resize();
    });
  }
}

function renderBitfieldList() {
  const container = document.getElementById('bfList');
  const reg = currentReg;
  const sorted = reg.bitfields.slice().sort((a, b) => b.bits[0] - a.bits[0]);

  if (sorted.length === 0) {
    container.innerHTML = '<div class="empty-filter-result">该寄存器暂时没有可用的位域定义</div>';
    return;
  }

  let html = '';
  sorted.forEach((bf, idx) => {
    const start = bf.bits[0];
    const end = bf.bits.length > 1 && bf.bits[1] != null ? bf.bits[1] : bf.bits[0];
    const high = Math.max(start, end);
    const low = Math.min(start, end);
    const bitStr = low === high ? `bit ${low}` : `bit ${high}~${low}`;
    const color = BF_COLORS[idx % BF_COLORS.length];
    const access = bf.access || reg.access;
    const accessClass = getAccessClass(access);
    const accessName = getAccessName(access);
    const fieldWidth = high - low + 1;
    const maxValue = fieldWidth >= 32 ? 0xFFFFFFFF : (2 ** fieldWidth) - 1;
    const fieldValue = Math.floor((currentRegValue >>> 0) / (2 ** low)) % (2 ** Math.min(fieldWidth, 32));
    const safeName = escapeHtml(String(bf.name || '未命名位域'));
    const safeDescription = escapeHtml(String(bf.description || '暂无文字说明，可结合位域名称和参考手册理解。'));

    html += `<div class="bf-item" data-name="${safeName}">
      <div class="bf-index" style="background:${color}">${idx + 1}</div>
      <div class="bf-info">
        <div class="bf-title-row">
          <span class="bf-name" style="color:${color}">${safeName}</span>
          <span class="bf-bits">${bitStr}</span>
          <span class="bf-access ${accessClass}">${accessName}</span>
        </div>
        <div class="bf-desc">${safeDescription}</div>
        <div class="bf-explainer">${accessDesc(access)}</div>
        <div class="bf-enum">`;

    if (accessClass === 'ro') {
      html += '<div class="bf-explainer">这是状态位，只需读取观察，不应由软件直接修改。</div>';
    } else if (bf.enum_values && Object.keys(bf.enum_values).length > 0) {
      html += `<select data-bf="${safeName}">
        <option value="">选择一个含义明确的值</option>`;
      Object.entries(bf.enum_values).forEach(([val, desc]) => {
        const selected = Number(val) === fieldValue ? ' selected' : '';
        html += `<option value="${escapeHtml(String(val))}"${selected}>${escapeHtml(String(val))}：${escapeHtml(String(desc))}</option>`;
      });
      html += `</select>`;
    } else {
      html += `<div class="bf-value-control">
        <label>输入 0～${maxValue}</label>
        <input type="number" data-bf="${safeName}" min="0" max="${maxValue}" value="${fieldValue}" aria-label="设置 ${safeName} 的值">
      </div>`;
    }

    html += `</div></div></div>`;
  });
  container.innerHTML = html;

  container.querySelectorAll('.bf-item').forEach(item => {
    item.addEventListener('click', (e) => {
      if (e.target.closest('select, input')) return;
      item.classList.toggle('active');
    });
  });

  container.querySelectorAll('select, input[data-bf]').forEach(control => {
    control.addEventListener('change', (e) => {
      e.stopPropagation();
      const bfName = control.dataset.bf;
      if (control.value === '') return;
      const val = Number(control.value);
      if (isNaN(val)) return;
      try {
        setBitfieldValue(bfName, val);
      } catch (error) {
        document.getElementById('registerValueStatus').textContent = error.message;
      }
    });
  });
}

function setBitfieldValue(bfName, value) {
  const bf = currentReg.bitfields.find(b => b.name === bfName);
  if (!bf || getAccessClass(bf.access || currentReg.access) === 'ro') return;
  currentRegValue = RegisterValues.setField(currentRegValue, bf.bits, value, currentReg.width);

  updateValueDisplay();
}

function updateValueDisplay() {
  const reg = currentReg;
  document.getElementById('valueHex').textContent =
    '0x' + (currentRegValue >>> 0).toString(16).toUpperCase().padStart(reg.width / 4, '0');
  document.getElementById('valueBin').textContent =
    (currentRegValue >>> 0).toString(2).padStart(reg.width, '0');
  const status = document.getElementById('registerValueStatus');
  const reset = Number(reg.reset_value || 0) >>> 0;
  const changed = ((currentRegValue >>> 0) ^ reset) >>> 0;
  status.textContent = reg.reset_value == null ? '未提供复位值，无法比较差异。' :
    (changed ? `与复位值不同的位掩码：${formatHex(changed, Math.ceil(reg.width / 4))}` : '当前值与复位值一致。');
}

function applyRegisterValue() {
  try {
    currentRegValue = RegisterValues.parse(document.getElementById('registerValueInput').value, currentReg.width);
    renderBitfieldList();
    updateValueDisplay();
  } catch (error) {
    document.getElementById('registerValueStatus').textContent = error.message;
  }
}

function resetRegisterValue() {
  if (!currentReg) return;
  currentRegValue = Number(currentReg.reset_value || 0) >>> 0;
  renderBitfieldList();
  updateValueDisplay();
}

// ========== 视图2: 地址空间视图 ==========

// 地址表排序模式: 'address' | 'peripheral'
let addressSortMode = 'address';

function renderAddressTable() {
  const container = document.getElementById('addressScroll');
  let rows = [];

  // 全局收集所有寄存器
  Object.values(chipData.peripherals).forEach(p => {
    const baseAddr = p.base_address || 0;
    const group = p.group || 'Other';
    const gColor = getGroupColor(group);
    p.registers.forEach(r => {
      rows.push({
        address: baseAddr + r.offset,
        peripheral: p.name,
        periphBase: baseAddr,
        group: group,
        groupColor: gColor,
        register: r,
        accessClass: getAccessClass(r.access),
      });
    });
  });

  // 排序：按外设 或 按地址
  if (addressSortMode === 'peripheral') {
    rows.sort((a, b) => {
      if (a.periphBase !== b.periphBase) return a.periphBase - b.periphBase;
      if (a.peripheral !== b.peripheral) return a.peripheral.localeCompare(b.peripheral);
      return a.address - b.address;
    });
  } else {
    rows.sort((a, b) => a.address - b.address);
  }

  let html = '';
  let lastGroup = null;
  let lastPeriph = null;

  rows.forEach((row, idx) => {
    const gColor = row.groupColor;
    const fullAddrStr = '0x' + row.address.toString(16).toUpperCase().padStart(8, '0');
    const localAddrStr = '0x' + row.register.offset.toString(16).toUpperCase().padStart(4, '0');
    const reg = row.register;
    const regName = reg.name;
    const offsetStr = '0x' + reg.offset.toString(16).toUpperCase().padStart(2, '0');
    const resetStr = reg.reset_value != null
      ? '0x' + reg.reset_value.toString(16).toUpperCase().padStart((reg.width || 32) / 4, '0')
      : '—';

    // 按外设排序：先按分组，再按外设展示分隔
    if (addressSortMode === 'peripheral') {
      if (row.group !== lastGroup) {
        html += `<div class="addr-group-tag">
          <div class="addr-group-tag-line" style="background:${gColor.primary};"></div>
          <span class="addr-group-tag-name" style="color:${gColor.primary};">${row.group}</span>
          <div class="addr-group-tag-line" style="background:${gColor.primary};"></div>
        </div>`;
        lastGroup = row.group;
        lastPeriph = null;
      }
      if (row.peripheral !== lastPeriph) {
        html += `<div class="addr-periph-tag">
          <span class="addr-periph-tag-name" style="color:${gColor.primary};">${row.peripheral}</span>
        </div>`;
        lastPeriph = row.peripheral;
      }
    } else {
      // 按地址排序：分组变化时插入轻量分隔
      if (row.group !== lastGroup) {
        html += `<div class="addr-group-tag">
          <div class="addr-group-tag-line" style="background:${gColor.primary};"></div>
          <span class="addr-group-tag-name" style="color:${gColor.primary};">${row.group}</span>
          <div class="addr-group-tag-line" style="background:${gColor.primary};"></div>
        </div>`;
        lastGroup = row.group;
      }
    }

    html += `<div class="addr-card" data-group="${row.group}" data-periph="${row.peripheral}" data-reg="${regName}" data-addr="${row.address}"
      style="--card-accent:${gColor.primary};border-left-color:${gColor.primary};">
      <div class="addr-card-top">
        <span class="addr-addr" title="物理地址 ${fullAddrStr}">${fullAddrStr}</span>
        <span class="addr-periph" style="--periph-bg:${gColor.light};--periph-color:${gColor.primary};">${row.peripheral}</span>
        <span class="addr-reg">${regName}</span>
        <span class="addr-access ${row.accessClass}" title="${accessDesc(reg.access)}">${reg.access}</span>
        <span class="addr-expand-hint">点击展开详情</span>
        <span class="addr-expand-icon">▼</span>
      </div>
      ${renderBitmapStrip(reg, idx)}
      <div class="addr-detail">
        <div class="addr-detail-inner">
          <div class="addr-desc"><strong>${regName}</strong> · ${row.peripheral}寄存器${getAccessName(reg.access)}</div>
          <div class="addr-reg-desc">${reg.description || '该寄存器暂无详细描述，请参考数据手册相关章节。'}</div>
          <div class="addr-meta-row">
            <div class="addr-meta-item">📍 地址 <span>${fullAddrStr}</span></div>
            <div class="addr-meta-item">📐 偏移 <span>${offsetStr}</span></div>
            <div class="addr-meta-item">📏 位宽 <span>${reg.width || 32} bit</span></div>
            <div class="addr-meta-item">🔄 复位值 <span>${resetStr}</span></div>
            <div class="addr-meta-item">${getAccessIcon(reg.access)} 访问 <span>${getAccessName(reg.access)}</span></div>
          </div>
          ${renderAddrBitfieldList(reg, idx)}
        </div>
      </div>
    </div>`;
  });

  container.innerHTML = html;

  container.querySelectorAll('.addr-card').forEach(card => {
    card.addEventListener('click', (e) => {
      if (e.target.classList.contains('bitmap-cell')) return;
      const wasExpanded = card.classList.contains('expanded');
      container.querySelectorAll('.addr-card.expanded').forEach(c => c.classList.remove('expanded'));
      if (!wasExpanded) {
        card.classList.add('expanded');
      }
    });

    card.addEventListener('dblclick', () => {
      const periphName = card.dataset.periph;
      const regName = card.dataset.reg;
      selectPeripheral(periphName);
      if (currentPeriph) {
        const reg = currentPeriph.registers.find(r => r.name === regName);
        if (reg) selectRegister(regName);
      }
      currentView = 'peripheral';
      document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
      document.querySelector('.nav-btn[data-view="peripheral"]').classList.add('active');
      document.getElementById('viewPeripheral').style.display = 'flex';
      document.getElementById('viewAddress').style.display = 'none';
      document.getElementById('viewPin').style.display = 'none';
      document.getElementById('viewChat').style.display = 'none';
    });
  });

  // 重渲染后应用过滤
  applyAddressFilter();

  // 渲染地址条
  renderAddressMap();
}

function renderAddressMap() {
  const track = document.getElementById('addressMapTrack');
  const scrollIndicator = document.getElementById('addressMapIndicator');
  if (!track) return;

  let rows = [];
  const GENERIC_PERIPH_INSTANCES = {
    'GPIO': ['GPIOA', 'GPIOB', 'GPIOC', 'GPIOD', 'GPIOE'],
    'USART': ['USART1', 'USART2', 'USART3'],
    'SPI': ['SPI1', 'SPI2', 'SPI3'],
    'I2C': ['I2C1', 'I2C2'],
    'ADC': ['ADC1', 'ADC2', 'ADC3'],
    'DMA': ['DMA1', 'DMA2'],
    'CAN': ['CAN1'],
  };

  const family = (chipData.chip && chipData.chip.family) || '';
  const chipName = (chipData.chip && chipData.chip.name) || '';
  let baseMap = null;
  if (family && KNOWN_BASE_ADDR_MAPS[family]) baseMap = KNOWN_BASE_ADDR_MAPS[family];
  else {
    for (const key of Object.keys(KNOWN_BASE_ADDR_MAPS)) {
      if (chipName.startsWith(key) || family.startsWith(key)) {
        baseMap = KNOWN_BASE_ADDR_MAPS[key];
        break;
      }
    }
  }

  Object.values(chipData.peripherals).forEach(p => {
    const instances = GENERIC_PERIPH_INSTANCES[p.name] || [p.name];
    instances.forEach(instanceName => {
      let baseAddr = 0;
      if (GENERIC_PERIPH_INSTANCES[p.name]) {
        baseAddr = (baseMap && baseMap[instanceName]) || 0;
      } else {
        baseAddr = p.base_address || (baseMap && baseMap[instanceName]) || 0;
      }
      if (baseAddr === 0) return;
      const group = p.group || 'Other';
      const gColor = getGroupColor(group);
      p.registers.forEach(r => {
        rows.push({
          address: baseAddr + r.offset,
          size: (r.width || 32) / 8,
          peripheral: instanceName,
          regName: r.name,
          color: gColor.primary,
          group: group
        });
      });
    });
  });

  rows.sort((a, b) => a.address - b.address);
  if (rows.length === 0) {
    track.innerHTML = '';
    if (scrollIndicator) scrollIndicator.style.display = 'none';
    return;
  }

  const minAddr = rows[0].address;
  const maxAddr = rows[rows.length - 1].address + rows[rows.length - 1].size;
  const totalRange = maxAddr - minAddr;

  const TARGET_WIDTH = 1600;
  const COMPRESS_THRESHOLD = 4096;
  const COMPRESS_PX = 30; // 压缩后间隙固定像素宽度

  // 第一步：用初始比例估算scale，确定每个gap压缩后对应的地址范围
  const initScale = TARGET_WIDTH / totalRange;
  const gaps = [];
  let gapSavings = 0;
  for (let i = 0; i < rows.length - 1; i++) {
    const gapStart = rows[i].address + rows[i].size;
    const gapEnd = rows[i + 1].address;
    const gapSize = gapEnd - gapStart;
    if (gapSize > COMPRESS_THRESHOLD) {
      const compressedSize = COMPRESS_PX / initScale;
      const saved = gapSize - compressedSize;
      gaps.push({ start: gapStart, end: gapEnd, saved, compressedSize });
      gapSavings += saved;
    }
  }

  // 第二步：基于压缩后的范围计算真实scale
  const compressedRange = totalRange - gapSavings;
  const mapWidth = TARGET_WIDTH;
  const scale = mapWidth / compressedRange;

  function addrToX(addr) {
    let x = (addr - minAddr) * scale;
    for (const gap of gaps) {
      if (addr > gap.end) {
        x -= gap.saved * scale;
      } else if (addr > gap.start) {
        const overhang = addr - gap.start;
        const compressedPortion = overhang / (gap.end - gap.start) * gap.compressedSize;
        x -= (overhang - compressedPortion) * scale;
      }
    }
    return x;
  }

  let html = '';

  const regionInfo = getAddressRegionInfo(minAddr, maxAddr);
  regionInfo.forEach(region => {
    const regStart = Math.max(region.start, minAddr);
    const regEnd = Math.min(region.end, maxAddr);
    if (regEnd <= regStart) return;
    const left = addrToX(regStart);
    const width = addrToX(regEnd) - left;
    if (width > 4) {
      html += `<div class="address-map-region" style="left:${left}px;width:${width}px;background:${region.color}40;"
        title="${region.name}\n${region.desc}\n0x${regStart.toString(16).toUpperCase().padStart(8, '0')} - 0x${regEnd.toString(16).toUpperCase().padStart(8, '0')}">
        <div class="address-map-region-label">${region.name}</div>
      </div>`;
    }
  });

  gaps.forEach(gap => {
    const left = addrToX(gap.start);
    const width = addrToX(gap.end) - left;
    if (width > 6) {
      const origSize = gap.end - gap.start;
      html += `<div class="address-map-gap-compressed" style="left:${left}px;width:${width}px;"
        title="压缩区域 (原始 ${origSize} 字节，约 ${(origSize/1024).toFixed(1)} KB)\n点击查看详情">
        <span class="gap-ellipsis">···</span>
      </div>`;
    }
  });

  rows.forEach(row => {
    const left = addrToX(row.address);
    const segWidth = Math.max(row.size * scale, 1.5);
    const isSelected = row.peripheral === selectedPeriphName &&
                      (currentReg && currentReg.name === row.regName);
    const isHighlighted = row.peripheral === selectedPeriphName ||
                         highlightedPeriphNames.includes(row.peripheral);
    const segClass = isSelected ? 'selected' : (isHighlighted ? 'highlighted' : '');

    html += `<div class="address-map-segment ${segClass}"
      style="width:${segWidth}px;background:${row.color};left:${left}px;"
      data-addr="${row.address}">
      <div class="address-map-tooltip">
        ${row.peripheral} - ${row.regName}<br>
        <span style="color:var(--text-faint);">0x${row.address.toString(16).toUpperCase().padStart(8, '0')}</span>
      </div>
    </div>`;
  });

  const labelCount = 6;
  const rawStep = totalRange / labelCount;
  const labelStep = Math.pow(2, Math.ceil(Math.log2(rawStep)));
  const startLabel = Math.floor(minAddr / labelStep) * labelStep;
  for (let addr = startLabel; addr <= maxAddr; addr += labelStep) {
    const left = addrToX(addr);
    let label;
    if (addr >= 0x100000) {
      label = '0x' + (addr >> 12).toString(16).toUpperCase() + 'K';
    } else {
      label = '0x' + addr.toString(16).toUpperCase();
    }
    html += `<div class="address-map-label" style="left:${left}px;">${label}</div>`;
  }

  track.innerHTML = html;
  track.style.width = mapWidth + 'px';

  if (scrollIndicator) {
    scrollIndicator.style.display = 'block';
    scrollIndicator.style.width = Math.min(120, mapWidth * 0.15) + 'px';
  }

  const scrollContainer = document.getElementById('addressScroll');
  scrollContainer.removeEventListener('scroll', updateAddressMapIndicator);
  scrollContainer.addEventListener('scroll', updateAddressMapIndicator);

  track.querySelectorAll('.address-map-segment').forEach(seg => {
    seg.addEventListener('click', () => {
      const addr = parseInt(seg.dataset.addr);
      const card = document.querySelector(`.addr-card[data-addr="${addr}"]`);
      if (card) {
        card.scrollIntoView({ behavior: 'smooth', block: 'center' });
        card.classList.add('highlight');
        setTimeout(() => card.classList.remove('highlight'), 1000);
      }
    });
  });

  updateAddressMapIndicator();
}

function getAddressRegionInfo(minAddr, maxAddr) {
  const regions = [
    { name: 'Flash', start: 0x08000000, end: 0x08200000, color: '#f59e0b', desc: '程序存储器 (Flash)' },
    { name: 'SRAM', start: 0x20000000, end: 0x20050000, color: '#43e97b', desc: '静态随机存取存储器' },
    { name: 'Periph', start: 0x40000000, end: 0x50000000, color: '#667eea', desc: '外设寄存器区域' },
    { name: 'Cortex-M', start: 0xE0000000, end: 0xE0100000, color: '#f093fb', desc: 'Cortex-M 系统外设' },
  ];

  const result = [];
  regions.forEach(r => {
    if (minAddr <= r.end && maxAddr >= r.start) {
      result.push(r);
    }
  });
  return result;
}

function updateAddressMapIndicator() {
  const scrollContainer = document.getElementById('addressScroll');
  const track = document.getElementById('addressMapTrack');
  const indicator = document.getElementById('addressMapIndicator');
  if (!scrollContainer || !track || !indicator) return;

  const totalHeight = scrollContainer.scrollHeight - scrollContainer.clientHeight;
  const scrollPercent = totalHeight > 0 ? scrollContainer.scrollTop / totalHeight : 0;

  const trackWidth = parseInt(track.style.width) || track.offsetWidth;
  const indicatorWidth = indicator.offsetWidth || 100;
  const maxLeft = trackWidth - indicatorWidth;
  const left = scrollPercent * maxLeft;

  indicator.style.left = left + 'px';
}

function renderAddrBitfieldList(reg, seedIdx) {
  const bitfields = reg.bitfields || [];
  if (bitfields.length === 0) {
    return '<div class="addr-bf-title">位域</div><div style="font-size:11px;color:var(--text-faint);">无位域信息</div>';
  }

  const sorted = bitfields.slice().sort((a, b) => {
    const aHi = Math.max(a.bits[0], a.bits[1] || a.bits[0]);
    const bHi = Math.max(b.bits[0], b.bits[1] || b.bits[0]);
    return bHi - aHi;
  });

  let colorIdx = seedIdx * 3;
  let bfIdx = 0;
  let html = '<div class="addr-bf-title">🔍 位域详情 (' + sorted.length + ')</div>';
  sorted.forEach(bf => {
    const lo = Math.min(bf.bits[0], bf.bits[1] || bf.bits[0]);
    const hi = Math.max(bf.bits[0], bf.bits[1] || bf.bits[0]);
    const bitLabel = lo === hi ? `bit ${lo}` : `bit ${hi}~${lo}`;
    const color = BF_COLORS[colorIdx % BF_COLORS.length];
    colorIdx++;
    const access = bf.access || reg.access || '';
    const desc = bf.description || '该位域暂无详细描述';
    const accessClass = getAccessClass(access);
    const accessName = getAccessName(access);
    const accessIcon = getAccessIcon(access);
    html += `<div class="addr-bf-row" style="animation-delay:${bfIdx * 40}ms;">
      <div class="addr-bf-dot" style="background:${color};"></div>
      <div class="addr-bf-name">${bf.name}</div>
      <div class="addr-bf-bits">${bitLabel}</div>
      <div class="addr-bf-access ${accessClass}" title="${accessName}">${accessIcon} ${accessName}</div>
      <div class="addr-bf-desc">${desc}</div>
    </div>`;
    bfIdx++;
  });
  return html;
}

function renderBitmapStrip(reg, seedIdx) {
  const width = reg.width || 32;
  const bitfields = reg.bitfields || [];
  if (bitfields.length === 0) {
    return '<div style="font-size:10px;color:var(--text-dimmer);padding:2px 0;">无位域信息</div>';
  }

  const sorted = bitfields.slice().sort((a, b) => {
    const aHi = Math.max(a.bits[0], a.bits[1] || a.bits[0]);
    const bHi = Math.max(b.bits[0], b.bits[1] || b.bits[0]);
    return bHi - aHi;
  });

  const segments = [];
  let nextBit = width - 1;
  let colorIdx = seedIdx * 3;

  sorted.forEach(bf => {
    const lo = Math.min(bf.bits[0], bf.bits[1] || bf.bits[0]);
    const hi = Math.max(bf.bits[0], bf.bits[1] || bf.bits[0]);

    if (nextBit > hi) {
      segments.push({ type: 'reserved', bits: nextBit - hi, start: hi + 1, end: nextBit });
    }

    const color = BF_COLORS[colorIdx % BF_COLORS.length];
    colorIdx++;
    segments.push({
      type: 'field',
      bits: hi - lo + 1,
      start: lo,
      end: hi,
      name: bf.name,
      color: color,
      desc: bf.description || '',
      access: bf.access || reg.access
    });
    nextBit = lo - 1;
  });

  if (nextBit >= 0) {
    segments.push({ type: 'reserved', bits: nextBit + 1, start: 0, end: nextBit });
  }

  let html = '<div class="bitmap-row">';
  let segIdx = 0;
  segments.forEach(seg => {
    const flex = seg.bits / width * 100;
    if (seg.type === 'reserved') {
      html += `<div class="bitmap-cell reserved" style="flex:${flex};animation-delay:${segIdx * 30}ms;" title="保留位 ${seg.end}~${seg.start}"></div>`;
    } else {
      const bitRange = seg.start === seg.end ? `bit${seg.start}` : `bit${seg.end}~${seg.start}`;
      const showLabel = seg.bits >= 4 ? `${seg.name} (${seg.end}-${seg.start})` :
                        (seg.bits >= 2 ? seg.name : '');
      html += `<div class="bitmap-cell bf-cell" style="flex:${flex};background:${seg.color};animation-delay:${segIdx * 30}ms;"
        title="${seg.name} ${bitRange}\n${seg.desc} [${seg.access}]">
        <span class="bf-cell-label">${showLabel}</span>
        <span class="bf-cell-bitrange">${seg.end}-${seg.start}</span>
      </div>`;
    }
    segIdx++;
  });
  html += '</div>';

  html += '<div class="bitmap-labels"><span>' + (width - 1) + '</span><span>0</span></div>';

  return html;
}

function renderPeriphCards() {
  const container = document.getElementById('periphCards');
  const groups = {};
  Object.values(chipData.peripherals).forEach(p => {
    const g = p.group || 'Other';
    if (!groups[g]) groups[g] = [];
    groups[g].push(p);
  });

  let html = '';
  Object.keys(groups).sort().forEach(groupName => {
    html += `<div style="padding:8px 0;">
      <div style="font-size:11px;color:var(--text-faint);padding:4px 8px;font-weight:600;text-transform:uppercase;letter-spacing:0.5px;">${groupName}</div>`;
    groups[groupName].forEach(p => {
      let baseAddrStr, baseClass;
      if (p.base_address != null) {
        baseAddrStr = '0x' + p.base_address.toString(16).toUpperCase().padStart(8, '0');
        baseClass = '';
      } else {
        baseAddrStr = '无地址';
        baseClass = 'unknown';
      }
      html += `<div class="periph-card" data-name="${p.name}">
        <div class="periph-card-header">
          <span class="periph-card-name">${p.name}</span>
          <span class="periph-card-base ${baseClass}">${baseAddrStr}</span>
        </div>
        <div class="periph-card-desc">${p.description || '无描述'}</div>
        <div class="periph-card-stats">
          <span><div class="icon"></div>${p.registers.length} 寄存器</span>
          <span><div class="icon" style="background:var(--color-danger);"></div>${getDependencyCount(p.name)} 关联</span>
        </div>
      </div>`;
    });
    html += '</div>';
  });
  container.innerHTML = html;

  container.querySelectorAll('.periph-card').forEach(card => {
    card.addEventListener('click', () => selectPeriphCard(card.dataset.name));
  });
}

function getDependencyCount(periphName) {
  if (!chipData.config_relations) return 0;
  const deps = chipData.config_relations.peripheral_dependencies || [];
  const periphNames = Object.keys(chipData.peripherals);
  let count = 0;
  deps.forEach(d => {
    const fp = d.from_peripheral || '';
    const tp = d.to_peripheral || '';
    if (periphMatch(fp, periphName, periphNames) || periphMatch(tp, periphName, periphNames)) {
      count++;
    }
  });
  return count;
}

// 统一外设名匹配（含通配符）
function periphMatch(target, periphName, periphNames) {
  if (!target || !periphName) return false;
  const t = target.toUpperCase();
  const p = periphName.toUpperCase();
  if (t === p) return true;
  // 通配: GPIO 匹配 GPIOA/GPIOB/GPIOx
  // target 是 GPIO，periph 是 GPIOA
  if (t.length > p.length && t.startsWith(p)) return true;
  // periph 是 GPIO，target 是 GPIOA
  if (p.length > t.length && p.startsWith(t)) return true;
  // 同族匹配 GPIO↔GPIOx
  if (t.replace(/X+$/, '') === p.replace(/X+$/, '') && t.replace(/X+$/, '').length > 0) return true;
  return false;
}

function selectPeriphCard(name) {
  // 再次点击同一个 → 取消选中
  if (selectedPeriphName === name) {
    selectedPeriphName = null;
    highlightedPeriphNames = [];
    highlightedRegisters = [];

    document.querySelectorAll('.periph-card').forEach(c => {
      c.classList.remove('selected', 'highlighted');
    });

    highlightAddressTable();
    renderRelations(null);
    applyAddressFilter();
    highlightPinsByPeripheral();
    return;
  }

  selectedPeriphName = name;
  highlightedPeriphNames = getRelatedPeripherals(name);
  highlightedRegisters = getRelatedRegisters(name);

  document.querySelectorAll('.periph-card').forEach(c => {
    c.classList.remove('selected', 'highlighted');
    if (c.dataset.name === name) {
      c.classList.add('selected');
    } else if (highlightedPeriphNames.includes(c.dataset.name)) {
      c.classList.add('highlighted');
    }
  });

  highlightAddressTable();
  renderRelations(name);
  applyAddressFilter();
  highlightPinsByPeripheral();
}

function getRelatedPeripherals(periphName) {
  if (!chipData.config_relations) return [];
  const deps = chipData.config_relations.peripheral_dependencies || [];
  const related = new Set();
  const periphNames = Object.keys(chipData.peripherals);

  deps.forEach(d => {
    const from = d.from_peripheral || '';
    const to = d.to_peripheral || '';
    if (periphMatch(from, periphName, periphNames)) {
      periphNames.forEach(pn => {
        if (periphMatch(to, pn, periphNames)) related.add(pn);
      });
    }
    if (periphMatch(to, periphName, periphNames)) {
      periphNames.forEach(pn => {
        if (periphMatch(from, pn, periphNames)) related.add(pn);
      });
    }
  });
  // 移除自身
  related.delete(periphName);
  return Array.from(related);
}

function getRelatedRegisters(periphName) {
  if (!chipData.config_relations) return [];
  const interactions = chipData.config_relations.register_interactions || [];
  const periphNames = Object.keys(chipData.peripherals);
  const related = new Set();

  interactions.forEach(i => {
    const tp = periphOfRegPath(i.trigger_register);
    const ap = periphOfRegPath(i.affected_register);
    if (periphMatch(tp, periphName, periphNames)) {
      related.add(normalizeRegPath(i.affected_register));
    }
    if (periphMatch(ap, periphName, periphNames)) {
      related.add(normalizeRegPath(i.trigger_register));
    }
  });
  return Array.from(related);
}

function highlightAddressTable() {
  const cards = document.querySelectorAll('.addr-card');
  const hasSelection = selectedPeriphName !== null;
  const periphNames = Object.keys(chipData.peripherals);

  cards.forEach(card => {
    card.classList.remove('highlight', 'reg-highlight', 'dim');
    const periph = card.dataset.periph;
    const reg = card.dataset.reg;

    if (!hasSelection) return;

    const isSelf = periph === selectedPeriphName;
    const isPeriphMatch = isSelf || highlightedPeriphNames.includes(periph);
    let isRegMatch = false;

    if (highlightedRegisters && highlightedRegisters.length > 0) {
      isRegMatch = highlightedRegisters.some(fullReg => {
        const parts = normalizeRegPath(fullReg).split('.');
        const regPeriph = parts[0];
        const regName = parts[1];
        if (regName !== reg) return false;
        if (periphMatch(regPeriph, periph, periphNames)) return true;
        if (periphMatch(regPeriph, selectedPeriphName, periphNames) && isSelf) return true;
        return false;
      });
    }

    if (isPeriphMatch) card.classList.add('highlight');
    if (isRegMatch) card.classList.add('reg-highlight');
    if (!isPeriphMatch && !isRegMatch) card.classList.add('dim');
  });
}

function renderRelations(periphName) {
  const container = document.getElementById('relationsList');
  const relationsPanel = document.getElementById('relationsPanel');

  if (!chipData.config_relations) {
    relationsPanel.classList.remove('active');
    return;
  }

  const periphNames = Object.keys(chipData.peripherals);
  const deps = chipData.config_relations.peripheral_dependencies || [];
  const relatedDeps = deps.filter(d =>
    periphMatch(d.from_peripheral, periphName, periphNames) ||
    periphMatch(d.to_peripheral, periphName, periphNames)
  );

  const interactions = chipData.config_relations.register_interactions || [];
  const relatedInteractions = interactions.filter(i => {
    const tp = periphOfRegPath(i.trigger_register);
    const ap = periphOfRegPath(i.affected_register);
    return periphMatch(tp, periphName, periphNames) || periphMatch(ap, periphName, periphNames);
  });

  if (relatedDeps.length === 0 && relatedInteractions.length === 0) {
    relationsPanel.classList.remove('active');
    return;
  }

  relationsPanel.classList.add('active');

  let html = '';

  if (relatedDeps.length > 0) {
    html += '<div style="font-size:11px;color:var(--text-faint);margin-bottom:4px;">外设依赖</div>';
    relatedDeps.forEach(d => {
      const isSource = periphMatch(d.from_peripheral, periphName, periphNames);
      const target = isSource ? d.to_peripheral : d.from_peripheral;
      const arrow = isSource ? '→' : '←';
      html += `<div class="relation-item">
        <span class="relation-arrow">${arrow}</span>
        <span class="relation-target">${target}</span>
        <span class="relation-type">${d.type}</span>
      </div>`;
    });
  }

  if (relatedInteractions.length > 0) {
    html += '<div style="font-size:11px;color:var(--text-faint);margin:8px 0 4px;">寄存器联动</div>';
    relatedInteractions.forEach(i => {
      const tp = periphOfRegPath(i.trigger_register);
      const isTrigger = periphMatch(tp, periphName, periphNames);
      const arrow = isTrigger ? '→' : '←';
      const target = isTrigger ? i.affected_register : i.trigger_register;
      const action = i.trigger_action || '';
      html += `<div class="relation-item" style="flex-direction:column;align-items:flex-start;gap:2px;">
        <div style="display:flex;align-items:center;gap:8px;width:100%;">
          <span class="relation-arrow">${arrow}</span>
          <span class="relation-target" style="font-family:Consolas,monospace;font-size:11px;">${target}</span>
          <span class="relation-type">${action}</span>
        </div>
        <div style="font-size:11px;color:var(--text-muted);padding-left:22px;">${i.effect || ''}</div>
      </div>`;
    });
  }

  container.innerHTML = html;
}

function updatePeriphCardsHighlight() {
  if (currentView !== 'address') return;
  selectPeriphCard(selectedPeriphName || currentPeriph?.name);
}

// ========== 地址表过滤 ==========
function applyAddressFilter() {
  const activeBtn = document.querySelector('.filter-btn.active');
  const filter = activeBtn ? activeBtn.dataset.filter : 'all';

  const cards = document.querySelectorAll('.addr-card');
  cards.forEach(card => {
    const periph = card.dataset.periph;
    let show = true;
    if (filter === 'highlighted') {
      const isPeriphHighlight = periph === selectedPeriphName || highlightedPeriphNames.includes(periph);
      const isRegHighlight = card.classList.contains('reg-highlight');
      show = isPeriphHighlight || isRegHighlight;
    }
    if (filter === 'selected' && periph !== selectedPeriphName) {
      show = false;
    }
    card.style.display = show ? '' : 'none';
  });
}

document.querySelectorAll('.filter-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    applyAddressFilter();
  });
});

document.querySelectorAll('.sort-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.sort-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    addressSortMode = btn.dataset.sort;

    // 清除高亮状态，避免排序后旧高亮残留
    selectedPeriphName = null;
    highlightedPeriphNames = [];
    highlightedRegisters = [];
    currentReg = null;
    currentRegValue = 0;

    // 重置过滤器为"全部"
    document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
    document.querySelector('.filter-btn[data-filter="all"]').classList.add('active');

    // 清除外设树选中
    document.querySelectorAll('.periph-item').forEach(i => i.classList.remove('active'));

    renderAddressTable();
    renderPeriphCards();
    if (currentView === 'address') {
      renderRelations();
    }
  });
});

// ========== 视图3: 引脚视图 ==========

function renderPinView() {
  const titleEl = document.getElementById('pinSvgTitle');
  const wrapEl = document.getElementById('pinSvgWrap');
  const legendEl = document.getElementById('pinLegend');

  if (!pinData || !pinData.pins || pinData.pins.length === 0) {
    titleEl.textContent = '无引脚数据';
    wrapEl.innerHTML = '<div class="pin-detail-empty">当前芯片没有引脚数据<br><br>引脚数据需要从<strong>数据手册（DS）</strong>提取<br>请在上传对话框选择"📐 数据手册 DS"标签上传 PDF</div>';
    legendEl.innerHTML = '';
    return;
  }

  const chipName = (chipData.chip && chipData.chip.name) || '芯片';
  // 显示数据来源标识（DS 提取的引脚数据带 all_packages 字段）
  const sourceTag = pinData.all_packages ? ' [DS]' : '';
  titleEl.textContent = chipName + ' — ' + pinData.package_type + ' (' + pinData.pin_count + ' 引脚)' + sourceTag;

  // 渲染图例
  const usedTypes = new Set(pinData.pins.map(p => p.type));
  let legendHtml = '';
  Object.keys(PIN_TYPE_LABELS).forEach(t => {
    if (usedTypes.has(t)) {
      legendHtml += `<div class="pin-legend-item">
        <div class="pin-legend-dot" style="background:${PIN_TYPE_COLORS[t]};"></div>
        ${PIN_TYPE_LABELS[t]}
      </div>`;
    }
  });
  legendEl.innerHTML = legendHtml;

  // 渲染 SVG
  wrapEl.innerHTML = renderPinSVG(pinData);

  // 绑定点击事件
  wrapEl.querySelectorAll('.pin-svg-pin').forEach(el => {
    el.addEventListener('click', () => selectPin(parseInt(el.dataset.num)));
  });
}

function renderPinSVG(pkg) {
  const pins = pkg.pins;
  const pinCount = pkg.pin_count;
  const pinsPerSide = pinCount / 4;

  // SVG 尺寸
  const bodyX = 120, bodyY = 120, bodyW = 280, bodyH = 280;
  const spacing = bodyW / pinsPerSide;
  const pinLen = 18;   // 引脚伸出长度
  const pinThick = 13;  // 引脚厚度
  const svgSize = 520;

  let svg = `<svg width="${svgSize}" height="${svgSize}" viewBox="0 0 ${svgSize} ${svgSize}" xmlns="http://www.w3.org/2000/svg">`;

  // 定义渐变
  svg += `<defs>
    <linearGradient id="chipBodyGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" style="stop-color:var(--bg-elevated);stop-opacity:1"/>
      <stop offset="100%" style="stop-color:var(--bg-tertiary);stop-opacity:1"/>
    </linearGradient>
  </defs>`;

  // 绘制引脚
  pins.forEach(pin => {
    const num = pin.number;
    const color = PIN_TYPE_COLORS[pin.type] || '#667eea';
    let x, y, w, h, lx, ly, la, nx, ny, na;
    const idx = num - 1;  // 0-based

    if (num <= pinsPerSide) {
      // 左侧 (1..N/4), 上到下
      const cy = bodyY + spacing * (idx + 0.5);
      x = bodyX - pinLen; y = cy - pinThick / 2; w = pinLen; h = pinThick;
      lx = bodyX - pinLen - 3; ly = cy + 3; la = 'end';
      nx = bodyX + 4; ny = cy + 3; na = 'start';
    } else if (num <= pinsPerSide * 2) {
      // 底部 (N/4+1..N/2), 左到右
      const cx = bodyX + spacing * (idx - pinsPerSide + 0.5);
      x = cx - pinThick / 2; y = bodyY + bodyH; w = pinThick; h = pinLen;
      lx = cx; ly = bodyY + bodyH + pinLen + 11; la = 'middle';
      nx = cx; ny = bodyY + bodyH - 5; na = 'middle';
    } else if (num <= pinsPerSide * 3) {
      // 右侧 (N/2+1..3N/4), 下到上
      const cy = bodyY + bodyH - spacing * (idx - pinsPerSide * 2 + 0.5);
      x = bodyX + bodyW; y = cy - pinThick / 2; w = pinLen; h = pinThick;
      lx = bodyX + bodyW + pinLen + 3; ly = cy + 3; la = 'start';
      nx = bodyX + bodyW - 4; ny = cy + 3; na = 'end';
    } else {
      // 顶部 (3N/4+1..N), 右到左
      const cx = bodyX + bodyW - spacing * (idx - pinsPerSide * 3 + 0.5);
      x = cx - pinThick / 2; y = bodyY - pinLen; w = pinThick; h = pinLen;
      lx = cx; ly = bodyY - pinLen - 5; la = 'middle';
      nx = cx; ny = bodyY + 12; na = 'middle';
    }

    svg += `<g class="pin-svg-pin" data-num="${num}" data-type="${pin.type}" data-name="${pin.name}" data-port="${pin.port || ''}">
      <rect x="${x}" y="${y}" width="${w}" height="${h}" rx="2" fill="${color}" stroke="${color}88"/>
      <text class="pin-svg-label" x="${lx}" y="${ly}" text-anchor="${la}" fill="var(--text-secondary)">${pin.name}</text>
      <text class="pin-svg-num" x="${nx}" y="${ny}" text-anchor="${na}">${num}</text>
    </g>`;
  });

  // 绘制芯片主体
  svg += `<rect x="${bodyX}" y="${bodyY}" width="${bodyW}" height="${bodyH}" rx="8"
    fill="url(#chipBodyGrad)" stroke="var(--border-color)" stroke-width="2"/>`;

  // 芯片内部标识
  const chipName = (chipData.chip && chipData.chip.name) || 'MCU';
  svg += `<text x="${bodyX + bodyW/2}" y="${bodyY + bodyH/2 - 8}" text-anchor="middle"
    fill="var(--text-secondary)" font-size="18" font-weight="700" font-family="Consolas,monospace">${chipName}</text>`;
  svg += `<text x="${bodyX + bodyW/2}" y="${bodyY + bodyH/2 + 14}" text-anchor="middle"
    fill="var(--text-muted)" font-size="12" font-family="Consolas,monospace">${pkg.package_type}</text>`;

  // pin1 标记圆点
  svg += `<circle cx="${bodyX + 14}" cy="${bodyY + 14}" r="4" fill="var(--text-dim)"/>`;

  svg += '</svg>';
  return svg;
}

function selectPin(pinNum) {
  selectedPinNum = pinNum;
  const pin = pinData.pins.find(p => p.number === pinNum);
  if (!pin) return;

  // 高亮选中的引脚
  document.querySelectorAll('.pin-svg-pin').forEach(el => {
    el.classList.remove('active');
    if (parseInt(el.dataset.num) === pinNum) {
      el.querySelector('rect').setAttribute('stroke', 'var(--accent)');
      el.querySelector('rect').setAttribute('stroke-width', '3');
    } else {
      el.querySelector('rect').setAttribute('stroke', el.querySelector('rect').getAttribute('fill') + '88');
      el.querySelector('rect').setAttribute('stroke-width', '1');
    }
  });

  renderPinDetail(pin);
}

function renderPinDetail(pin) {
  const headerEl = document.getElementById('pinDetailHeader');
  const bodyEl = document.getElementById('pinDetailBody');

  const typeLabel = PIN_TYPE_LABELS[pin.type] || pin.type;
  const typeColor = PIN_TYPE_COLORS[pin.type] || '#667eea';

  headerEl.innerHTML = `
    <div class="pin-detail-name">${pin.name}</div>
    <span class="pin-detail-type" style="background:${typeColor};color:white;">${typeLabel}</span>
    ${pin.port ? `<span class="pin-detail-type" style="background:var(--bg-tertiary);color:var(--text-secondary);margin-left:4px;">${pin.port}</span>` : ''}
    <div class="pin-detail-desc">${pin.description || '无描述'}</div>
    <div style="font-size:11px;color:var(--text-faint);margin-top:6px;">引脚编号 #${pin.number}</div>
  `;

  if (!pin.functions || pin.functions.length === 0) {
    bodyEl.innerHTML = '<div class="pin-detail-empty">无复用功能信息</div>';
    return;
  }

  let html = '<div style="font-size:12px;font-weight:600;color:var(--text-dim);margin-bottom:8px;">复用功能 (' + pin.functions.length + ')</div>';
  html += '<div class="pin-func-list">';
  pin.functions.forEach((fn, idx) => {
    const periph = fn.peripheral || '';
    html += `<div class="pin-func-item ${idx === 0 ? 'active' : ''}" data-periph="${periph}">
      <div class="pin-func-name">${fn.name}</div>
      ${periph ? `<div class="pin-func-periph">${periph}</div>` : ''}
      ${fn.description ? `<div class="pin-func-desc">${fn.description}</div>` : ''}
    </div>`;
  });
  html += '</div>';

  bodyEl.innerHTML = html;

  // 点击复用功能时跳转到对应外设
  bodyEl.querySelectorAll('.pin-func-item').forEach(item => {
    item.addEventListener('click', () => {
      const periph = item.dataset.periph;
      if (!periph) return;
      // 尝试匹配外设
      const periphNames = Object.keys(chipData.peripherals);
      const matched = periphNames.find(pn => periphMatch(periph, pn, periphNames));
      if (matched) {
        // 切换到外设树视图并选中
        currentView = 'peripheral';
        document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
        document.querySelector('.nav-btn[data-view="peripheral"]').classList.add('active');
        document.getElementById('viewPeripheral').style.display = 'flex';
        document.getElementById('viewAddress').style.display = 'none';
        document.getElementById('viewPin').style.display = 'none';
        document.getElementById('viewChat').style.display = 'none';
        selectPeripheral(matched);
      }
    });
  });
}

// 根据当前选中的外设高亮引脚
function highlightPinsByPeripheral() {
  if (!pinData) return;
  const pins = pinData.pins;
  const periphNames = Object.keys(chipData.peripherals || {});

  pins.forEach(pin => {
    const el = document.querySelector(`.pin-svg-pin[data-num="${pin.number}"]`);
    if (!el) return;

    if (!selectedPeriphName) {
      el.classList.remove('dim');
      return;
    }

    let isMatch = false;
    // 检查引脚的 port 是否匹配外设
    if (pin.port && periphMatch(pin.port, selectedPeriphName, periphNames)) {
      isMatch = true;
    }
    // 检查复用功能中的 peripheral 是否匹配
    if (!isMatch && pin.functions) {
      pin.functions.forEach(fn => {
        if (fn.peripheral && periphMatch(fn.peripheral, selectedPeriphName, periphNames)) {
          isMatch = true;
        }
      });
    }
    // 检查关联外设
    if (!isMatch && highlightedPeriphNames) {
      if (pin.port) {
        highlightedPeriphNames.forEach(hp => {
          if (periphMatch(pin.port, hp, periphNames)) isMatch = true;
        });
      }
      if (pin.functions) {
        pin.functions.forEach(fn => {
          if (fn.peripheral) {
            highlightedPeriphNames.forEach(hp => {
              if (periphMatch(fn.peripheral, hp, periphNames)) isMatch = true;
            });
          }
        });
      }
    }

    el.classList.toggle('dim', !isMatch);
  });
}

// ========== AI助手 ==========

function initAIHelper() {
  const toggleBtn = document.getElementById('aiToggle');
  const body = document.getElementById('aiPanelBody');
  const searchBtn = document.getElementById('aiSearchBtn');
  const searchInput = document.getElementById('aiSearchInput');
  const pdfSelector = document.getElementById('aiPdfSelector');

  toggleBtn.addEventListener('click', () => {
    body.classList.toggle('collapsed');
    toggleBtn.textContent = body.classList.contains('collapsed') ? '▶' : '▼';
  });

  searchBtn.addEventListener('click', () => {
    searchPDF();
  });

  searchInput.addEventListener('keypress', (e) => {
    if (e.key === 'Enter') searchPDF();
  });

  loadPDFFiles();
}

function loadPDFFiles() {
  const selector = document.getElementById('aiPdfSelector');
  selector.innerHTML = '<option value="">选择数据手册</option>';
  fetchApiJson('/api/pdf_list')
    .then(data => {
      if (!data.files || data.files.length === 0) {
        const opt = document.createElement('option');
        opt.value = '';
        opt.textContent = '暂无PDF，请先上传数据手册';
        selector.appendChild(opt);
        return;
      }
      data.files.forEach(f => {
        const opt = document.createElement('option');
        opt.value = f.filename;
        opt.textContent = f.name;
        selector.appendChild(opt);
      });
    })
    .catch(() => {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = 'PDF列表加载失败，请先上传数据手册';
      selector.appendChild(opt);
    });
}

function searchPDF() {
  const query = document.getElementById('aiSearchInput').value.trim();
  const pdfPath = document.getElementById('aiPdfSelector').value;
  const resultsEl = document.getElementById('aiResults');

  if (!query || !pdfPath) {
    resultsEl.innerHTML = '<div class="ai-empty">请输入搜索关键词并选择数据手册</div>';
    return;
  }

  resultsEl.innerHTML = '<div class="ai-loading">🔍 正在搜索数据手册...</div>';

  fetchApiJson(`${API_BASE}/api/search_pdf`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pdf_path: pdfPath, query: query })
  })
  .then(data => {
    if (data.results.length === 0) {
      resultsEl.innerHTML = '<div class="ai-empty">未找到相关章节</div>';
      return;
    }

    let html = '';
    data.results.forEach((r, idx) => {
      const indent = '&nbsp;&nbsp;'.repeat(r.level - 1);
      const pageInfo = r.page_start === r.page_end
        ? `第 ${r.page_start} 页`
        : `第 ${r.page_start}-${r.page_end} 页`;
      html += `<div class="ai-result-item" onclick="showChapterDetail('${pdfPath}', ${r.page_start}, ${r.page_end})">
        <div class="ai-result-title">${indent}${r.title}</div>
        <div class="ai-result-meta">
          <span class="ai-result-page">📄 ${pageInfo}</span>
          ${r.parent_title ? `<span>${r.parent_title}</span>` : ''}
        </div>
      </div>`;
    });
    resultsEl.innerHTML = html;
  })
  .catch(err => {
    resultsEl.innerHTML = `<div class="ai-empty">❌ ${err.message}<br>请确保后端服务已启动: python backend/api_server.py</div>`;
  });
}

function showChapterDetail(pdfPath, pageStart, pageEnd) {
  const resultsEl = document.getElementById('aiResults');
  resultsEl.innerHTML = '<div class="ai-loading">📖 正在加载章节内容...</div>';

  fetchApiJson(`${API_BASE}/api/chapter_content`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pdf_path: pdfPath, page_start: pageStart, page_end: pageEnd })
  })
  .then(data => {
    let html = `<div style="font-size:11px;color:var(--text-faint);margin-bottom:10px;">
      章节内容 (第 ${pageStart}-${pageEnd} 页)
    </div>`;

    if (data.text_blocks && data.text_blocks.length > 0) {
      html += '<div style="font-size:11px;line-height:1.6;color:var(--text-secondary);">';
      data.text_blocks.forEach(b => {
        const weight = b.is_bold ? 'font-weight:600;' : '';
        const size = b.font_size > 12 ? 'font-size:12px;' : '';
        html += `<p style="${weight}${size}margin:2px 0;">${escapeHtml(b.text)}</p>`;
      });
      html += '</div>';
    }

    if (data.tables && data.tables.length > 0) {
      data.tables.forEach(tbl => {
        html += `<div style="margin-top:10px;border-top:1px solid var(--border-color);padding-top:10px;">
          <div style="font-size:10px;color:var(--text-faint);margin-bottom:4px;">表格 (第 ${tbl.page} 页)</div>
          <pre style="font-size:9px;color:var(--text-secondary);white-space:pre-wrap;word-break:break-all;">${escapeHtml(tbl.markdown)}</pre>
        </div>`;
      });
    }

    html += `<div style="margin-top:10px;"><button onclick="searchPDF()" style="font-size:10px;padding:4px 8px;border:1px solid var(--border-color);border-radius:4px;background:var(--bg-tertiary);color:var(--text-secondary);cursor:pointer;">← 返回搜索结果</button></div>`;

    resultsEl.innerHTML = html;
  })
  .catch(err => {
    resultsEl.innerHTML = `<div class="ai-empty">❌ 加载失败: ${err.message}</div>`;
  });
}

function escapeHtml(text) {
  const div = document.createElement('div');
  div.textContent = text;
  return div.innerHTML;
}

// 对 Markdown 渲染结果做白名单清洗，避免模型输出或资料内容注入可执行 HTML。
function sanitizeRenderedHtml(html) {
  const template = document.createElement('template');
  template.innerHTML = html;
  const allowedTags = new Set([
    'P', 'BR', 'STRONG', 'EM', 'DEL', 'CODE', 'PRE', 'BLOCKQUOTE',
    'UL', 'OL', 'LI', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6',
    'TABLE', 'THEAD', 'TBODY', 'TR', 'TH', 'TD', 'A', 'HR'
  ]);
  const dangerousTags = new Set(['SCRIPT', 'STYLE', 'IFRAME', 'OBJECT', 'EMBED', 'SVG', 'MATH']);

  Array.from(template.content.querySelectorAll('*')).forEach(el => {
    if (!allowedTags.has(el.tagName)) {
      if (dangerousTags.has(el.tagName)) {
        el.remove();
      } else {
        el.replaceWith(document.createTextNode(el.textContent || ''));
      }
      return;
    }

    Array.from(el.attributes).forEach(attr => {
      const name = attr.name.toLowerCase();
      const allowed = (el.tagName === 'A' && ['href', 'title'].includes(name))
        || (el.tagName === 'CODE' && name === 'class');
      if (!allowed) el.removeAttribute(attr.name);
    });

    if (el.tagName === 'A') {
      const href = el.getAttribute('href') || '';
      if (!/^(https?:|mailto:|#)/i.test(href)) el.removeAttribute('href');
      el.setAttribute('rel', 'noopener noreferrer');
      el.setAttribute('target', '_blank');
    }
  });
  return template.innerHTML;
}

function bindAnswerPageLinks(root) {
  root.querySelectorAll('.page-link[data-page]').forEach(link => {
    link.addEventListener('click', () => scrollChatPdfToPage(Number(link.dataset.page)));
  });
}

// ========== AI对话 + PDF查看器 ==========

// 设置 pdf.js worker
if (typeof pdfjsLib !== 'undefined') {
  // V6.4.1: 使用本地 worker 文件（/frontend/vendor/pdf.worker.min.js），避免 CDN/代理问题
  pdfjsLib.GlobalWorkerOptions.workerSrc = '/frontend/vendor/pdf.worker.min.js';
}

// PDF查看器状态
let _pdfViewerDoc = null;
let _pdfViewerFilename = null;
let _pdfViewerPage = 1;
let _pdfViewerTotal = 0;
let _pdfViewerRendering = false;
let _pdfViewerPendingPage = null;

// 初始化AI对话
function initChat() {
  const input = document.getElementById('chatInput');
  const sendBtn = document.getElementById('chatSendBtn');
  const clearBtn = document.getElementById('chatClearBtn');

  sendBtn.addEventListener('click', sendChatMessage);

  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      sendChatMessage();
    }
  });

  // 自动调整输入框高度
  input.addEventListener('input', () => {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 120) + 'px';
  });

  clearBtn.addEventListener('click', () => {
    const messagesEl = document.getElementById('chatMessages');
    messagesEl.innerHTML = '<div class="chat-empty" id="chatEmpty"><div class="chat-empty-icon">🤖</div><div>向 AI 助手提问关于芯片数据手册的问题</div><div style="font-size:12px;margin-top:8px;color:var(--text-dim);">例如：GPIOA 的基地址是多少？如何配置 USART1？</div></div>';
  });

  loadChatPdfList();

  // 左侧 PDF 面板：选择器变化时加载 PDF
  const chatPdfSelector = document.getElementById('chatPdfSelector');
  if (chatPdfSelector) {
    chatPdfSelector.addEventListener('change', (e) => {
      loadChatPdf(e.target.value);
    });
  }

  // 左侧 PDF 面板滚动时触发懒渲染（IntersectionObserver 的备份机制）
  const chatPdfBody = document.getElementById('chatPdfBody');
  if (chatPdfBody) {
    let _chatPdfScrollTimer = null;
    chatPdfBody.addEventListener('scroll', () => {
      if (_chatPdfScrollTimer) clearTimeout(_chatPdfScrollTimer);
      _chatPdfScrollTimer = setTimeout(() => triggerChatPdfRender(), 150);
    });
  }

  // PDF查看器事件
  document.getElementById('pdfViewerClose').addEventListener('click', closePdfViewer);
  document.getElementById('pdfViewerOverlay').addEventListener('click', (e) => {
    if (e.target.id === 'pdfViewerOverlay') closePdfViewer();
  });
  document.getElementById('pdfPrevBtn').addEventListener('click', () => {
    if (_pdfViewerPage > 1) renderPdfPage(_pdfViewerPage - 1);
  });
  document.getElementById('pdfNextBtn').addEventListener('click', () => {
    if (_pdfViewerPage < _pdfViewerTotal) renderPdfPage(_pdfViewerPage + 1);
  });
  document.getElementById('pdfPageInput').addEventListener('change', (e) => {
    const p = parseInt(e.target.value);
    if (p >= 1 && p <= _pdfViewerTotal) renderPdfPage(p);
    else e.target.value = _pdfViewerPage;
  });
  document.addEventListener('keydown', (e) => {
    const overlay = document.getElementById('pdfViewerOverlay');
    if (!overlay.classList.contains('show')) return;
    if (e.key === 'Escape') closePdfViewer();
  });
}

// 加载PDF文件列表（V6：按当前选中芯片过滤，无选中则显示全部）
// V6.4.1: 加请求去重，避免短时间内多次调用导致 PDF 重复加载
let _loadChatPdfListToken = 0;
let _lastLoadedChipAndPdf = '';

function loadChatPdfList(autoLoadFirst) {
  const selector = document.getElementById('chatPdfSelector');
  if (!selector) return;

  // V6: 获取当前选中的芯片名（用于联动过滤）
  const chipSelector = document.getElementById('chipSelector');
  const _selOpt = chipSelector && chipSelector.options[chipSelector.selectedIndex];
  const currentChip = (_selOpt && _selOpt.dataset.chipName) || '';

  // V6.4.1: 请求令牌去重——并发多次调用只保留最后一次
  const myToken = ++_loadChatPdfListToken;

  fetchApiJson('/api/pdf_list')
    .then(data => {
      // 过期请求直接丢弃
      if (myToken !== _loadChatPdfListToken) return;

      selector.innerHTML = '';
      if (!data.files || data.files.length === 0) {
        const opt = document.createElement('option');
        opt.value = '';
        opt.textContent = '暂无PDF文件';
        selector.appendChild(opt);
        return;
      }

      // V6: 按当前芯片过滤 PDF 列表
      const filtered = currentChip
        ? data.files.filter(f => f.chip_name === currentChip)
        : data.files;

      // 如果当前芯片没有 PDF，显示提示
      if (filtered.length === 0) {
        const opt = document.createElement('option');
        opt.value = '';
        opt.textContent = currentChip ? `${currentChip} 暂无 PDF` : '暂无PDF文件';
        selector.appendChild(opt);
        // 清空左侧 PDF 面板
        loadChatPdf('');
        _lastLoadedChipAndPdf = currentChip + '|';
        return;
      }

      filtered.forEach(f => {
        const opt = document.createElement('option');
        opt.value = f.filename;
        opt.textContent = f.name;
        // V6: 存储 chip_name 和 file_key 供后续使用
        opt.dataset.chipName = f.chip_name || '';
        opt.dataset.fileKey = f.file_key || '';
        opt.dataset.type = f.type || '';
        selector.appendChild(opt);
      });

      // V6.4.1: autoLoadFirst=true 时才自动加载，且相同芯片+PDF 不重复加载
      const firstFile = filtered[0].filename;
      const cacheKey = currentChip + '|' + firstFile;
      if (autoLoadFirst !== false && filtered.length > 0 && firstFile) {
        if (_lastLoadedChipAndPdf !== cacheKey) {
          _lastLoadedChipAndPdf = cacheKey;
          // 用 setTimeout 隔离，避免 loadChatPdf 的异常影响 .catch 链
          setTimeout(() => loadChatPdf(firstFile), 0);
        }
        // 选择器选中第一个
        selector.value = firstFile;
      }
    })
    .catch((err) => {
      if (myToken !== _loadChatPdfListToken) return;
      console.error('[ChatPDF] PDF列表加载失败:', err);
      selector.innerHTML = '';
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = 'PDF列表加载失败';
      selector.appendChild(opt);
    });
}

// 发送聊天消息（SSE流式）
async function sendChatMessage() {
  const input = document.getElementById('chatInput');
  const message = input.value.trim();
  if (!message) return;

  const pdfSelector = document.getElementById('chatPdfSelector');
  const pdfName = pdfSelector.value;
  const chipSelector = document.getElementById('chipSelector');
  // V6: 优先用 dataset.chipName（干净型号），回退到 textContent 清洗
  const _selOpt = chipSelector.options[chipSelector.selectedIndex];
  const chipName = (_selOpt && _selOpt.dataset.chipName) ||
                   ((_selOpt && _selOpt.textContent) || '').replace(/\s*\[(PDF|SVD|DS)\]\s*$/i, '').replace(/\s*\(上传[^)]*\)\s*$/, '').trim();

  input.value = '';
  input.style.height = 'auto';

  // 隐藏空状态
  const emptyEl = document.getElementById('chatEmpty');
  if (emptyEl) emptyEl.style.display = 'none';

  // 添加用户消息
  const userMsg = document.createElement('div');
  userMsg.className = 'chat-msg user';
  userMsg.innerHTML = `<div class="chat-bubble">${escapeHtml(message)}</div>`;
  document.getElementById('chatMessages').appendChild(userMsg);

  // 创建助手消息占位
  const assistantState = createAssistantMessage();
  const messagesEl = document.getElementById('chatMessages');
  messagesEl.appendChild(assistantState.el);
  messagesEl.scrollTop = messagesEl.scrollHeight;

  // 禁用发送按钮
  const sendBtn = document.getElementById('chatSendBtn');
  sendBtn.disabled = true;

  try {
    const response = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        message: message,
        chip_name: chipName,
        pdf_name: pdfName
      })
    });

    if (!response.ok) {
      throw new Error('请求失败: ' + response.status);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop();

      for (const line of lines) {
        const trimmed = line.trim();
        if (trimmed.startsWith('data: ')) {
          try {
            const data = JSON.parse(trimmed.slice(6));
            handleChatEvent(data, assistantState);
          } catch (e) { /* 忽略解析错误 */ }
        }
      }
    }

    // 处理剩余buffer
    const trimmed = buffer.trim();
    if (trimmed.startsWith('data: ')) {
      try {
        const data = JSON.parse(trimmed.slice(6));
        handleChatEvent(data, assistantState);
      } catch (e) { /* 忽略 */ }
    }
  } catch (err) {
    assistantState.showError(err.message);
  } finally {
    sendBtn.disabled = false;
    assistantState.finalize();
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }
}

// 创建助手消息元素（含状态管理）
function createAssistantMessage() {
  const el = document.createElement('div');
  el.className = 'chat-msg assistant';

  // 加载气泡
  const bubble = document.createElement('div');
  bubble.className = 'chat-bubble';
  bubble.innerHTML = '<span class="chat-loading-dots"><span></span><span></span><span></span></span>';
  el.appendChild(bubble);

  // 思考过程区（默认隐藏）
  const thinking = document.createElement('div');
  thinking.className = 'chat-thinking';
  thinking.style.display = 'none';
  thinking.innerHTML = `
    <div class="chat-thinking-header">
      <span class="chat-thinking-toggle">▶</span>
      <span>🧠 思考过程</span>
    </div>
    <div class="chat-thinking-body"></div>
  `;
  el.appendChild(thinking);

  // 思考区折叠/展开
  thinking.querySelector('.chat-thinking-header').addEventListener('click', () => {
    thinking.classList.toggle('expanded');
  });

  // 任务分解区（默认隐藏）
  const decompose = document.createElement('div');
  decompose.className = 'chat-decompose';
  decompose.style.display = 'none';
  el.appendChild(decompose);

  // 专家调用区（默认隐藏）
  const specialistArea = document.createElement('div');
  specialistArea.className = 'chat-specialist-area';
  specialistArea.style.display = 'none';
  el.appendChild(specialistArea);

  // 答案区（默认隐藏）
  const answer = document.createElement('div');
  answer.className = 'chat-answer';
  answer.style.display = 'none';
  el.appendChild(answer);

  // 验证结果区（默认隐藏）
  const verification = document.createElement('div');
  verification.className = 'chat-verification';
  verification.style.display = 'none';
  el.appendChild(verification);

  // 证据支持度区（默认隐藏）
  const confidence = document.createElement('div');
  confidence.className = 'chat-confidence';
  confidence.style.display = 'none';
  el.appendChild(confidence);

  // 来源引用区（默认隐藏）
  const sources = document.createElement('div');
  sources.className = 'chat-sources';
  sources.style.display = 'none';
  el.appendChild(sources);

  const state = {
    el: el,
    bubble: bubble,
    thinking: thinking,
    thinkingBody: thinking.querySelector('.chat-thinking-body'),
    decompose: decompose,
    specialistArea: specialistArea,
    answer: answer,
    verification: verification,
    confidence: confidence,
    sources: sources,
    answerText: '',
    hasAnswer: false,
    thinkingSteps: 0,
    _finalized: false,
    _streamFinalized: false,

    addThinking(label, content) {
      this.thinking.style.display = 'block';
      const step = document.createElement('div');
      step.className = 'chat-thinking-step';
      step.innerHTML = `<div class="chat-thinking-step-label">${escapeHtml(label)}</div><div>${escapeHtml(content)}</div>`;
      this.thinkingBody.appendChild(step);
      this.thinkingSteps++;
      this.thinkingBody.scrollTop = this.thinkingBody.scrollHeight;
    },

    appendAnswer(text) {
      if (!this.hasAnswer) {
        this.hasAnswer = true;
        this.bubble.style.display = 'none';
        this.answer.style.display = 'block';
      }
      this.answerText += text;
      // V6.4.1: 流式过程中用单个 div + textContent 追加纯文本
      // 避免每个 token 都 marked.parse 重建整个 DOM 导致白屏闪烁
      // 最终的 answer 事件会调用 refreshAnswer() 做一次完整 MD 渲染
      if (!this._streamFinalized) {
        if (!this._streamEl) {
          this._streamEl = document.createElement('div');
          this._streamEl.style.whiteSpace = 'pre-wrap';
          this._streamEl.style.wordBreak = 'break-word';
          this._streamEl.style.lineHeight = '1.75';
          this.answer.innerHTML = '';
          this.answer.appendChild(this._streamEl);
        }
        this._streamEl.textContent += text;
        const messagesEl = document.getElementById('chatMessages');
        messagesEl.scrollTop = messagesEl.scrollHeight;
      }
    },

    refreshAnswer() {
      // V6.4: 流式结束后做最终重渲染，确保跨 chunk 的 MD 结构（表格/代码块）完整解析
      // V6.4.1: 标记流式结束，避免后续 appendAnswer 再追加 span
      this._streamFinalized = true;
      if (this.answerText) {
        this.answer.innerHTML = renderAnswerText(this.answerText);
        bindAnswerPageLinks(this.answer);
      }
    },

    showDecompose(tasks) {
      this.decompose.style.display = 'block';
      let html = '<div class="chat-decompose-title">🔍 任务分解</div>';
      html += '<div class="chat-decompose-tasks">';
      tasks.forEach(t => {
        html += `<div class="chat-decompose-task">
          <span class="chat-decompose-agent ${t.agent}">${t.agent.toUpperCase()}</span>
          <span class="chat-decompose-query">${escapeHtml(t.query)}</span>
          ${t.reason ? `<span class="chat-decompose-reason">${escapeHtml(t.reason)}</span>` : ''}
        </div>`;
      });
      html += '</div>';
      this.decompose.innerHTML = html;
    },

    addSpecialistCall(agent, query) {
      this.specialistArea.style.display = 'block';
      const callEl = document.createElement('div');
      callEl.className = 'chat-specialist-call';
      callEl.innerHTML = `<span class="agent-tag" style="color:${agent === 'pdf' ? '#fbbf24' : '#4ade80'}">${agent.toUpperCase()}</span>查询: <span class="query-text">${escapeHtml(query)}</span>`;
      this.specialistArea.appendChild(callEl);
    },

    addSpecialistResult(agent, query, topScore) {
      const resultEl = document.createElement('div');
      resultEl.className = 'chat-specialist-result';
      resultEl.innerHTML = `<span class="agent-tag" style="color:${agent === 'pdf' ? '#fbbf24' : '#4ade80'}">${agent.toUpperCase()}</span>返回: 相关度 <span class="score">${(topScore * 100).toFixed(0)}%</span>`;
      this.specialistArea.appendChild(resultEl);
    },

    showVerification(data) {
      this.verification.style.display = 'block';
      const levelText = { high: '高', medium: '中', low: '低' }[data.level] || '中';
      let html = `<div class="chat-verification-row">
        <span class="chat-verification-label">验证断言:</span>
        <span class="chat-verification-value verified">✓ ${data.verified_count}</span>
        <span class="chat-verification-value unverified">✗ ${data.unverified_count}</span>
      </div>`;
      html += `<div class="chat-verification-row">
        <span class="chat-verification-label">交叉验证:</span>
        <span class="chat-verification-value cross">${data.cross_verified ? '✓ 通过' : '✗ 未通过'}</span>
      </div>`;
      if (data.issues && data.issues.length > 0) {
        html += `<div class="chat-verification-issues">⚠️ ${data.issues.join('; ')}</div>`;
      }
      this.verification.innerHTML = html;
    },

    showConfidence(data) {
      this.confidence.style.display = 'flex';
      const levelText = { high: '高', medium: '中', low: '低' }[data.level] || '中';
      this.confidence.innerHTML = `
        <span class="chat-confidence-label" title="基于检索与断言核对的启发式评分，不代表正确概率">证据支持度</span>
        <div class="chat-confidence-bar">
          <div class="chat-confidence-fill ${data.level}" style="width: ${data.confidence * 100}%"></div>
        </div>
        <span class="chat-confidence-value">${(data.confidence * 100).toFixed(0)}%</span>
        <span class="chat-confidence-badge ${data.level}">${levelText}</span>
      `;
    },

    addSource(src) {
      this.sources.style.display = 'flex';
      const card = document.createElement('div');
      card.className = 'chat-source-card';
      if (src.title && src.page_start) {
        const ps = src.page_start;
        const pe = src.page_end || ps;
        const pdfName = src.pdf_name || getCurrentChatPdfName();
        const pageRange = (ps === pe) ? `第${ps}页` : `第${ps}-${pe}页`;
        // 跨页章节生成多个页码跳转点，方便读者快速定位
        const jumps = buildPageJumpPoints(ps, pe);
        let jumpsHtml = '';
        if (jumps.length > 1) {
          jumpsHtml = ' <span class="source-page-jumps">' +
            jumps.map(p => `<span class="source-page-jump" data-page="${p}">P${p}</span>`).join('') +
            '</span>';
        }
        card.innerHTML = `📄 <span class="chat-source-card-title">${escapeHtml(src.title || '未命名')}</span> · ${pageRange}${jumpsHtml}`;
        // 卡片整体点击跳首页（页码跳转点自行处理并阻止冒泡）
        card.addEventListener('click', (e) => {
          if (e.target.classList.contains('source-page-jump')) return;
          openPdfViewer(pdfName, ps);
        });
        // 每个页码跳转点独立点击
        card.querySelectorAll('.source-page-jump').forEach(el => {
          el.addEventListener('click', (e) => {
            e.stopPropagation();
            const p = parseInt(el.dataset.page, 10);
            if (p >= 1) openPdfViewer(pdfName, p);
          });
        });
      } else if (src.peripheral) {
        const label = src.peripheral + (src.register ? '/' + src.register : '');
        card.innerHTML = `📊 <span class="chat-source-card-title">${escapeHtml(label)}</span>`;
      } else {
        card.innerHTML = `📁 <span class="chat-source-card-title">${escapeHtml(src.type || '数据')}</span>`;
      }
      if (src.source_file) {
        const filename = document.createElement('div');
        filename.textContent = '来源：' + String(src.source_file).split(/[\\/]/).pop();
        card.appendChild(filename);
      }
      if (src.content) {
        const details = document.createElement('details');
        const summary = document.createElement('summary');
        summary.textContent = '查看检索原文';
        const original = document.createElement('pre');
        original.style.whiteSpace = 'pre-wrap';
        original.textContent = src.content;
        details.append(summary, original);
        details.addEventListener('click', event => event.stopPropagation());
        card.appendChild(details);
      }
      this.sources.appendChild(card);
    },

    showError(msg) {
      this.bubble.style.display = 'none';
      this.answer.style.display = 'block';
      this.answer.innerHTML = `<span style="color:var(--color-danger);">❌ ${escapeHtml(msg)}</span>`;
      this.hasAnswer = true;
    },

    finalize() {
      if (this._finalized) return;
      this._finalized = true;
      if (!this.hasAnswer) {
        this.bubble.style.display = 'none';
        this.answer.style.display = 'block';
        this.answer.innerHTML = '<span style="color:var(--text-muted);">（无返回内容）</span>';
      }
    }
  };

  return state;
}

// 处理SSE事件
function handleChatEvent(data, state) {
  switch (data.type) {
    case 'thinking':
      state.addThinking('思考', data.content || '');
      break;
    case 'tool_call':
      try {
        const tc = typeof data.content === 'string' ? JSON.parse(data.content) : data.content;
        state.addThinking('🔧 调用工具: ' + (tc.tool || ''), tc.input || '');
      } catch (e) {
        state.addThinking('🔧 调用工具', String(data.content || ''));
      }
      break;
    case 'tool_result':
      state.addThinking('📋 工具返回', data.content || '');
      break;
    case 'decompose':
      try {
        const tasks = typeof data.content === 'string' ? JSON.parse(data.content) : data.content;
        if (tasks.tasks && Array.isArray(tasks.tasks)) {
          state.showDecompose(tasks.tasks);
        }
      } catch (e) { /* 忽略 */ }
      break;
    case 'specialist_call':
      try {
        const call = typeof data.content === 'string' ? JSON.parse(data.content) : data.content;
        state.addSpecialistCall(call.agent || 'pdf', call.query || '');
      } catch (e) { /* 忽略 */ }
      break;
    case 'specialist_result':
      try {
        const result = typeof data.content === 'string' ? JSON.parse(data.content) : data.content;
        state.addSpecialistResult(result.agent || 'pdf', result.query || '', result.top_score || 0);
      } catch (e) { /* 忽略 */ }
      break;
    case 'verify':
      try {
        const verify = typeof data.content === 'string' ? JSON.parse(data.content) : data.content;
        state.showVerification(verify);
        state.showConfidence({ confidence: verify.confidence || 0, level: verify.level || 'medium' });
      } catch (e) { /* 忽略 */ }
      break;
    case 'answer_chunk':
      // V6.4: 流式 token——追加到答案区（每次都重渲染 MD，打字机效果）
      state.appendAnswer(data.content || '');
      break;
    case 'answer':
      // V6.4: 完整答案——若已流式输出则只做最终 MD 重渲染（避免重复），否则直接渲染
      if (state.hasAnswer) {
        // 已流式输出，做最终重渲染（确保 MD 完整解析，如表格/代码块跨 chunk）
        state.refreshAnswer();
      } else {
        state.appendAnswer(data.content || '');
      }
      break;
    case 'source':
      try {
        const src = typeof data.content === 'string' ? JSON.parse(data.content) : data.content;
        state.addSource(src);
      } catch (e) { /* 忽略 */ }
      break;
    case 'done':
      state.finalize();
      break;
  }
}

// 渲染答案文本（markdown 渲染 + 将 [第N页] [p.N] 转为可点击链接）
// V6.4: 配置 marked GFM 表格 + 自动链接 + 换行；流式过程中也安全
function renderAnswerText(text) {
  if (!text) return '';
  let html;
  try {
    if (typeof marked !== 'undefined' && marked.parse) {
      // 配置 marked：启用 GFM（表格/删除线/任务列表）+ 换行符转 <br>
      marked.setOptions({
        gfm: true,
        breaks: true,
        headerIds: false,    // 不给标题加 id（避免流式过程中 id 冲突）
        mangle: false,
      });
      html = marked.parse(text);
    } else {
      html = escapeHtml(text).replace(/\n/g, '<br>');
    }
  } catch (e) {
    html = escapeHtml(text).replace(/\n/g, '<br>');
  }
  html = sanitizeRenderedHtml(html);
  // 替换 [第N页] [p.N] [P.N] [第N-M页] 为可点击链接（在 marked 输出的 HTML 上操作）
  html = html.replace(/\[(?:第(\d+)(?:-(\d+))?页|[pP]\.(\d+))\]/g, (match, n1, n2, n3) => {
    const page = n1 || n3;
    return `<span class="page-link" data-page="${page}">${match}</span>`;
  });
  return html;
}

// 获取当前聊天选中的PDF名
function getCurrentChatPdfName() {
  const selector = document.getElementById('chatPdfSelector');
  return selector.value || '';
}

// ========== 左侧 PDF 连续滚动查看器（独立于弹窗查看器） ==========

// 左侧 PDF 面板状态
let _chatPdfDoc = null;
let _chatPdfFilename = null;
let _chatPdfTotalPages = 0;
let _chatPdfPageDivs = [];           // 每页的容器 div
let _chatPdfRenderedPages = new Set(); // 已渲染的页码集合
let _chatPdfIntersectionObserver = null;
let _chatPdfLoadToken = 0;           // 加载令牌，防止并发竞态
let _chatPdfLoading = false;         // 是否正在加载中
const _CHAT_PDF_RENDER_SCALE = 2.0;

// 加载 PDF 到左侧面板（连续滚动模式）
async function loadChatPdf(filename) {
  const bodyEl = document.getElementById('chatPdfBody');
  const titleEl = document.getElementById('chatPdfTitle');
  const pageInfoEl = document.getElementById('chatPdfPageInfo');

  // V6.4.2: 令牌机制——每次调用生成新令牌，异步操作完成后检查令牌是否有效
  // 防止并发调用导致 pageDivs 翻倍、渲染混乱
  const myToken = ++_chatPdfLoadToken;

  // V6.1 修复：同文件早退判断必须先于清理，否则切换芯片时若 PDF 列表首位相同
  // 会进入早退分支，但 observer 已断开、_chatPdfPageDivs 已清空，导致页面卡在"待渲染"
  if (filename && _chatPdfFilename === filename && _chatPdfDoc && !_chatPdfLoading) {
    return;
  }

  // 清理旧状态
  if (_chatPdfIntersectionObserver) {
    _chatPdfIntersectionObserver.disconnect();
    _chatPdfIntersectionObserver = null;
  }
  _chatPdfRenderedPages.clear();
  _chatPdfPageDivs = [];

  if (!filename) {
    _chatPdfDoc = null;
    _chatPdfFilename = null;
    _chatPdfTotalPages = 0;
    _chatPdfLoading = false;
    bodyEl.innerHTML = '<div class="chat-pdf-empty"><div class="chat-pdf-empty-icon">📄</div><div>选择上方数据手册后，PDF 将在此显示</div><div style="font-size:12px;margin-top:8px;color:var(--text-dim);">支持滚动浏览，点击 AI 回答中的页码可跳转</div></div>';
    titleEl.textContent = '未加载 PDF';
    pageInfoEl.textContent = '-';
    return;
  }

  _chatPdfLoading = true;
  titleEl.textContent = filename;
  pageInfoEl.textContent = '加载中...';
  bodyEl.innerHTML = '<div class="chat-pdf-empty"><div class="chat-pdf-empty-icon">⏳</div><div>正在加载 PDF...</div></div>';

  try {
    const res = await fetch('/api/pdf/' + encodeURIComponent(filename));
    // 令牌过期检查：如果在等待期间有新的加载请求，放弃本次结果
    if (myToken !== _chatPdfLoadToken) return;
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const arrayBuffer = await res.arrayBuffer();
    if (myToken !== _chatPdfLoadToken) return;
    _chatPdfDoc = await pdfjsLib.getDocument({ data: arrayBuffer }).promise;
    if (myToken !== _chatPdfLoadToken) return;
    _chatPdfFilename = filename;
    _chatPdfTotalPages = _chatPdfDoc.numPages;

    pageInfoEl.textContent = `共 ${_chatPdfTotalPages} 页`;

    // 创建所有页面的占位 div（懒渲染）
    bodyEl.innerHTML = '';
    _chatPdfPageDivs = [];
    for (let i = 1; i <= _chatPdfTotalPages; i++) {
      const pageDiv = document.createElement('div');
      pageDiv.className = 'chat-pdf-page';
      pageDiv.dataset.pageNum = i;

      const numLabel = document.createElement('div');
      numLabel.className = 'chat-pdf-page-num';
      numLabel.textContent = `第 ${i} 页`;
      pageDiv.appendChild(numLabel);

      const loadingEl = document.createElement('div');
      loadingEl.className = 'chat-pdf-page-loading';
      loadingEl.textContent = `第 ${i} 页 (待渲染)`;
      pageDiv.appendChild(loadingEl);

      const canvas = document.createElement('canvas');
      pageDiv.appendChild(canvas);

      bodyEl.appendChild(pageDiv);
      _chatPdfPageDivs.push(pageDiv);
    }

    // 设置 IntersectionObserver 懒渲染：页面进入视口附近时自动渲染
    _chatPdfIntersectionObserver = new IntersectionObserver((entries) => {
      entries.forEach(entry => {
        if (entry.isIntersecting) {
          const pageNum = parseInt(entry.target.dataset.pageNum, 10);
          if (!_chatPdfRenderedPages.has(pageNum)) {
            renderChatPdfPage(pageNum);
          }
        }
      });
    }, { root: bodyEl, rootMargin: '300px 0px' });

    _chatPdfPageDivs.forEach(div => _chatPdfIntersectionObserver.observe(div));

    // V6.2 修复：无论视图是否可见，都强制渲染前 3 页
    // 视图隐藏时 IntersectionObserver 不触发、triggerChatPdfRender 因 clientHeight===0 早退
    // 强制渲染前几页可保证用户切换到 AI 对话视图时立即看到内容
    const preRenderCount = Math.min(3, _chatPdfTotalPages);
    for (let i = 1; i <= preRenderCount; i++) {
      renderChatPdfPage(i);
    }

    // 如果视图当前可见，额外触发一次完整渲染（处理可见区域）
    const viewChat = document.getElementById('viewChat');
    if (viewChat && getComputedStyle(viewChat).display !== 'none') {
      setTimeout(() => triggerChatPdfRender(), 50);
    }

  } catch (err) {
    // 令牌过期则不更新 UI（新的加载已经在进行中或已完成）
    if (myToken !== _chatPdfLoadToken) return;
    bodyEl.innerHTML = `<div class="chat-pdf-empty"><div class="chat-pdf-empty-icon">❌</div><div>PDF 加载失败: ${escapeHtml(err.message)}</div></div>`;
    pageInfoEl.textContent = '-';
    _chatPdfDoc = null;
    _chatPdfFilename = null;
  } finally {
    // 只有当前令牌有效时才重置加载状态
    if (myToken === _chatPdfLoadToken) {
      _chatPdfLoading = false;
    }
  }
}

// 渲染左侧面板的单页到 canvas
async function renderChatPdfPage(pageNum) {
  if (!_chatPdfDoc || pageNum < 1 || pageNum > _chatPdfTotalPages) return;
  if (_chatPdfRenderedPages.has(pageNum)) return;

  _chatPdfRenderedPages.add(pageNum);

  try {
    const page = await _chatPdfDoc.getPage(pageNum);
    const pageDiv = _chatPdfPageDivs[pageNum - 1];
    if (!pageDiv) return;

    const canvas = pageDiv.querySelector('canvas');
    const loadingEl = pageDiv.querySelector('.chat-pdf-page-loading');
    const ctx = canvas.getContext('2d');
    const viewport = page.getViewport({ scale: _CHAT_PDF_RENDER_SCALE });
    // V6.4.1 修复：canvas 内部分辨率保持高分辨率（scale=2.0），但 CSS 样式用 100% 自适应容器宽度
    // 之前 canvas.style.width = viewport.width + 'px' 会让 canvas 撑爆容器，覆盖 CSS 的 width:100%
    canvas.height = viewport.height;
    canvas.width = viewport.width;
    canvas.style.width = '100%';
    canvas.style.height = 'auto';

    if (loadingEl) loadingEl.style.display = 'none';

    await page.render({ canvasContext: ctx, viewport: viewport }).promise;
  } catch (err) {
    console.error('[ChatPDF] 渲染第', pageNum, '页失败:', err);
    _chatPdfRenderedPages.delete(pageNum); // 允许重试
  }
}

// 手动触发可见页面的渲染（用于视图切换后 IntersectionObserver 未及时触发的场景）
function triggerChatPdfRender() {
  if (!_chatPdfDoc || _chatPdfPageDivs.length === 0) return;

  const bodyEl = document.getElementById('chatPdfBody');
  if (!bodyEl) return;

  // V6.1 修复：视图隐藏时 clientHeight=0，跳过无效渲染
  if (bodyEl.clientHeight === 0) return;

  const containerTop = bodyEl.scrollTop - 500;
  const containerBottom = bodyEl.scrollTop + bodyEl.clientHeight + 500;

  // 渲染所有在可视区域内的页面
  // V6.1 修复：CSS 已给 .chat-pdf-body 加 position:relative，offsetTop 相对容器，参考系一致
  let renderedCount = 0;
  for (let i = 0; i < _chatPdfPageDivs.length; i++) {
    const pageDiv = _chatPdfPageDivs[i];
    const pageNum = i + 1;
    if (_chatPdfRenderedPages.has(pageNum)) continue;

    const divTop = pageDiv.offsetTop;
    const divBottom = divTop + pageDiv.offsetHeight;

    // 页面在可视区域附近，触发渲染
    if (divBottom >= containerTop && divTop <= containerBottom) {
      renderChatPdfPage(pageNum);
      renderedCount++;
      // 最多同时触发 10 页渲染，避免性能问题
      if (renderedCount >= 10) break;
    }
  }
}

// 滚动左侧 PDF 到指定页（页码链接点击入口）
async function scrollChatPdfToPage(pageNum) {
  const currentPdf = getCurrentChatPdfName();
  if (!currentPdf) {
    alert('请先在顶部选择一个PDF文件');
    return;
  }

  // 如果左侧面板尚未加载此 PDF，先加载
  if (!_chatPdfDoc || _chatPdfFilename !== currentPdf) {
    await loadChatPdf(currentPdf);
  }

  if (!_chatPdfDoc || pageNum < 1 || pageNum > _chatPdfTotalPages) {
    // 页码超出范围，回退到弹窗查看器
    openPdfViewer(currentPdf, pageNum);
    return;
  }

  const pageDiv = _chatPdfPageDivs[pageNum - 1];
  if (!pageDiv) return;

  // 高亮目标页
  _chatPdfPageDivs.forEach(d => d.classList.remove('highlight'));
  pageDiv.classList.add('highlight');

  // 确保该页被渲染（不等 IntersectionObserver，立即渲染）
  if (!_chatPdfRenderedPages.has(pageNum)) {
    renderChatPdfPage(pageNum);
  }

  // 滚动到目标页
  pageDiv.scrollIntoView({ behavior: 'smooth', block: 'start' });

  // 更新页码信息
  const pageInfoEl = document.getElementById('chatPdfPageInfo');
  if (pageInfoEl) {
    pageInfoEl.textContent = `第 ${pageNum} / ${_chatPdfTotalPages} 页`;
  }

  // 3秒后移除高亮
  setTimeout(() => pageDiv.classList.remove('highlight'), 3000);
}

// ========== PDF查看器（弹窗，保留兼容） ==========

// 生成交叉页码跳转点：跨页章节提供多个快速定位入口
// - 1~3 页：列出全部页码
// - 4 页以上：取首页、末页及 1/3、1/2、2/3 处的页码（去重升序）
function buildPageJumpPoints(ps, pe) {
  ps = parseInt(ps, 10) || 1;
  pe = parseInt(pe, 10) || ps;
  if (ps >= pe) return [ps];
  const span = pe - ps + 1;
  if (span <= 3) {
    const arr = [];
    for (let p = ps; p <= pe; p++) arr.push(p);
    return arr;
  }
  const points = new Set([ps, pe]);
  points.add(Math.round(ps + (pe - ps) / 3));
  points.add(Math.round(ps + (pe - ps) / 2));
  points.add(Math.round(ps + 2 * (pe - ps) / 3));
  return Array.from(points).sort((a, b) => a - b);
}

async function openPdfViewer(filename, targetPage) {
  if (!filename) {
    alert('请先在顶部选择一个PDF文件');
    return;
  }

  const overlay = document.getElementById('pdfViewerOverlay');
  const titleEl = document.getElementById('pdfViewerTitle');
  const emptyEl = document.getElementById('pdfViewerEmpty');
  const canvas = document.getElementById('pdfCanvas');

  overlay.classList.add('show');
  titleEl.textContent = filename;
  emptyEl.style.display = 'block';
  emptyEl.textContent = '加载中...';
  canvas.style.display = 'none';

  // 如果是同一个文件，直接跳转
  if (_pdfViewerFilename === filename && _pdfViewerDoc) {
    renderPdfPage(targetPage || 1);
    return;
  }

  // 加载新PDF
  try {
    const res = await fetch('/api/pdf/' + encodeURIComponent(filename));
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const arrayBuffer = await res.arrayBuffer();
    _pdfViewerDoc = await pdfjsLib.getDocument({ data: arrayBuffer }).promise;
    _pdfViewerFilename = filename;
    _pdfViewerTotal = _pdfViewerDoc.numPages;
    renderPdfPage(targetPage || 1);
  } catch (err) {
    emptyEl.style.display = 'block';
    emptyEl.textContent = '❌ PDF加载失败: ' + err.message;
    canvas.style.display = 'none';
  }
}

async function renderPdfPage(pageNum) {
  if (!_pdfViewerDoc) return;
  if (pageNum < 1 || pageNum > _pdfViewerTotal) return;

  // 如果正在渲染，记录待渲染页码
  if (_pdfViewerRendering) {
    _pdfViewerPendingPage = pageNum;
    return;
  }

  _pdfViewerRendering = true;
  _pdfViewerPage = pageNum;

  const emptyEl = document.getElementById('pdfViewerEmpty');
  const canvas = document.getElementById('pdfCanvas');
  const pageInfo = document.getElementById('pdfViewerPageInfo');
  const pageInput = document.getElementById('pdfPageInput');
  const prevBtn = document.getElementById('pdfPrevBtn');
  const nextBtn = document.getElementById('pdfNextBtn');

  emptyEl.style.display = 'none';
  canvas.style.display = 'block';
  pageInfo.textContent = `${pageNum} / ${_pdfViewerTotal}`;
  pageInput.value = pageNum;
  pageInput.max = _pdfViewerTotal;
  prevBtn.disabled = (pageNum <= 1);
  nextBtn.disabled = (pageNum >= _pdfViewerTotal);

  try {
    const page = await _pdfViewerDoc.getPage(pageNum);
    const ctx = canvas.getContext('2d');
    // V6.2: 用 2.0 高分辨率渲染，CSS 控制显示尺寸等比缩放，避免比例失真
    const viewport = page.getViewport({ scale: 2.0 });
    canvas.height = viewport.height;
    canvas.width = viewport.width;
    canvas.style.width = '100%';
    canvas.style.height = 'auto';
    await page.render({ canvasContext: ctx, viewport: viewport }).promise;
  } catch (err) {
    emptyEl.style.display = 'block';
    emptyEl.textContent = '❌ 页面渲染失败: ' + err.message;
    canvas.style.display = 'none';
  } finally {
    _pdfViewerRendering = false;
    // 处理待渲染的页码
    if (_pdfViewerPendingPage !== null) {
      const pending = _pdfViewerPendingPage;
      _pdfViewerPendingPage = null;
      renderPdfPage(pending);
    }
  }
}

function closePdfViewer() {
  const overlay = document.getElementById('pdfViewerOverlay');
  overlay.classList.remove('show');
}

// ========== 启动 ==========
(async () => {
  await loadChipFileList();
  loadChipData();
})();
initAIHelper();
initUploadDialog();
initChat();

function initUploadDialog() {
  const dropzone = document.getElementById('uploadDropzone');
  if (!dropzone) return;

  dropzone.addEventListener('click', () => {
    document.getElementById('uploadFileInput').click();
  });

  dropzone.addEventListener('dragover', (e) => {
    e.preventDefault();
    dropzone.classList.add('drag-over');
  });

  dropzone.addEventListener('dragleave', (e) => {
    e.preventDefault();
    dropzone.classList.remove('drag-over');
  });

  dropzone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropzone.classList.remove('drag-over');
    const files = e.dataTransfer.files;
    if (files.length > 0 && files[0].type === 'application/pdf') {
      uploadAndParsePdf(files[0]);
    }
  });

  const svdDropzone = document.getElementById('uploadDropzoneSvd');
  if (svdDropzone) {
    svdDropzone.addEventListener('click', () => {
      document.getElementById('uploadSvdInput').click();
    });

    svdDropzone.addEventListener('dragover', (e) => {
      e.preventDefault();
      svdDropzone.classList.add('drag-over');
    });

    svdDropzone.addEventListener('dragleave', (e) => {
      e.preventDefault();
      svdDropzone.classList.remove('drag-over');
    });

    svdDropzone.addEventListener('drop', (e) => {
      e.preventDefault();
      svdDropzone.classList.remove('drag-over');
      const files = e.dataTransfer.files;
      if (files.length > 0) {
        const f = files[0];
        const ext = f.name.split('.').pop().toLowerCase();
        if (ext === 'svd' || ext === 'json' || ext === 'xml') {
          uploadAndConvertSvd(f);
        }
      }
    });
  }
}

function showUploadDialog() {
  document.getElementById('uploadDialog').classList.add('show');
  if (_taskStatus === 'idle') {
    // 空闲状态：清空所有面板
    document.getElementById('uploadProgress').style.display = 'none';
    document.getElementById('uploadResult').style.display = 'none';
    switchUploadTab('pdf');
    _clearLogs();
    _hideError();
  } else if (_taskStatus === 'completed' || _taskStatus === 'failed') {
    // 已完成/失败：恢复上传区域显示，让用户可以上传新文件
    // 进度/结果面板保持当前状态（用户可以看到上次的结果或错误）
    document.getElementById('uploadDropzone').style.display = '';
    document.getElementById('uploadDropzoneDs').style.display = '';
    document.getElementById('uploadDropzoneSvd').style.display = '';
  }
  // running 状态：不做任何操作，保持进度面板显示
}

function hideUploadDialog() {
  document.getElementById('uploadDialog').classList.remove('show');
  // 不停止轮询：任务在后台继续运行，重新打开对话框时恢复进度显示
}

// ============================================================
// LLM API 服务提供商设置
// ============================================================
let _llmProvidersCache = [];
let _selectedProvider = '';
let _selectedModel = '';

async function showLlmSettingsDialog() {
  document.getElementById('llmSettingsDialog').classList.add('show');
  document.getElementById('llmStatus').style.display = 'none';
  // 默认显示 LLM Tab
  switchSettingsTab('llm');
  // 并行加载所有 Tab 数据
  loadLlmTab();
  loadEmbeddingTab();
  loadTranslationTab();
  loadChipsTab();
}

function switchSettingsTab(tab) {
  document.querySelectorAll('.settings-tab').forEach(t => {
    t.classList.toggle('active', t.dataset.tab === tab);
  });
  document.querySelectorAll('.settings-panel').forEach(p => {
    p.classList.toggle('active', p.id === 'settingsPanel' + tab.charAt(0).toUpperCase() + tab.slice(1));
  });
}

function unwrapApiResponse(payload) {
  if (payload && typeof payload === 'object' && Object.prototype.hasOwnProperty.call(payload, 'code')) {
    if (payload.code !== 0) throw new Error(payload.message || 'API 请求失败');
    return payload.data;
  }
  return payload;
}

async function fetchApiJson(url, options) {
  const response = await fetch(url, options);
  let payload = null;
  try {
    payload = await response.json();
  } catch (error) {
    if (!response.ok) throw new Error(`请求失败（HTTP ${response.status}）`);
    throw new Error('服务器返回了无法解析的数据');
  }
  if (!response.ok) {
    throw new Error(payload?.message || payload?.detail || `请求失败（HTTP ${response.status}）`);
  }
  return unwrapApiResponse(payload);
}

async function loadLlmTab() {
  // 加载当前 LLM 设置
  let curModel = '';
  try {
    const cur = unwrapApiResponse(await fetch(`${API_BASE}/api/llm_settings`).then(r => r.json()));
    document.getElementById('llmCurrentInfo').innerHTML = `
      <div>📌 当前生效：<b>${cur.provider || '未设置'}</b> / <code>${cur.model || '(默认)'}</code></div>
      <div style="margin-top:4px; opacity:0.8;">API Key: <code>${cur.api_key_masked || '未配置'}</code></div>
    `;
    _selectedProvider = cur.provider || 'deepseek';
    _selectedModel = cur.model || '';
    curModel = cur.model || '';
  } catch (e) {
    document.getElementById('llmCurrentInfo').textContent = '加载当前配置失败: ' + e.message;
    _selectedProvider = 'deepseek';
  }
  // 加载提供商列表
  try {
    const data = unwrapApiResponse(await fetch(`${API_BASE}/api/providers`).then(r => r.json()));
    _llmProvidersCache = data.llm || data.providers || [];
    renderProviderList();
    // renderProviderList 内部会调用 selectProvider，此时下拉框已填充预置模型
    // 如果当前 model 不在预置列表中（或 provider 为 custom），回填到自定义输入框
    const provider = _llmProvidersCache.find(p => p.id === _selectedProvider);
    const presetModelIds = (provider && provider.models || []).map(m => m.id);
    const customModelInput = document.getElementById('llmCustomModelInput');
    if (curModel && !presetModelIds.includes(curModel)) {
      customModelInput.value = curModel;
    } else {
      customModelInput.value = '';
    }
  } catch (e) {
    document.getElementById('llmProviderList').innerHTML =
      `<div style="color:#f87171">加载提供商列表失败: ${e.message}</div>`;
  }
}

async function loadEmbeddingTab() {
  try {
    const cur = unwrapApiResponse(await fetch(`${API_BASE}/api/embedding_settings`).then(r => r.json()));
    document.getElementById('embedCurrentInfo').innerHTML = `
      <div>📌 当前模式：<b>在线 API</b> ${cur.available ? '✅ 可用' : '❌ 未配置'}</div>
      <div style="margin-top:4px; opacity:0.8;">提供商: <code>${cur.provider}</code> / 模型: <code>${cur.model}</code></div>
    `;
    document.getElementById('embedReuseLlmKey').checked = cur.reuse_llm_key;
    document.getElementById('embedBaseUrlInput').value = cur.base_url || '';
    await loadEmbeddingProviders(cur.provider, cur.model);
  } catch (e) {
    document.getElementById('embedCurrentInfo').textContent = '加载失败: ' + e.message;
  }
}

async function loadEmbeddingProviders(currentProvider = '', currentModel = '') {
  try {
    const data = unwrapApiResponse(await fetch(`${API_BASE}/api/providers`).then(r => r.json()));
    const providers = data.embedding || [];
    _embedProviderData = providers;
    const list = document.getElementById('embedProviderList');
    list.innerHTML = _embedProviderData.map(p => `
      <div class="llm-provider-card" data-embed-provider="${p.id}" onclick="selectEmbedProvider('${p.id}')">
        <div class="llm-provider-name">${p.name}</div>
        <div class="llm-provider-notes">${p.notes || ''}</div>
      </div>
    `).join('');
    if (_embedProviderData.length > 0) {
      const selected = _embedProviderData.find(p => p.id === currentProvider) || _embedProviderData[0];
      selectEmbedProvider(selected.id);
      if (currentModel) {
        const modelSelect = document.getElementById('embedApiModelSelect');
        if (![...modelSelect.options].some(o => o.value === currentModel)) {
          modelSelect.add(new Option(currentModel, currentModel));
        }
        modelSelect.value = currentModel;
      }
    }
  } catch (e) {
    console.error('loadEmbeddingProviders', e);
  }
}

let _selectedEmbedProvider = 'openai';
let _embedProviderData = [];
function selectEmbedProvider(id) {
  _selectedEmbedProvider = id;
  document.querySelectorAll('[data-embed-provider]').forEach(c => {
    c.classList.toggle('selected', c.dataset.embedProvider === id);
  });
  // 加载该提供商的模型列表
  const provider = _embedProviderData.find(p => p.id === id);
  document.getElementById('embedBaseUrlInput').value = provider?.base_url || '';
  const modelSelect = document.getElementById('embedApiModelSelect');
  if (provider && provider.models && provider.models.length > 0) {
    modelSelect.innerHTML = provider.models.map(m =>
      `<option value="${m.id}">${m.name}</option>`
    ).join('');
    modelSelect.value = provider.default_model || provider.models[0].id;
  } else {
    modelSelect.innerHTML = '<option value="">（该提供商无预置模型，请手动输入）</option>';
  }
}

async function saveEmbeddingSettings() {
  const status = document.getElementById('llmStatus');
  status.style.display = 'none';
  const payload = {
    mode: 'api',
    provider: _selectedEmbedProvider,
    api_key: document.getElementById('embedApiKeyInput').value.trim(),
    base_url: document.getElementById('embedBaseUrlInput').value.trim(),
    model: document.getElementById('embedApiModelSelect').value,
    reuse_llm_key: document.getElementById('embedReuseLlmKey').checked,
  };
  try {
    const r = await fetch(`${API_BASE}/api/embedding_settings`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    });
    const response = await r.json();
    if (r.ok && response.code === 0) {
      const data = response.data || {};
      let msg = '✅ 嵌入设置已保存' + (data.available ? '，服务可用' : '，但服务未就绪');
      // 提示：切换模型后需重建向量库
      if (data.need_rebuild) {
        msg += '\n⚠️ 嵌入模型已变更，需要重建向量库才能生效。请在文件管理中重新解析 PDF/JSON。';
      }
      status.className = 'llm-status success';
      status.textContent = msg;
      status.style.display = 'block';
      loadEmbeddingTab();
    } else throw new Error(response.message || response.detail || '保存失败');
  } catch (e) {
    status.className = 'llm-status error';
    status.textContent = '❌ ' + e.message;
    status.style.display = 'block';
  }
}

async function loadTranslationTab() {
  try {
    const cur = unwrapApiResponse(await fetch(`${API_BASE}/api/translation_settings`).then(r => r.json()));
    document.getElementById('transCurrentInfo').innerHTML = `
      <div>📌 当前模式：<b>复用 LLM API</b> ${cur.available ? '✅ 可用' : '❌ 未配置'}</div>
      <div style="margin-top:4px; opacity:0.8;">目标语言: <code>${cur.target_lang}</code></div>
    `;
    document.getElementById('transTargetLangInput').value = cur.target_lang;
  } catch (e) {
    document.getElementById('transCurrentInfo').textContent = '加载失败: ' + e.message;
  }
}

async function saveTranslationSettings() {
  const status = document.getElementById('llmStatus');
  status.style.display = 'none';
  const payload = {
    mode: 'llm',
    target_lang: document.getElementById('transTargetLangInput').value,
    reuse_llm_key: true,
  };
  try {
    const r = await fetch(`${API_BASE}/api/translation_settings`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    });
    const response = await r.json();
    if (r.ok && response.code === 0) {
      status.className = 'llm-status success';
      status.textContent = '✅ 翻译设置已保存';
      status.style.display = 'block';
      loadTranslationTab();
    } else throw new Error(response.message || response.detail || '保存失败');
  } catch (e) {
    status.className = 'llm-status error';
    status.textContent = '❌ ' + e.message;
    status.style.display = 'block';
  }
}

async function loadChipsTab() {
  try {
    const data = await fetchApiJson(`${API_BASE}/api/chips`);
    const chips = data.chips || [];
    if (chips.length === 0) {
      document.getElementById('chipsCurrentInfo').textContent = '暂无芯片，请先上传 PDF 提取';
      document.getElementById('chipsListContainer').innerHTML = '';
      return;
    }
    document.getElementById('chipsCurrentInfo').innerHTML = `📦 共 <b>${chips.length}</b> 个芯片`;
    const container = document.getElementById('chipsListContainer');
    container.innerHTML = chips.map(c => {
      const comp = c.completeness;
      const pct = Math.round(comp.completeness_score * 100);
      const vec = c.manifest.vectors || {};
      const files = [
        comp.rm_pdf ? '📖RM' : '—RM',
        comp.ds_pdf ? '📐DS' : '—DS',
        comp.registers_json ? '📋寄存器' : '—寄存器',
        comp.pins_json ? '📌引脚' : '—引脚',
        comp.electrical_json ? '⚡电气' : '—电气',
        comp.vectors_built ? '🔍向量库' : '—向量库',
      ];
      return `
        <div style="background:rgba(255,255,255,0.04);border:1px solid rgba(255,255,255,0.08);border-radius:8px;padding:12px;margin-bottom:8px;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
            <b style="color:#e2e8f0;">💾 ${escapeHtml(c.chip_name)}</b>
            <span style="font-size:11px;color:#94a3b8;">完备度 ${pct}%</span>
          </div>
          <div style="font-size:11px;color:#94a3b8;margin-bottom:8px;">${files.join(' · ')}</div>
          ${vec.built ? `<div style="font-size:11px;color:#86efac;">✅ 向量库已构建：${vec.pdf_chunks} PDF块 + ${vec.json_chunks} JSON块 (${vec.embedding_model})</div>` : `<div style="font-size:11px;color:#fbbf24;">⚠️ 向量库未构建</div>`}
          <div style="margin-top:8px;display:flex;gap:6px;">
            ${comp.vectors_built ? `<button class="llm-btn llm-btn-secondary" style="font-size:11px;padding:4px 10px;" onclick="clearChipVectors('${c.chip_name}')">清除向量库</button>` : ''}
            <button class="llm-btn llm-btn-secondary" style="font-size:11px;padding:4px 10px;color:#f87171;border-color:rgba(248,113,113,0.3);" onclick="deleteChip('${c.chip_name}')">删除芯片</button>
          </div>
        </div>
      `;
    }).join('');
  } catch (e) {
    document.getElementById('chipsCurrentInfo').textContent = '加载失败: ' + e.message;
  }
}

async function clearChipVectors(chipName) {
  if (!confirm(`确定清除 ${chipName} 的向量库？其他文件保留。`)) return;
  try {
    await fetchApiJson(`${API_BASE}/api/chips/${encodeURIComponent(chipName)}/vectors`, {method: 'DELETE'});
    loadChipsTab();
  } catch (e) { alert('清除失败: ' + e.message); }
}

async function deleteChip(chipName) {
  if (!confirm(`确定删除芯片 ${chipName}？所有文件和向量库将被清除！`)) return;
  try {
    await fetchApiJson(`${API_BASE}/api/chips/${encodeURIComponent(chipName)}`, {method: 'DELETE'});
    loadChipsTab();
    await loadChipFileList();
  } catch (e) { alert('删除失败: ' + e.message); }
}

function hideLlmSettingsDialog() {
  document.getElementById('llmSettingsDialog').classList.remove('show');
}

function renderProviderList() {
  const list = document.getElementById('llmProviderList');
  list.innerHTML = _llmProvidersCache.map(p => `
    <div class="llm-provider-card ${p.id === _selectedProvider ? 'selected' : ''}"
         data-provider-id="${p.id}" onclick="selectProvider('${p.id}')">
      <div class="llm-provider-name">
        ${p.requires_key ? '🔑' : '🖥️'} ${p.name}
      </div>
      <div class="llm-provider-notes">${p.notes || ''}</div>
    </div>
  `).join('');

  // 触发一次默认模型加载
  selectProvider(_selectedProvider, false);
}

function selectProvider(providerId, toggleSelection = true) {
  if (toggleSelection) {
    _selectedProvider = providerId;
  }
  // 高亮选中的卡片
  document.querySelectorAll('.llm-provider-card').forEach(card => {
    card.classList.toggle('selected', card.dataset.providerId === _selectedProvider);
  });

  const provider = _llmProvidersCache.find(p => p.id === _selectedProvider);
  if (!provider) return;

  // 更新模型下拉
  const select = document.getElementById('llmModelSelect');
  if (provider.models && provider.models.length > 0) {
    select.innerHTML = provider.models.map(m =>
      `<option value="${m.id}" ${m.id === _selectedModel ? 'selected' : ''}>${m.name}</option>`
    ).join('');
    _selectedModel = select.value;
  } else {
    select.innerHTML = '<option value="">(预置列表为空，请用下方自定义模型名)</option>';
    _selectedModel = '';
  }

  // 始终显示自定义模型输入框（让用户对任何 provider 都能覆盖模型名，支持新模型/自定义模型）
  document.getElementById('customModelGroup').style.display = 'block';

  // 自定义模式显示 Base URL
  document.getElementById('baseUrlGroup').style.display =
    (_selectedProvider === 'custom') ? 'block' : 'none';

  // API Key 显隐
  document.getElementById('apiKeyGroup').style.display =
    provider.requires_key ? 'block' : 'none';
}

async function saveLlmSettings() {
  const status = document.getElementById('llmStatus');
  status.style.display = 'none';

  // 自定义模型名优先于下拉选择（留空则用下拉选择的模型）
  const customModel = document.getElementById('llmCustomModelInput').value.trim();
  const selectModel = document.getElementById('llmModelSelect').value;
  const finalModel = customModel || selectModel;

  const payload = {
    provider: _selectedProvider,
    api_key: document.getElementById('llmApiKeyInput').value.trim(),
    model: finalModel,
    base_url: document.getElementById('llmBaseUrlInput').value.trim(),
  };

  // custom provider 必须填写 model 和 base_url
  if (_selectedProvider === 'custom' && !finalModel) {
    status.className = 'llm-status error';
    status.textContent = '❌ 自定义模式必须填写"自定义模型名"';
    status.style.display = 'block';
    return;
  }
  if (_selectedProvider === 'custom' && !payload.base_url) {
    status.className = 'llm-status error';
    status.textContent = '❌ 自定义模式必须填写 API Base URL';
    status.style.display = 'block';
    return;
  }

  try {
    const r = await fetch(`${API_BASE}/api/llm_settings`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const response = await r.json();
    if (r.ok && response.code === 0) {
      const data = response.data || {};
      status.className = 'llm-status success';
      status.innerHTML = `✅ 已切换到 <b>${data.provider}</b> / <code>${data.model}</code>`;
      status.style.display = 'block';
      setTimeout(() => {
        hideLlmSettingsDialog();
        showLlmSettingsDialog(); // 刷新
      }, 1500);
    } else {
      throw new Error(response.message || response.detail || '保存失败');
    }
  } catch (e) {
    status.className = 'llm-status error';
    status.textContent = '❌ ' + e.message;
    status.style.display = 'block';
  }
}

function handleFileSelect(e) {
  const file = e.target.files[0];
  if (file) {
    uploadAndParsePdf(file);
  }
}

function switchUploadTab(tab) {
  document.querySelectorAll('.upload-tab').forEach(t => t.classList.toggle('active', t.dataset.tab === tab));
  document.getElementById('tabPdf').style.display = tab === 'pdf' ? 'block' : 'none';
  document.getElementById('tabDs').style.display = tab === 'ds' ? 'block' : 'none';
  document.getElementById('tabSvd').style.display = tab === 'svd' ? 'block' : 'none';
  // 只有空闲状态才清空进度/结果/日志，避免运行中或已完成时切换 tab 丢失状态
  if (_taskStatus === 'idle') {
    document.getElementById('uploadProgress').style.display = 'none';
    document.getElementById('uploadResult').style.display = 'none';
    _clearLogs();
    _hideError();
  }
}

function handleDsFileSelect(e) {
  const file = e.target.files[0];
  if (file) {
    uploadAndParseDatasheet(file);
  }
}

async function uploadAndParseDatasheet(file) {
  const formData = new FormData();
  formData.append('file', file);
  // V6: 传入芯片名和PDF类型（ds=数据手册）
  const chipNameInput = document.getElementById('uploadChipName');
  const chipName = (chipNameInput && chipNameInput.value.trim()) || '';
  formData.append('chip_name', chipName);
  formData.append('pdf_type', 'ds');

  _taskStatus = 'running';
  _pendingFile = file;
  _pendingUploadType = 'ds';
  document.getElementById('uploadDropzoneDs').style.display = 'none';
  document.getElementById('uploadProgress').style.display = 'block';
  document.getElementById('uploadResult').style.display = 'none';
  _clearLogs();
  _hideError();
  document.getElementById('progressFill').style.width = '5%';
  document.getElementById('progressText').textContent = '5%';
  document.getElementById('progressTitle').textContent = '正在上传数据手册...';
  _addLog('upload', '开始上传数据手册: ' + file.name);

  try {
    // 第1步：上传 DS PDF
    const uploadData = await fetchApiJson(`${API_BASE}/api/upload_datasheet`, {
      method: 'POST',
      body: formData,
    });
    uploadedPdfPath = uploadData.filepath;
    uploadedChipName = uploadData.chip_name || chipName;
    _addLog('upload', `✅ 上传成功: ${uploadData.filename}`);
    _addLog('info', `📄 PDF标题: ${uploadData.pdf_title}`);
    _addLog('info', `📖 总页数: ${uploadData.total_pages}`);

    // 第2步：启动异步提取任务
    _updateProgress(10, '提交提取任务...', '正在启动 DS Agent Team...');
    const taskData = await fetchApiJson(`${API_BASE}/api/parse_datasheet_async`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pdf_path: uploadData.filepath, chip_name: uploadedChipName }),
    });
    _addLog('info', `🤖 DS 提取任务已创建: ${taskData.task_id}`);

    // 第3步：轮询任务状态
    _currentTaskId = taskData.task_id;
    _startPolling();

  } catch (error) {
    console.error('DS 上传解析失败:', error);
    _taskStatus = 'failed';
    document.getElementById('progressTitle').textContent = `错误: ${error.message}`;
    const progressFill = document.getElementById('progressFill');
    progressFill.style.width = '100%';
    progressFill.style.background = 'linear-gradient(90deg, #f5576c, #f093fb)';
    document.getElementById('progressText').textContent = '失败';
    _addLog('error', error.message, 'error');
    _showError(error.message);
  }
}

function handleSvdFileSelect(e) {
  const file = e.target.files[0];
  if (file) {
    uploadAndConvertSvd(file);
  }
}

async function uploadAndConvertSvd(file) {
  const formData = new FormData();
  formData.append('file', file);
  const chipNameInput = document.getElementById('uploadChipName');
  const chipName = (chipNameInput && chipNameInput.value.trim()) || '';
  formData.append('chip_name', chipName);

  _taskStatus = 'running';
  _pendingFile = file;
  _pendingUploadType = 'svd';
  document.getElementById('uploadProgress').style.display = 'block';
  document.getElementById('uploadResult').style.display = 'none';
  _updateProgress(0, '上传中...', `文件: ${file.name}`);
  _hideError();
  _clearLogs();

  try {
    const uploadData = await fetchApiJson(`${API_BASE}/api/upload_svd`, {
      method: 'POST',
      body: formData,
    });
    _addLog(`✅ 文件上传成功: ${uploadData.filename}`);
    _addLog(`📦 文件大小: ${Math.round(uploadData.file_size / 1024)} KB`);

    _updateProgress(20, '解析中...', `文件类型: ${uploadData.file_type}`);
    _addLog(`🔍 开始解析 SVD...`);

    const result = await fetchApiJson(`${API_BASE}/api/convert_svd`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        svd_path: uploadData.filepath,
        use_llm: false,
        chip_name: uploadData.chip_name || chipName,
      }),
    });

    _addLog(`✅ 解析完成!`);
    _addLog(`🔧 芯片: ${result.device_name}`);
    _addLog(`📦 外设: ${result.peripheral_count}`);
    _addLog(`📝 寄存器: ${result.register_count}`);
    _addLog(`🎯 位域: ${result.field_count}`);
    _addLog(`📂 分组: ${result.group_count}`);

    _updateProgress(100, '完成', 'SVD 解析完成');
    parsedSvdData = result.svd_json;
    _taskStatus = 'completed';

    setTimeout(() => {
      document.getElementById('uploadProgress').style.display = 'none';
      document.getElementById('uploadResult').style.display = 'block';
      document.getElementById('resultStats').innerHTML = `
        <div><strong>芯片:</strong> ${result.device_name}</div>
        <div><strong>外设:</strong> ${result.peripheral_count}</div>
        <div><strong>寄存器:</strong> ${result.register_count}</div>
        <div><strong>位域:</strong> ${result.field_count}</div>
      `;
    }, 300);

  } catch (e) {
    console.error('SVD转换失败:', e);
    _taskStatus = 'failed';
    _showError(e.message || '转换失败');
    _updateProgress(0, '失败', e.message || '转换失败');
  }
}

function toggleLogs() {
  _logsExpanded = !_logsExpanded;
  const content = document.getElementById('logsContent');
  const btn = document.getElementById('logsToggleBtn');
  if (_logsExpanded) {
    content.classList.add('expanded');
    btn.textContent = '收起';
    content.scrollTop = content.scrollHeight;
  } else {
    content.classList.remove('expanded');
    btn.textContent = '展开';
  }
}

function _clearLogs() {
  const logsDiv = document.getElementById('logsContent');
  if (logsDiv) logsDiv.innerHTML = '';
  _lastLogCount = 0;
}

function _addLog(step, message, level = 'info') {
  const logsDiv = document.getElementById('logsContent');
  if (!logsDiv) return;
  const logEl = document.createElement('div');
  logEl.className = `log-item log-${level}`;
  const levelIcon = level === 'warning' ? '⚠️ ' : level === 'error' ? '❌ ' : '  ';
  logEl.innerHTML = `<span class="log-step">[${step}]</span>${levelIcon}${message}`;
  logsDiv.appendChild(logEl);
  if (_logsExpanded) {
    logsDiv.scrollTop = logsDiv.scrollHeight;
  }
}

function _updateLogs(logs) {
  if (!logs || logs.length <= _lastLogCount) return;
  for (let i = _lastLogCount; i < logs.length; i++) {
    const log = logs[i];
    _addLog(log.step || '?', log.message || '', log.level || 'info');
  }
  _lastLogCount = logs.length;
}

function _showError(message, detail = '') {
  const errDiv = document.getElementById('errorDetails');
  const retryBtn = document.getElementById('errorRetryBtn');
  const progressFill = document.getElementById('progressFill');

  if (progressFill) {
    progressFill.style.background = 'linear-gradient(90deg, #f5576c, #f093fb)';
  }

  if (errDiv && detail) {
    errDiv.textContent = detail;
    errDiv.classList.add('show');
  }
  if (retryBtn) retryBtn.classList.add('show');
}

function _hideError() {
  const errDiv = document.getElementById('errorDetails');
  const retryBtn = document.getElementById('errorRetryBtn');
  const progressFill = document.getElementById('progressFill');

  if (errDiv) errDiv.classList.remove('show');
  if (retryBtn) retryBtn.classList.remove('show');
  if (progressFill) progressFill.style.background = '';
}

async function uploadAndParsePdf(file) {
  const dropzone = document.getElementById('uploadDropzone');
  const progressDiv = document.getElementById('uploadProgress');
  const progressFill = document.getElementById('progressFill');
  const progressText = document.getElementById('progressText');
  const progressTitle = document.getElementById('progressTitle');
  const resultDiv = document.getElementById('uploadResult');

  _pendingFile = file;
  _pendingUploadType = 'rm';
  _taskStatus = 'running';
  dropzone.style.display = 'none';
  progressDiv.style.display = 'block';
  resultDiv.style.display = 'none';
  _clearLogs();
  _hideError();
  progressFill.style.width = '5%';
  progressText.textContent = '5%';
  progressTitle.textContent = '正在上传文件...';
  _addLog('upload', '开始上传文件: ' + file.name);

  try {
    const formData = new FormData();
    formData.append('file', file);
    // V6: 传入芯片名和PDF类型（rm=参考手册）
    const chipNameInput = document.getElementById('uploadChipName');
    const chipName = (chipNameInput && chipNameInput.value.trim()) || '';
    formData.append('chip_name', chipName);
    formData.append('pdf_type', 'rm');

    const uploadResult = await fetchApiJson(`${API_BASE}/api/upload_pdf`, {
      method: 'POST',
      body: formData
    });
    uploadedPdfPath = uploadResult.filepath;
    uploadedChipName = uploadResult.chip_name || chipName;
    _addLog('upload', `上传完成: ${uploadResult.total_pages}页, ${uploadResult.chapter_count}章节`);

    progressFill.style.width = '15%';
    progressText.textContent = '15%';
    progressTitle.textContent = '开始解析...';

    const mode = document.querySelector('input[name="parseMode"]:checked').value;
    const asyncResult = await fetchApiJson(`${API_BASE}/api/parse_svd_async`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pdf_path: uploadedPdfPath, mode: mode, chip_name: uploadedChipName })
    });
    _currentTaskId = asyncResult.task_id;
    _addLog('task', `解析任务已创建: ${_currentTaskId}`);

    _startPolling();

  } catch (error) {
    console.error('上传解析失败:', error);
    _taskStatus = 'failed';
    if (progressTitle) progressTitle.textContent = `错误: ${error.message}`;
    if (progressFill) {
      progressFill.style.width = '100%';
      progressFill.style.background = 'linear-gradient(90deg, #f5576c, #f093fb)';
    }
    if (progressText) progressText.textContent = '失败';
    _addLog('error', error.message, 'error');
    _showError(error.message);
  }
}

function _startPolling() {
  if (_pollingInterval) clearInterval(_pollingInterval);
  _pollingInterval = setInterval(_pollTask, 1000);
  _taskStatus = 'running';
  _pollTask();
}

function _stopPolling() {
  if (_pollingInterval) {
    clearInterval(_pollingInterval);
    _pollingInterval = null;
  }
}

async function _pollTask() {
  if (!_currentTaskId) return;

  try {
    const task = await fetchApiJson(`${API_BASE}/api/task/${_currentTaskId}`);
    _updateProgress(task);

    if (task.status === 'completed') {
      _stopPolling();
      _handleTaskComplete(task);
    } else if (task.status === 'failed') {
      _stopPolling();
      _handleTaskFailed(task);
    }
  } catch (e) {
    console.warn('Poll error:', e);
  }
}

function _updateProgress(task) {
  const progressFill = document.getElementById('progressFill');
  const progressText = document.getElementById('progressText');
  const progressTitle = document.getElementById('progressTitle');

  const pct = Math.round((task.progress || 0) * 100);
  if (progressFill) progressFill.style.width = pct + '%';
  if (progressText) progressText.textContent = pct + '%';

  if (task.message && progressTitle) {
    progressTitle.textContent = task.message;
  }

  if (task.logs) {
    _updateLogs(task.logs);
  }
}

function _handleTaskComplete(task) {
  _taskStatus = 'completed';
  const progressDiv = document.getElementById('uploadProgress');
  const resultDiv = document.getElementById('uploadResult');
  const resultStats = document.getElementById('resultStats');
  const resultTitle = document.querySelector('.result-title');
  const resultIcon = document.querySelector('.result-icon');
  const applyBtn = document.querySelector('.result-btn');

  const result = task.result;

  // 判断任务类型：DS 任务有 pins_data/electrical_data，RM 任务有 svd_json
  const isDatasheetTask = !!(result.pins_data || result.electrical_data);

  if (isDatasheetTask) {
    // 数据手册（DS）任务完成
    _addLog('done', `DS 提取完成: ${result.package_count}封装, ${result.pin_count}引脚, ${result.electrical_param_count}电气参数`);

    if (task.warnings && task.warnings.length > 0) {
      task.warnings.forEach(w => _addLog('warning', w, 'warning'));
    }

    if (result.pins_path) {
      _addLog('save', `引脚数据已保存: ${result.pins_path}`);
    }
    if (result.electrical_path) {
      _addLog('save', `电气参数已保存: ${result.electrical_path}`);
    }

    if (progressDiv) progressDiv.style.display = 'none';
    if (resultDiv) resultDiv.style.display = 'block';
    if (resultIcon) resultIcon.textContent = '📐';
    if (resultTitle) resultTitle.textContent = '数据手册提取完成！';

    let statsHtml = `
      <div class="result-stat-item">
        <div class="result-stat-num">${result.package_count}</div>
        <div class="result-stat-label">封装</div>
      </div>
      <div class="result-stat-item">
        <div class="result-stat-num">${result.pin_count}</div>
        <div class="result-stat-label">引脚</div>
      </div>
      <div class="result-stat-item">
        <div class="result-stat-num">${result.electrical_param_count}</div>
        <div class="result-stat-label">电气参数</div>
      </div>
    `;
    if (task.duration) {
      statsHtml += `
        <div class="result-stat-item">
          <div class="result-stat-num" style="font-size:18px;">${(task.duration).toFixed(1)}s</div>
          <div class="result-stat-label">耗时</div>
        </div>
      `;
    }
    if (resultStats) resultStats.innerHTML = statsHtml;

    // DS 任务不需要"应用到可视化"按钮，改为提示用户
    if (applyBtn) {
      applyBtn.textContent = '关闭';
      applyBtn.onclick = () => {
        _taskStatus = 'idle';
        _currentTaskId = null;
        _stopPolling();
        hideUploadDialog();
        // 刷新芯片列表，让 DS 数据可用性标志更新
        loadChipFileList();
      };
    }

    // 缓存 DS 数据供引脚视图使用
    if (result.pins_data) {
      window._lastDsPinsData = result.pins_data;
    }
    if (result.electrical_data) {
      window._lastDsElectricalData = result.electrical_data;
    }
    return;
  }

  // 参考手册（RM）任务完成（原有逻辑）
  parsedSvdData = result.svd_json;

  _addLog('done', `解析完成: ${result.peripheral_count}外设, ${result.register_count}寄存器`);

  if (task.warnings && task.warnings.length > 0) {
    task.warnings.forEach(w => _addLog('warning', w, 'warning'));
  }

  if (task.llm_stats) {
    _addLog('stats', `LLM调用: ${task.llm_stats.total_calls}次, 成功${task.llm_stats.success_calls}次, 缓存命中${task.llm_stats.cached_hits}次`);
  }

  // 已保存到 data/samples/，刷新下拉框让新文件可被识别选中
  if (result.saved_path) {
    const srcTag = result.source === 'svd' ? 'SVD' : 'PDF';
    _addLog('save', `已保存到样本目录: ${result.saved_path} (来源: ${srcTag})`);
    const deviceName = result.device_name || '提取的芯片';
    const newPath = `../data/samples/${result.saved_path}`;
    loadChipFileList(newPath);
    setTimeout(() => {
      const selector = document.getElementById('chipSelector');
      if (selector && !Array.from(selector.options).some(o => o.value === newPath)) {
        const opt = document.createElement('option');
        opt.value = newPath;
        opt.textContent = `${deviceName} [${srcTag}] (新提取)`;
        selector.insertBefore(opt, selector.firstChild);
      }
      if (selector) selector.value = newPath;
    }, 200);
  }

  if (progressDiv) progressDiv.style.display = 'none';
  if (resultDiv) resultDiv.style.display = 'block';
  if (resultIcon) resultIcon.textContent = '✅';
  if (resultTitle) resultTitle.textContent = '解析完成！';
  if (applyBtn) {
    applyBtn.textContent = '应用到可视化';
    applyBtn.onclick = applyParsedData;
  }

  let statsHtml = `
    <div class="result-stat-item">
      <div class="result-stat-num">${result.peripheral_count}</div>
      <div class="result-stat-label">外设</div>
    </div>
    <div class="result-stat-item">
      <div class="result-stat-num">${result.register_count}</div>
      <div class="result-stat-label">寄存器</div>
    </div>
  `;

  if (task.duration) {
    statsHtml += `
      <div class="result-stat-item">
        <div class="result-stat-num" style="font-size:18px;">${(task.duration).toFixed(1)}s</div>
        <div class="result-stat-label">耗时</div>
      </div>
    `;
  }

  if (resultStats) resultStats.innerHTML = statsHtml;
}

function _handleTaskFailed(task) {
  _taskStatus = 'failed';
  const progressTitle = document.getElementById('progressTitle');
  const progressFill = document.getElementById('progressFill');
  const progressText = document.getElementById('progressText');

  const errorMsg = task.error?.message || '解析失败';
  if (progressTitle) progressTitle.textContent = `错误: ${errorMsg}`;
  if (progressFill) {
    progressFill.style.width = '100%';
    progressFill.style.background = 'linear-gradient(90deg, #f5576c, #f093fb)';
  }
  if (progressText) progressText.textContent = '失败';
  _addLog('error', errorMsg, 'error');

  let detail = '';
  if (task.error?.detail) {
    detail = task.error.detail;
  }

  _showError(errorMsg, detail);
}

function retryParse() {
  if (!_pendingFile) return;

  if (_pendingUploadType === 'ds') {
    uploadAndParseDatasheet(_pendingFile);
    return;
  }
  if (_pendingUploadType === 'svd') {
    uploadAndConvertSvd(_pendingFile);
    return;
  }

  if (uploadedPdfPath) {
    const progressFill = document.getElementById('progressFill');
    const progressText = document.getElementById('progressText');
    const progressTitle = document.getElementById('progressTitle');

    _hideError();
    _clearLogs();
    if (progressFill) {
      progressFill.style.width = '15%';
      progressFill.style.background = '';
    }
    if (progressText) progressText.textContent = '15%';
    if (progressTitle) progressTitle.textContent = '重新解析中...';
    _addLog('retry', '开始重新解析');

    const mode = document.querySelector('input[name="parseMode"]:checked').value;
    fetchApiJson(`${API_BASE}/api/parse_svd_async`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pdf_path: uploadedPdfPath, mode: mode, chip_name: uploadedChipName })
    })
    .then(data => {
      if (data.task_id) {
        _currentTaskId = data.task_id;
        _startPolling();
      }
    })
    .catch(e => {
      _addLog('error', '重试失败: ' + e.message, 'error');
    });
  }
}

function applyParsedData() {
  if (!parsedSvdData) return;

  chipData = adaptSvdJsonToOldFormat(parsedSvdData);
  postProcessChipData();
  pinData = extractPinData(parsedSvdData);
  initApp();

  // 应用数据后重置任务状态，下次打开对话框时为干净状态
  _taskStatus = 'idle';
  _currentTaskId = null;
  _stopPolling();
  hideUploadDialog();

  const chipName = parsedSvdData.device?.name || '上传的芯片';
  const selector = document.getElementById('chipSelector');
  const opt = document.createElement('option');
  opt.value = '__uploaded__';
  opt.textContent = chipName + ' (上传)';
  opt.selected = true;
  selector.insertBefore(opt, selector.firstChild);
}
