// Item 11 - custom navigation bar on a notch device. Mocking the sync wx APIs
// (getWindowInfo / getMenuButtonBoundingClientRect) returns {} on base library
// 3.18.0, so we stub the header-metrics source (utils/header-metrics.readWindowMetrics)
// with controlled notch metrics, recompute applyHeaderMetrics, and assert the
// status-bar inset, the capsule-centred header height, the drawer top and that
// the hamburger/title really land on the capsule's line. Real-device capsule
// alignment stays MANUAL.
const lib = require('./lib');

async function stubMetrics(mini, metrics) {
  await mini.evaluate((m) => {
    const hm = require('utils/header-metrics');
    hm.__origRead = hm.readWindowMetrics;
    hm.readWindowMetrics = () => m;
  }, metrics);
}

async function restoreMetrics(mini) {
  await mini.evaluate(() => {
    const hm = require('utils/header-metrics');
    if (hm.__origRead) {
      hm.readWindowMetrics = hm.__origRead;
      delete hm.__origRead;
    }
  });
}

module.exports = {
  id: 11,
  key: '11-header',
  title: '刘海屏自定义导航栏 / 胶囊对齐 / 抽屉顶部',
  mode: 'mock',
  async run(mini) {
    const evidence = [];
    const notes = [];
    const chat = await lib.gotoChat(mini);
    const call = (m, ...a) => lib.callPageMethod(mini, m, ...a);

    // Vertical centre of an element, in page px.
    async function centreY(selector) {
      const el = await chat.$(selector);
      lib.assert(el, `${selector} rendered`);
      const top = Number((await el.offset()).top);
      const height = parseFloat((await el.size()).height);
      return top + height / 2;
    }

    // Notch profile: 47px status bar, capsule spanning y 48..80 (centre 64).
    await stubMetrics(mini, {
      screenTop: 0,
      statusBarHeight: 47,
      safeAreaInsetTop: 47,
      safeAreaTop: 47,
      menuButton: { height: 32, width: 80, top: 48, bottom: 80, left: 281, right: 361 },
    });
    await call('applyHeaderMetrics');
    const inset = await chat.data('headerTopInset');
    const height = await chat.data('headerContentHeight');
    const panelTop = await chat.data('menuPanelTop');
    // height = max(ceil(2*(64-47)), 32) = 34; menuPanelTop = 47 + 34 = 81.
    lib.assert(inset === 47, `notch headerTopInset=47 (got ${inset})`);
    lib.assert(height === 34, `notch headerContentHeight=34 capsule-centred (got ${height})`);
    lib.assert(panelTop === 81, `notch menuPanelTop=81 (got ${panelTop})`);

    // The hamburger and the title must sit on the capsule's line - that is what
    // reads as "not level with the nav bar" on device.
    const capsuleCentre = 48 + 32 / 2;
    const triggerCentre = await centreY('.menu-trigger');
    const titleCentre = await centreY('.chat-header-title');
    lib.assert(
      Math.abs(triggerCentre - capsuleCentre) <= 1,
      `hamburger centred on capsule (got ${triggerCentre}, want ${capsuleCentre})`
    );
    lib.assert(
      Math.abs(titleCentre - capsuleCentre) <= 1,
      `title centred on capsule (got ${titleCentre}, want ${capsuleCentre})`
    );
    evidence.push(await lib.shot(mini, '11-notch-header'));
    notes.push(
      `notch metrics: statusBar=47, capsule 48..80 -> inset=${inset}, height=${height}, panelTop=${panelTop}; ` +
        `centres hamburger=${triggerCentre}, title=${titleCentre}, capsule=${capsuleCentre}`
    );

    // Drawer and mask start BELOW the header, so the title is never covered.
    await call('toggleMenu');
    await lib.waitForData(chat, (d) => d.menuOpen, { timeout: 10000, label: 'drawer open' });
    const drawer = await chat.$('.sidebar-drawer');
    const drawerStyle = await drawer.attribute('style');
    lib.assert(/top:\s*81px/.test(drawerStyle), `drawer top follows menuPanelTop (style="${drawerStyle}")`);
    const mask = await chat.$('.sidebar-mask');
    const maskStyle = await mask.attribute('style');
    lib.assert(/top:\s*81px/.test(maskStyle), `mask top follows menuPanelTop (style="${maskStyle}")`);
    const drawerTop = Number((await drawer.offset()).top);
    lib.assert(
      Math.abs(drawerTop - (inset + height)) <= 1,
      `drawer starts at the header bottom (got ${drawerTop}, want ${inset + height})`
    );
    evidence.push(await lib.shot(mini, '11-notch-drawer'));
    await call('closeMenu');
    notes.push(`drawer alignment: drawer style="${drawerStyle}", mask style="${maskStyle}", drawer top=${drawerTop}`);

    // Adaptivity: a shorter status bar + smaller capsule recomputes correctly.
    await stubMetrics(mini, {
      screenTop: 0,
      statusBarHeight: 20,
      safeAreaInsetTop: 20,
      safeAreaTop: 20,
      menuButton: { height: 30, width: 78, top: 24, bottom: 54, left: 283, right: 361 },
    });
    await call('applyHeaderMetrics');
    const inset2 = await chat.data('headerTopInset');
    const height2 = await chat.data('headerContentHeight');
    const panelTop2 = await chat.data('menuPanelTop');
    // height = max(ceil(2*(39-20)), 30) = 38; panelTop = 20 + 38 = 58.
    lib.assert(
      inset2 === 20 && height2 === 38 && panelTop2 === 58,
      `non-notch profile recomputes (got inset=${inset2}, height=${height2}, panelTop=${panelTop2})`
    );
    const smallCentre = 24 + 30 / 2;
    const triggerCentre2 = await centreY('.menu-trigger');
    lib.assert(
      Math.abs(triggerCentre2 - smallCentre) <= 1,
      `non-notch hamburger centred (got ${triggerCentre2}, want ${smallCentre})`
    );
    notes.push(`adaptivity: statusBar=20, capsule 24..54 -> inset=${inset2}, height=${height2}, panelTop=${panelTop2}, hamburger centre=${triggerCentre2}`);

    // iOS preview / remote-debug profile: screenTop is inflated by the native
    // nav bar region. The capsule rect must win, or the bar sits a nav bar low.
    await stubMetrics(mini, {
      screenTop: 98,
      statusBarHeight: 54,
      safeAreaInsetTop: 54,
      safeAreaTop: 54,
      menuButton: { height: 32, width: 80, top: 59, bottom: 91, left: 281, right: 361 },
    });
    await call('applyHeaderMetrics');
    const inset3 = await chat.data('headerTopInset');
    const height3 = await chat.data('headerContentHeight');
    const panelTop3 = await chat.data('menuPanelTop');
    lib.assert(
      inset3 === 59 && height3 === 32 && panelTop3 === 91,
      `inflated screenTop ignored on iOS profile (got inset=${inset3}, height=${height3}, panelTop=${panelTop3})`
    );
    const iosCentre = 59 + 32 / 2;
    const triggerCentre3 = await centreY('.menu-trigger');
    lib.assert(
      Math.abs(triggerCentre3 - iosCentre) <= 1,
      `iOS-profile hamburger centred on capsule (got ${triggerCentre3}, want ${iosCentre})`
    );
    evidence.push(await lib.shot(mini, '11-ios-inflated-screentop'));
    notes.push(`iOS inflated screenTop=98: inset=${inset3}, height=${height3}, panelTop=${panelTop3}, hamburger centre=${triggerCentre3} (capsule centre ${iosCentre})`);

    await restoreMetrics(mini);
    await call('applyHeaderMetrics');
    notes.push('MANUAL(真机): 刘海屏/胶囊按钮实际不遮挡标题、抽屉顶部对齐需真机扫码目视确认。');

    return { status: 'PASS', evidence, notes, manual: ['真机刘海屏胶囊对齐目视确认'] };
  },
};
