/* Local demonstration. Field positions match the bundled STM32F407 SVD. */
(() => {
  const fields = [
    {name:'UE', bit:13, title:'串口使能', on:'串口已使能', off:'串口未使能'},
    {name:'TE', bit:3, title:'发送使能', on:'发送已开启', off:'发送未开启'},
    {name:'RE', bit:2, title:'接收使能', on:'接收已开启', off:'接收未开启'}
  ];
  const definitions = {15:'OVER8',13:'UE',12:'M',11:'WAKE',10:'PCE',9:'PS',8:'PEIE',7:'TXEIE',6:'TCIE',5:'RXNEIE',4:'IDLEIE',3:'TE',2:'RE',1:'RWU',0:'SBK'};
  const definedMask = Object.keys(definitions).reduce((mask, bit) => mask + 2 ** Number(bit), 0);
  let value = 0x200C;
  const bits = document.getElementById('demoBits');
  const input = document.getElementById('demoInput');
  const status = document.getElementById('demoStatus');
  const hex = number => '0x' + number.toString(16).toUpperCase().padStart(8,'0');
  function render(message) {
    document.getElementById('demoHex').textContent = hex(value);
    input.value = hex(value);
    bits.replaceChildren();
    for (let bit = 31; bit >= 0; bit--) {
      const on = Math.floor(value / 2 ** bit) % 2 === 1;
      const button = document.createElement('button');
      button.className = 'bit-cell' + (on ? ' on' : '') + (!definitions[bit] ? ' reserved' : '');
      button.disabled = !definitions[bit];
      button.setAttribute('aria-label', `bit ${bit} ${definitions[bit] || '保留位'}`);
      button.setAttribute('aria-pressed', String(on));
      button.title = definitions[bit] ? `${definitions[bit]} · 点击切换` : '保留位';
      button.innerHTML = `<span class="bit-index">${bit}</span><span class="bit-value">${on ? 1 : 0}</span>`;
      button.addEventListener('click', () => {
        value = RegisterValues.setField(value,[bit],on ? 0 : 1,32);
        render();
        bits.querySelector(`[aria-label="bit ${bit} ${definitions[bit]}"]`).focus({preventScroll:true});
      });
      bits.appendChild(button);
    }
    document.getElementById('fieldSummary').innerHTML = fields.map(field => {
      const on = Math.floor(value / 2 ** field.bit) % 2 === 1;
      return `<div class="field-card"><div><span>${field.name} <small>bit ${field.bit}</small></span><b>${on ? '1' : '0'}</b></div><p>${on ? field.on : field.off}</p><small>${field.title}</small></div>`;
    }).join('');
    status.classList.remove('error');
    const enabled = fields.filter(f => Math.floor(value / 2 ** f.bit) % 2 === 1).map(f => f.name);
    status.textContent = message || `已解码：${enabled.length ? enabled.join('、') + ' 已置 1' : 'UE、TE、RE 均为 0'}。修改掩码：${hex(value)}（相对复位值）。`;
  }
  document.getElementById('decodeButton').addEventListener('click', () => {
    try {
      const next = RegisterValues.parse(input.value,32);
      if ((next & ~definedMask) !== 0) throw new Error('输入包含保留位。本示例要求保留位为 0，请检查后重试。');
      value = next;
      render();
    } catch(error) { status.textContent = error.message; status.classList.add('error'); }
  });
  input.addEventListener('keydown', event => { if(event.key === 'Enter') document.getElementById('decodeButton').click(); });
  document.getElementById('resetButton').addEventListener('click', () => { value = 0; render('已恢复复位值：所有已定义位均为 0。'); });
  const steps = [
    ['INPUT / PDF + SVD','给分散的资料，一个统一入口。','导入参考手册、数据手册或 CMSIS-SVD。按芯片组织文件，将解析结果汇入统一结构，保留原始资料供后续查阅。','SUPPORTED INPUT','reference_manual.pdf\ndatasheet.pdf\ndevice.svd\n        ↓\n芯片 → 外设 → 寄存器 → 位域','PDF 提供规则解析与 LLM 增强路径；解析质量需人工核对。'],
    ['EXPLORE / STRUCTURED DATA','从地址到位域，不再来回翻页。','用外设树找到目标，查看基地址、寄存器偏移、访问属性与位域定义。地址空间视图帮助理解外设的整体分布。','REGISTER PATH','STM32F407\n  └─ USART6       0x40011400\n      └─ CR1      + 0x0C\n          ├─ UE   bit 13\n          ├─ TE   bit 3\n          └─ RE   bit 2','此处路径来自项目自带的 SVD 样例。'],
    ['DECODE / BITS TO MEANING','让十六进制，变成可理解的状态。','输入寄存器值，或逐项调整位域。实时换算十六进制和二进制，比较复位值，观察每一项修改落在哪个 bit。','VALUE → FIELDS','0x0000200C\n  = (1 << 13) | (1 << 3) | (1 << 2)\n\nUE = 1   串口使能\nTE = 1   发送使能\nRE = 1   接收使能','数值模拟不写入硬件，也不替代完整外设初始化。'],
    ['VERIFY / ANSWER + EVIDENCE','得到答案，也保留核对的入口。','明确的结构化事实优先查数据；复杂问题结合 PDF、JSON 与图谱检索。查看问答来源及原文，回到手册确认关键细节。','ILLUSTRATIVE QUERY','问：USART6 的基地址是多少？\n\n答：0x40011400\n依据：芯片结构化数据\n处理：唯一事实查询，无需模型生成','这是固定的流程说明；本展示页未连接实时 AI 问答。']
  ];
  const tabs = [...document.querySelectorAll('[data-step]')];
  function selectStep(index, focus = false) {
    tabs.forEach((tab,i) => { tab.setAttribute('aria-selected',String(i === index)); tab.tabIndex = i === index ? 0 : -1; });
    const [label,title,description,exampleLabel,example,note] = steps[index];
    for (const [id,text] of Object.entries({stepLabel:label,stepTitle:title,stepDescription:description,exampleLabel,stepExample:example,stepNote:note})) document.getElementById(id).textContent = text;
    document.getElementById('workflowPanel').setAttribute('aria-labelledby',tabs[index].id);
    if (focus) tabs[index].focus();
  }
  tabs.forEach((tab,index) => {
    tab.addEventListener('click', () => selectStep(index));
    tab.addEventListener('keydown', event => {
      let next;
      if(event.key === 'ArrowRight') next = (index + 1) % tabs.length;
      if(event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length;
      if(event.key === 'Home') next = 0;
      if(event.key === 'End') next = tabs.length - 1;
      if(next !== undefined) { event.preventDefault(); selectStep(next,true); }
    });
  });
  render();
  selectStep(0);
})();
