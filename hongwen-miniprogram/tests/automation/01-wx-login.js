// Item 1 - homepage is browse-first and login is voluntary.
//
// Review rejection reason 1 was "entry to the homepage demands phone/avatar/
// nickname authorization before the visitor can experience anything". So this
// item asserts a fresh visitor is never auto-redirected, sees the internal-use
// notice and the samples, and only reaches the backend after tapping login.
// Fully automatic against real Django.
const lib = require('./lib');

module.exports = {
  id: 1,
  key: '01-wx-login',
  title: '首页可浏览 + 自愿手机号登录',
  mode: 'auto',
  async run(mini) {
    const evidence = [];
    const notes = [];

    lib.fixture('reset-user');
    const index = await lib.guestHome(mini);
    lib.assert((await lib.currentPagePath(mini)) === 'pages/index/index', 'guest stays on the homepage');

    const scope = await index.$('.scope-notice-title');
    lib.assert(scope, 'internal-use notice rendered on the homepage');
    const scopeText = await scope.text();
    lib.assert(scopeText.includes('仅限内部员工可使用'), `internal-use wording (got "${scopeText}")`);

    // The only visible login entry is the native phone-number authorization;
    // the separate 微信登录 button and the two-button row are gone.
    lib.assert(!(await index.$('.login-btn')), 'no separate WeChat login button');
    const phoneBtn = await index.$('.phone-login-btn');
    lib.assert(phoneBtn, 'phone login button rendered');
    const phoneLabel = await phoneBtn.text();
    lib.assert(phoneLabel.includes('手机号登录'), `phone button label (got "${phoneLabel}")`);
    const phoneOpenType = await phoneBtn.attribute('open-type');
    lib.assert(phoneOpenType === 'getPhoneNumber', `phone button open-type=getPhoneNumber (got ${phoneOpenType})`);
    await lib.callPageMethod(mini, 'onPhoneLogin', { detail: { errMsg: 'getPhoneNumber:fail user deny' } });
    await lib.sleep(600);
    lib.assert(!(await lib.storageSnapshot(mini)).auth_token, 'refusing phone login creates no session');
    lib.assert((await lib.currentPagePath(mini)) === 'pages/index/index', 'refusing phone login stays on the homepage');
    const denyNotice = await (await index.$('.error-text')).text();
    lib.assert(denyNotice.includes('可重新点击「手机号登录」'), `refusal points back at the phone button (got "${denyNotice}")`);

    // No auto-login, no request: the page must still be here after a pause.
    await lib.sleep(1500);
    lib.assert((await lib.currentPagePath(mini)) === 'pages/index/index', 'homepage does not auto-redirect');
    const snap = await lib.storageSnapshot(mini);
    lib.assert(!snap.auth_token, 'no token issued before the visitor taps login');
    evidence.push(await lib.shot(mini, '01-guest-home'));
    notes.push(`guest: stays on pages/index/index, notice "${scopeText.trim()}", button "${phoneLabel.trim()}", no token stored`);

    // Login runs the silent wx.login leg (the phone flow calls it internally):
    // no profile authorization anywhere on the path.
    await lib.installProfileSpy(mini);
    await lib.callPageMethod(mini, 'doLogin');
    const chat = await lib.waitFor(
      async () => {
        const c = await mini.currentPage();
        return c && c.path === 'pages/chat/chat' ? c : null;
      },
      { timeout: 30000, label: 'login -> chat' }
    );
    await lib.waitForData(chat, (d) => Boolean(d.currentSessionId), { timeout: 20000, label: 'chat bootstrap' });
    lib.assert((await lib.profileCallCount(mini)) === 0, 'wx.getUserProfile never called during login');
    await mini.restoreWxMethod('getUserProfile');
    evidence.push(await lib.shot(mini, '01-chat-after-login'));
    notes.push(`doLogin: wx.login -> /auth/wx_login -> chat, session_id=${await chat.data('currentSessionId')}, getUserProfile calls=0`);

    // A stored session means this device already chose to log in: entering chat
    // without a tap is expected for returning users.
    await mini.reLaunch('/pages/index/index');
    const chat2 = await lib.waitFor(
      async () => {
        const c = await mini.currentPage();
        return c && c.path === 'pages/chat/chat' ? c : null;
      },
      { timeout: 30000, label: 'returning user auto-enter' }
    );
    await lib.waitForData(chat2, (d) => Boolean(d.currentSessionId), { timeout: 20000, label: 'returning bootstrap' });
    notes.push('returning user (stored token): homepage enters chat without any popup');

    // After logout the homepage must stay browseable, not re-login silently.
    await mini.reLaunch('/pages/index/index?loggedOut=1');
    const outPage = await mini.currentPage();
    await lib.waitForData(
      outPage,
      (d) => d.loggedOut === true && d.loading === false,
      { timeout: 15000, label: 'logged-out homepage' }
    );
    lib.assert((await lib.currentPagePath(mini)) === 'pages/index/index', 'logged-out visitor stays on the homepage');
    lib.assert(await outPage.$('.scope-notice-title'), 'internal-use notice still rendered after logout');
    evidence.push(await lib.shot(mini, '01-logged-out-home'));
    notes.push('loggedOut=1: stays on the browseable homepage, no auto re-login');

    return { status: 'PASS', evidence, notes };
  },
};
