// Item 3 - phone authorization is an optional row inside the session drawer.
//
// It used to be a banner shown the moment the chat page opened, which is what
// review rejection reason 1 called out. The row is now behind the menu and the
// native popup offers 允许/拒绝, so refusing must leave the chat untouched. The
// popup itself cannot be driven, so we (a) exercise the real backend branch with
// a fake code and (b) mock the network for the success branch.
const lib = require('./lib');

module.exports = {
  id: 3,
  key: '03-phone',
  title: '侧边栏可选手机号授权 (getPhoneNumber -> get-phone)',
  mode: 'mock',
  async run(mini) {
    const evidence = [];
    const notes = [];

    await mini.evaluate(() => wx.removeStorageSync('has_phone'));
    const chat = await lib.gotoChat(mini);
    await chat.setData({ hasPhone: false });

    lib.assert(!(await chat.$('.phone-btn')), 'no phone banner on the chat surface');
    lib.assert(!(await chat.$('.sidebar-phone-btn')), 'phone row hidden while the drawer is closed');

    await lib.callPageMethod(mini, 'toggleMenu');
    await lib.waitForData(chat, (d) => d.menuOpen === true, { timeout: 10000, label: 'drawer open' });
    const btn = await chat.$('.sidebar-phone-btn');
    lib.assert(btn, 'phone row rendered inside the drawer when hasPhone=false');
    const openType = await btn.attribute('open-type');
    lib.assert(openType === 'getPhoneNumber', `button open-type=getPhoneNumber (got ${openType})`);

    // Same width as the sibling rows, so the footer does not read as a narrower
    // block inside the drawer.
    const action = await chat.$('.sidebar-action');
    lib.assert(action, '新对话 row rendered as the width reference');
    const phoneWidth = parseFloat((await btn.size()).width);
    const actionWidth = parseFloat((await action.size()).width);
    lib.assert(
      Math.abs(phoneWidth - actionWidth) <= 1,
      `phone row matches the sibling row width (got ${phoneWidth}, want ${actionWidth})`
    );
    evidence.push(await lib.shot(mini, '03-phone-row-in-drawer'));

    // Refusing is a supported answer: nothing may change.
    await lib.callPageMethod(mini, 'onGetPhoneNumber', { detail: { errMsg: 'getPhoneNumber:fail user deny' } });
    await lib.sleep(500);
    lib.assert((await chat.data('hasPhone')) === false, 'hasPhone stays false after the visitor refuses');
    notes.push(`chat surface has no phone banner; row lives in the drawer and is ${phoneWidth}px wide like its siblings; refusing keeps hasPhone=false`);

    // (a) Real backend branch: a fake code is refused by WeChat getuserphonenumber.
    const backend = await mini.evaluate(async () => {
      const api = require('utils/api');
      try {
        const ok = await api.getPhone({ code: 'automator-fake-phone-code' });
        return { unexpectedSuccess: ok };
      } catch (e) {
        return { statusCode: e.statusCode || 0, detail: (e.data && e.data.detail) || e.message };
      }
    });
    lib.assert(
      backend.statusCode === 400 || backend.statusCode === 500,
      `backend get-phone refuses fake code (got ${JSON.stringify(backend)})`
    );
    notes.push(`real backend branch: /auth/get-phone fake code -> HTTP ${backend.statusCode} "${backend.detail}"`);

    await lib.callPageMethod(mini, 'onGetPhoneNumber', { detail: { errMsg: 'getPhoneNumber:ok', code: 'automator-fake-phone-code' } });
    await lib.sleep(1500);
    lib.assert((await chat.data('hasPhone')) === false, 'hasPhone stays false after backend refusal');

    // (b) Mock success branch: intercept the get-phone request only.
    await mini.mockWxMethod('request', function (opts) {
      if (String(opts.url).indexOf('/auth/get-phone') >= 0) {
        return { statusCode: 200, data: { status: 'success', phone: '13800138000' } };
      }
      return { statusCode: 200, data: {} };
    });
    await lib.callPageMethod(mini, 'onGetPhoneNumber', { detail: { errMsg: 'getPhoneNumber:ok', code: 'mock-ok-code' } });
    await lib.waitForData(chat, (d) => d.hasPhone === true, { timeout: 10000, label: 'hasPhone=true after mock success' });
    const stored = await mini.evaluate(() => wx.getStorageSync('has_phone'));
    lib.assert(stored === true, 'has_phone persisted to storage');
    await mini.restoreWxMethod('request');
    lib.assert(!(await chat.$('.sidebar-phone-btn')), 'phone row hidden once hasPhone=true');
    evidence.push(await lib.shot(mini, '03-phone-success'));
    notes.push('mock success branch: getPhoneNumber:ok -> get-phone 200 -> hasPhone=true, has_phone stored, row hidden');
    notes.push('MANUAL(真机): 原生手机号授权弹窗不可驱动，需真机扫码在抽屉内点击该行验证真实 code 换取手机号与拒绝路径。');

    await lib.callPageMethod(mini, 'closeMenu');
    return { status: 'PASS', evidence, notes, manual: ['真机抽屉内手机号授权弹窗 -> 允许/拒绝两条路径'] };
  },
};
