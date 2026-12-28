import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

// Video direct send: a video carries its own audio, so a pending video can be
// sent without accompanying text or voice. The DevTools automator drives the
// real flow (13-video-direct.js); this locks the markup, wording, guards and
// the history-restore branch in CI where they cannot regress silently.

const read = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

const wxml = read('./chat.wxml');
const jsSource = read('./chat.js');
const wxss = read('./chat.wxss');
const tokens = read('../../styles/tokens.wxss');

const VIDEO_HINT = '视频已附加，追加语音/文字或直接发送';

describe('video direct send', () => {
  it('video pending label offers direct send, image label is unchanged', () => {
    expect(wxml).toContain(`'${VIDEO_HINT}'`);
    expect(wxml).toContain("'图片已附加，随下一条文字或语音发送'");
    expect(wxml).not.toContain("'视频已附加，随下一条文字或语音发送'");
  });

  it('renders a video-only direct send button wired to handleSendPendingMedia', () => {
    expect(wxml).toMatch(/wx:if="\{\{pendingMediaType === 'video'\}\}"\s*\n\s*class="pending-media-send\s/);
    expect(wxml).toMatch(/pending-media-send[\s\S]{0,160}bindtap="handleSendPendingMedia"/);
    expect(wxml).toContain('<text>直接发送</text>');
  });

  it('handleSendPendingMedia guards on sending, video type and a pending file id', () => {
    const body = /async handleSendPendingMedia\(\) \{([\s\S]*?)\n {2}\},/.exec(jsSource);
    expect(body, 'handleSendPendingMedia missing').toBeTruthy();
    expect(body[1]).toContain('this.data.sending');
    expect(body[1]).toContain("this.data.pendingMediaType !== 'video'");
    expect(body[1]).toContain('!this.data.pendingMediaFileId');
    expect(body[1]).toContain('this.callMixedBackend(');
    expect(body[1]).toContain('this.pendingAttachmentFields()');
  });

  it('toast wording matches and stays within the 20-char toast cap', () => {
    expect(jsSource).toContain(`'${VIDEO_HINT}'`);
    expect(jsSource).not.toContain('视频已附加，请发送文字或语音一起提交');
    expect(VIDEO_HINT.length).toBeLessThanOrEqual(20);
  });

  it('history restore keeps video rows as video (no [object Object] fallback)', () => {
    const videoBranch = /if \(type === 'video'\) \{([\s\S]*?)\n {4}\}/.exec(jsSource);
    expect(videoBranch, 'video branch missing from normalizeHistoryMessage').toBeTruthy();
    expect(videoBranch[1]).toContain("content: '视频消息'");
    expect(videoBranch[1]).toMatch(/type: 'video'/);
    // The branch must sit before the generic text fallback.
    const fallbackLine = jsSource.indexOf("const textMessage = { id, role, type: 'text', content: text };");
    expect(fallbackLine).toBeGreaterThan(-1);
    expect(jsSource.indexOf("if (type === 'video') {")).toBeLessThan(fallbackLine);
  });

  it('direct send button styles use tokens and exist in the token sheet', () => {
    const block = /(\.pending-media-send\s*\{[^}]*)\}/.exec(wxss);
    expect(block, '.pending-media-send rule missing from chat.wxss').toBeTruthy();
    expect(block[1]).toMatch(/background:\s*var\(--wp-color-primary\)/);
    expect(block[1]).toMatch(/color:\s*var\(--wp-color-primary-contrast\)/);
    expect(block[1]).toMatch(/font-size:\s*var\(--wp-font-size-xs\)/);
    expect(block[1]).not.toMatch(/font-size:\s*\d/);
    // Disabled = neutral fill at full opacity, never an opacity dim
    // (docs/DESIGN_SYSTEM.md §7); the old opacity: 0.5 approach was retired.
    const disabled = /\.pending-media-send-disabled\s*\{([^}]*)\}/.exec(wxss);
    expect(disabled, '.pending-media-send-disabled rule missing from chat.wxss').toBeTruthy();
    expect(disabled[1]).toMatch(/background:\s*var\(--wp-color-neutral-200\)/);
    expect(disabled[1]).toMatch(/color:\s*var\(--wp-color-neutral-500\)/);
    expect(disabled[1]).not.toMatch(/opacity/);
    expect(tokens).toMatch(/--wp-color-primary:\s*#/);
    expect(tokens).toMatch(/--wp-color-primary-contrast:/);
    expect(tokens).toMatch(/--wp-font-size-xs:\s*12px\s*;/);
  });
});
