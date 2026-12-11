import { describe, it, expect } from 'vitest';
import { createRequire } from 'node:module';

// The homepage content is what lets a WeChat reviewer experience the service
// before logging in, so it must stay static data: no wx, no network.
const require = createRequire(import.meta.url);
const samples = require('./samples.js');

describe('homepage static content', () => {
  it('loads without a wx global', () => {
    expect(globalThis.wx).toBeUndefined();
    expect(samples.SCOPE_TITLE).toBeTruthy();
  });

  it('states the internal-use scope in the exact reviewed wording', () => {
    expect(samples.SCOPE_TITLE).toBe('仅限内部员工可使用');
    expect(samples.SCOPE_SUB).toContain('浏览');
  });

  it('carries an AI-generated notice with equivalent wording', () => {
    expect(samples.AI_NOTICE).toContain('AI 生成');
    expect(samples.AI_NOTICE).toContain('仅供参考');
  });

  it('describes the three advertised capabilities', () => {
    expect(samples.FEATURES.map((f) => f.title)).toEqual(['设备排障', '知识问答', '语音助手']);
    samples.FEATURES.forEach((f) => expect(f.desc.length).toBeGreaterThan(0));
  });

  it('provides a sample conversation message-list can render', () => {
    expect(samples.SAMPLE_MESSAGES.length).toBeGreaterThanOrEqual(4);
    expect(samples.SAMPLE_MESSAGES[0].role).toBe('user');
    samples.SAMPLE_MESSAGES.forEach((m) => {
      expect(m.type).toBe('text');
      expect(typeof m.content).toBe('string');
      expect(m.content.length).toBeGreaterThan(0);
    });
    const answers = samples.SAMPLE_MESSAGES.filter((m) => m.role === 'assistant');
    expect(answers.length).toBeGreaterThanOrEqual(2);
    const ids = samples.SAMPLE_MESSAGES.map((m) => m.id);
    expect(new Set(ids).size).toBe(ids.length);
  });
});
