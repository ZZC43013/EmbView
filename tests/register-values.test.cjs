const { test } = require('node:test');
const assert = require('node:assert/strict');
const values = require('../frontend/register-values.js');
test('decode full unsigned 32 bit values without signed overflow', () => {
  assert.equal(values.parse('0xFFFFFFFF', 32), 4294967295);
  assert.equal(values.setField(0, [0,31], 4294967295,32), 4294967295);
  assert.equal(values.setField(0, [31,31], 1,32), 2147483648);
  assert.equal(values.setField(4294967295,[31,31],0,32),2147483647);
});
test('field edits preserve adjacent bits and handle reversed ranges', () => {
  assert.equal(values.setField(0xA5,[3,0],3,8),0xA3);
  assert.equal(values.setField(0xA5,[4,7],3,8),0x35);
});
test('invalid input and overflow are rejected rather than truncated', () => {
  for(const input of ['', '-1','1.5','0x','1e3','256']) assert.throws(()=>values.parse(input,8));
  assert.throws(()=>values.setField(0,[0,3],16,8));
  assert.throws(()=>values.setField(0,[0,8],1,8));
});
