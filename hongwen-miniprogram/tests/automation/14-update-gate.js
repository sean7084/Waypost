// Item 14 - forced-update gate wiring.
//
// Verifies the two update layers from the client side:
//   1. /client-config answers anonymously with {min_version, force_update,
//      latest_version} and app.updateManager was wired at launch (wx.getUpdateManager);
//   2. when globalData.versionBlocked is set (backend min_version gate), the
//      blocking modal is shown and confirm leads to applyUpdate or re-open steps;
//   3. a blocked page's onShow re-shows the modal.
const lib = require('./lib');

module.exports = {
  id: 14,
  key: '14-update-gate',
  title: '强制更新（client-config + 阻断弹窗）',
  mode: 'devtools',
  run: async (mini) => {
    const notes = [];
    const evidence = [];

    // Normalize to the guest homepage with the default (empty) policy.
    await lib.guestHome(mini);

    // 1) anonymous client-config contract through the app's own module instance.
    const configProbe = await mini.evaluate(async () => {
      const api = require('utils/api');
      const app = getApp();
      const config = await api.getClientConfig();
      return {
        config,
        updateManager: Boolean(app && app.updateManager),
        versionBlocked: Boolean(app && app.globalData && app.globalData.versionBlocked),
      };
    });
    lib.assert(configProbe.config && typeof configProbe.config === 'object', 'client-config returns an object');
    ['min_version', 'force_update', 'latest_version'].forEach((key) => {
      lib.assert(Object.prototype.hasOwnProperty.call(configProbe.config, key), `client-config has ${key}`);
    });
    lib.assert(configProbe.updateManager, 'app.updateManager wired at launch (wx.getUpdateManager)');
    lib.assert(configProbe.versionBlocked === false, 'default DB policy does not block the client');
    notes.push(`client-config anonymous: ${JSON.stringify(configProbe.config)}; updateManager wired; not blocked`);

    // 2) blocked modal path: spy on wx.showModal, set the flag, call the modal.
    const modalProbe = await mini.evaluate(() => {
      const app = getApp();
      const calls = [];
      const original = wx.showModal;
      wx.showModal = (options) => {
        calls.push({ title: options.title, content: options.content, showCancel: options.showCancel });
        if (typeof options.success === 'function') options.success({ confirm: true, cancel: false });
      };
      try {
        app.globalData.versionBlocked = true;
        app.showVersionBlockedModal();
      } finally {
        wx.showModal = original;
        app.globalData.versionBlocked = false;
      }
      return calls;
    });
    lib.assert(modalProbe.length >= 2, `blocked modal shown then follow-up instructions (calls=${modalProbe.length})`);
    lib.assert(modalProbe[0].title === '版本过低', `first modal title is 版本过低 (got "${modalProbe[0].title}")`);
    lib.assert(modalProbe[0].showCancel === false, 'blocked modal cannot be cancelled');
    lib.assert(modalProbe[1].content.includes('重新搜索打开'), 'confirm without a ready package explains re-open steps');
    notes.push(`blocked modal: ${JSON.stringify(modalProbe)}`);

    // 3) page gate: a blocked page's onShow re-triggers the modal.
    const pageGate = await mini.evaluate(() => {
      const pages = getCurrentPages();
      const page = pages[pages.length - 1];
      const app = getApp();
      let modalCalls = 0;
      const original = wx.showModal;
      wx.showModal = (options) => {
        modalCalls += 1;
        if (typeof options.success === 'function') options.success({ confirm: true, cancel: false });
      };
      try {
        app.globalData.versionBlocked = true;
        page.onShow();
      } finally {
        wx.showModal = original;
        app.globalData.versionBlocked = false;
      }
      return { modalCalls, path: page.route || page.path || '' };
    });
    lib.assert(pageGate.modalCalls >= 1, 'blocked page onShow re-shows the version modal');
    notes.push(`page ${pageGate.path} onShow blocked -> modal calls=${pageGate.modalCalls}`);

    evidence.push(await lib.shot(mini, '14-update-gate'));
    return { status: 'PASS', evidence, notes };
  },
};
