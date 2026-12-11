import { describe, it, expect } from 'vitest';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { resolveChatHeaderMetrics } = require('./header-metrics.js');

// Ported from the grafted client's src/utils/chatHeaderMetrics.test.js.
describe('resolveChatHeaderMetrics', () => {
  it('uses the larger top inset source and applies upward tuning', () => {
    expect(
      resolveChatHeaderMetrics({
        screenTop: 98,
        statusBarHeight: 47,
        headerTopInsetExtraPx: -48,
        headerHeightExtraPx: 4,
        menuButton: { height: 32 },
      })
    ).toEqual({ headerTopInset: 50, headerContentHeight: 48, menuPanelTop: 98 });
  });

  it('falls back to safe area top when status bar height is unavailable', () => {
    expect(resolveChatHeaderMetrics({ safeAreaTop: 47, headerHeightExtraPx: 0 })).toEqual({
      headerTopInset: 47,
      headerContentHeight: 44,
      menuPanelTop: 91,
    });
  });

  it('centres the header content on the reported capsule', () => {
    // Notch profile: 47px status bar, capsule occupying y 48..80.
    expect(
      resolveChatHeaderMetrics({ statusBarHeight: 47, menuButton: { height: 32, top: 48 } })
    ).toEqual({ headerTopInset: 47, headerContentHeight: 34, menuPanelTop: 81 });
    // Non-notch profile: 20px status bar, capsule y 24..54.
    expect(
      resolveChatHeaderMetrics({ statusBarHeight: 20, menuButton: { height: 30, top: 24 } })
    ).toEqual({ headerTopInset: 20, headerContentHeight: 38, menuPanelTop: 58 });

    // In both cases the content box [inset, inset + height] is centred on the
    // capsule centre, which is what puts the hamburger and title on its line.
    const notch = resolveChatHeaderMetrics({ statusBarHeight: 47, menuButton: { height: 32, top: 48 } });
    expect(notch.headerTopInset + notch.headerContentHeight / 2).toBe(48 + 32 / 2);
  });

  it('never shrinks the header below the capsule', () => {
    // A capsule flush against the status bar leaves no room to centre on, so the
    // capsule height itself is the floor.
    expect(
      resolveChatHeaderMetrics({ statusBarHeight: 48, menuButton: { height: 32, top: 48 } })
    ).toEqual({ headerTopInset: 48, headerContentHeight: 32, menuPanelTop: 80 });
  });

  it('ignores an inflated screenTop when the capsule rect is known (iOS)', () => {
    // iOS preview / remote debug reports screenTop including the native nav bar
    // region; trusting it pushed the custom bar ~40pt below the capsule.
    const m = resolveChatHeaderMetrics({
      screenTop: 98,
      statusBarHeight: 54,
      menuButton: { height: 32, top: 59 },
    });
    expect(m).toEqual({ headerTopInset: 59, headerContentHeight: 32, menuPanelTop: 91 });
    expect(m.headerTopInset + m.headerContentHeight / 2).toBe(59 + 32 / 2);
  });

  it('does not allow negative header height extras', () => {
    expect(
      resolveChatHeaderMetrics({ screenTop: 20, headerHeightExtraPx: -12, menuButton: { height: 32 } })
        .headerContentHeight
    ).toBe(44);
  });

  it('falls back to safeAreaInsets.top before safeArea.top', () => {
    expect(resolveChatHeaderMetrics({ safeAreaInsetTop: 44, safeAreaTop: 20 }).headerTopInset).toBe(44);
  });

  it('defaults to a 44px header with no capsule measurement', () => {
    expect(resolveChatHeaderMetrics()).toEqual({ headerTopInset: 0, headerContentHeight: 44, menuPanelTop: 44 });
  });
});