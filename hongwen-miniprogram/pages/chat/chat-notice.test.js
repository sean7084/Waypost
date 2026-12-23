import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

// The standing AI banner above the conversation was removed by operator
// request; the per-bubble 「AI生成」 tag is the remaining disclosure in chat
// (the guest homepage keeps its own AI notice above the sample Q&A). This
// locks both halves so neither regresses silently.

const read = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

const chatWxml = read('./chat.wxml');
const chatWxss = read('./chat.wxss');
const messageListWxml = read('../../components/message-list/message-list.wxml');
const indexWxml = read('../index/index.wxml');

describe('chat AI disclosure (no banner, per-bubble label)', () => {
  it('chat page carries no standing AI banner', () => {
    expect(chatWxml).not.toContain('chat-ai-notice');
    expect(chatWxml).not.toContain('本服务内容由 AI 生成');
    expect(chatWxss).not.toContain('.chat-ai-notice');
  });

  it('assistant bubbles keep the per-message AI label', () => {
    expect(messageListWxml).toContain('ai-generated-tag');
    expect(messageListWxml).toContain('>AI生成<');
    // The label is rendered per message row, not as a page-level notice.
    expect(chatWxml).toContain('<message-list');
  });

  it('the guest homepage keeps its own AI notice above the samples', () => {
    expect(indexWxml).toContain('home-ai-notice');
    expect(indexWxml).toContain('{{aiNotice}}');
  });
});
