import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

// WS4: the AI statement is standing small print, not an alert card.
// The DevTools harness only asserts the text is visible; nothing checked the
// de-escalated styling, so this locks the markup, the tokens and the wording
// in CI where they cannot regress silently.

const read = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

const wxml = read('./chat.wxml');
const wxss = read('./chat.wxss');
const tokens = read('../../styles/tokens.wxss');

const noticeLine = wxml
  .split('\n')
  .findIndex((line) => line.includes('class="chat-ai-notice"'));
const messageAreaLine = wxml
  .split('\n')
  .findIndex((line) => line.includes('class="message-area"'));

describe('chat AI notice (WS4)', () => {
  it('exists as a page-level sibling, not inside the scrolling list', () => {
    expect(noticeLine).toBeGreaterThan(-1);
    expect(messageAreaLine).toBeGreaterThan(-1);
    // Rendered before the conversation, so it stays on screen regardless of scroll.
    expect(noticeLine).toBeLessThan(messageAreaLine);
    // Two-space indent means a direct child of the page root; nested markup
    // would have been swept into the drawer or the message area.
    const indent = wxml.split('\n')[noticeLine].match(/^\s*/)[0].length;
    expect(indent).toBe(2);
  });

  it('carries no alert-card chrome and no dismiss control', () => {
    const attrs = /<view([^>]*)>/.exec(wxml.slice(wxml.indexOf('chat-ai-notice') - 40)) || [];
    const tag = wxml.split('\n')[noticeLine];
    expect(tag.trim()).toBe('<view class="chat-ai-notice">');
    expect(attrs[0] || '').not.toMatch(/bindtap|catchtap/);
    expect(wxml).not.toMatch(/notice-info|notice-warning|notice\s+notice-/);
    expect(wxml).not.toMatch(/class="[^"]*chat-ai-notice[^"]*alert/);
  });

  it('uses the design tokens for size and colour instead of literals', () => {
    const block = /(\.chat-ai-notice\s*\{[^}]*)\}/.exec(wxss);
    expect(block, '.chat-ai-notice rule missing from chat.wxss').toBeTruthy();
    expect(block[1]).toMatch(/font-size:\s*var\(--wp-font-size-xs\)/);
    expect(block[1]).toMatch(/color:\s*var\(--wp-color-text-muted\)/);
    const child = /(\.chat-ai-notice \.notice-text\s*\{[^}]*)\}/.exec(wxss);
    expect(child, 'notice-text rule missing').toBeTruthy();
    expect(child[1]).toMatch(/font-size:\s*var\(--wp-font-size-xs\)/);
    expect(child[1]).toMatch(/line-height:\s*var\(--wp-font-line-base\)/);
    expect(block[1]).toMatch(/flex:\s*0 0 auto/);
    // No hard-coded px in these two rules: the tokens file is the contract.
    expect(block[1] + child[1]).not.toMatch(/font-size:\s*\d/);
  });

  it('resolves against tokens that actually exist', () => {
    // A typo'd custom property would fall back to inherited styles silently,
    // which is exactly how "12px muted small print" becomes body text.
    expect(tokens).toMatch(/--wp-font-size-xs:\s*12px\s*;/);
    expect(tokens).toMatch(/--wp-color-text-muted:/);
    expect(tokens).toMatch(/--wp-font-line-base:/);
  });

  it('keeps the disclosure wording intact', () => {
    const text = /<text class="notice-text">([^<]*)<\/text>/.exec(wxml);
    expect(text, 'notice-text element missing').toBeTruthy();
    expect(text[1]).toContain('AI 生成');
    expect(text[1]).toContain('仅供参考');
  });
});
