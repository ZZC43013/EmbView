/** Pure arithmetic for the 1–32 bit register simulator. No hardware writes. */
const RegisterValues = (() => {
  function max(width) {
    if (!Number.isInteger(width) || width < 1 || width > 32) throw new Error('当前模拟器支持 1～32 位寄存器');
    return 2 ** width - 1;
  }
  function parse(text, width) {
    const raw = String(text).trim();
    if (!/^(?:0x[0-9a-f]+|[0-9]+)$/i.test(raw)) throw new Error('请输入十六进制（0x 开头）或十进制整数');
    const value = Number(raw);
    if (!Number.isSafeInteger(value) || value > max(width)) throw new Error(`数值超出 ${width} 位范围`);
    return value;
  }
  function setField(current, bits, value, width) {
    const limit = max(Number(width || 32));
    const low = Math.min(...bits), high = Math.max(...bits);
    if (!Number.isInteger(low) || !Number.isInteger(high) || low < 0 || high >= Number(width || 32)) throw new Error('位域范围无效');
    const fieldMax = 2 ** (high - low + 1) - 1;
    if (!Number.isInteger(value) || value < 0 || value > fieldMax) throw new Error('位域值超出范围');
    const scale = 2 ** low;
    const previous = Math.floor(current / scale) % (fieldMax + 1);
    return (current - previous * scale + value * scale) % (limit + 1);
  }
  return { parse, setField };
})();
if (typeof module !== 'undefined') module.exports = RegisterValues;
