// Custom navigation-bar metrics for the chat page.
//
// Port of the grafted client's src/utils/chatHeaderMetrics.js. The chat page
// draws its own header (hamburger + title) because the native navigation bar
// cannot host a drawer trigger, so it has to reproduce the status-bar inset and
// the capsule-button height itself.
// Breathing room assumed above/below the capsule when WeChat does not report its
// vertical position (older base libraries, or a stub without `top`).
const CAPSULE_FALLBACK_GAP = 6;

function resolveChatHeaderMetrics({
  screenTop = 0,
  statusBarHeight = 0,
  safeAreaInsetTop = 0,
  safeAreaTop = 0,
  menuButton = null,
  headerTopInsetExtraPx = 0,
  headerHeightExtraPx = 0,
} = {}) {
  const resolvedScreenTop = Number(screenTop) || 0;
  const resolvedStatusBarHeight = Number(statusBarHeight || safeAreaInsetTop || safeAreaTop) || 0;
  const headerTopInsetExtra = Number(headerTopInsetExtraPx) || 0;
  const headerHeightExtra = Math.max(0, Number(headerHeightExtraPx) || 0);

  let headerTopInset = Math.max(resolvedScreenTop, resolvedStatusBarHeight) + headerTopInsetExtra;

  let headerContentHeight = 44 + headerHeightExtra;

  if (menuButton && menuButton.height) {
    const buttonHeight = Number(menuButton.height) || 32;
    const buttonTop = Number(menuButton.top);
    if (Number.isFinite(buttonTop)) {
      // Some iOS builds report screenTop including the native navigation-bar
      // region, which would push the custom bar a whole nav bar below the
      // capsule (invisible in the simulator, where screenTop is 0). The capsule
      // rect is authoritative for where the bar must sit; never start above the
      // status bar.
      headerTopInset = Math.max(resolvedStatusBarHeight, Math.min(headerTopInset, buttonTop));
    }
    // The header content box spans [inset, inset + height] (its padding is
    // symmetric), so making its centre equal the capsule centre is enough to
    // put the hamburger and the title on the same line as the native capsule.
    const capsuleCentre = Number.isFinite(buttonTop)
      ? buttonTop + buttonHeight / 2
      : headerTopInset + CAPSULE_FALLBACK_GAP + buttonHeight / 2;
    headerContentHeight =
      Math.max(Math.ceil((capsuleCentre - headerTopInset) * 2), buttonHeight) + headerHeightExtra;
  }

  const menuPanelTop = headerTopInset + headerContentHeight;

  return { headerTopInset, headerContentHeight, menuPanelTop };
}

// Read the insets from the native runtime. getWindowInfo is the modern API;
// getSystemInfoSync is the fallback for older base libraries.
function readWindowMetrics() {
  const metrics = { screenTop: 0, statusBarHeight: 0, safeAreaInsetTop: 0, safeAreaTop: 0, menuButton: null };
  try {
    const info = typeof wx.getWindowInfo === 'function' ? wx.getWindowInfo() : wx.getSystemInfoSync();
    metrics.screenTop = Number((info && info.screenTop) || 0) || 0;
    metrics.statusBarHeight = Number((info && info.statusBarHeight) || 0) || 0;
    metrics.safeAreaInsetTop = Number((info && info.safeAreaInsets && info.safeAreaInsets.top) || 0) || 0;
    metrics.safeAreaTop = Number((info && info.safeArea && info.safeArea.top) || 0) || 0;
  } catch (_e) {
    metrics.statusBarHeight = 0;
  }
  try {
    metrics.menuButton =
      typeof wx.getMenuButtonBoundingClientRect === 'function' ? wx.getMenuButtonBoundingClientRect() : null;
  } catch (_e) {
    metrics.menuButton = null;
  }
  return metrics;
}

module.exports = { resolveChatHeaderMetrics, readWindowMetrics };