// Item 12 - the two review-rejection fixes, asserted end to end.
//
// Reason 1: nothing may be demanded of a visitor before they have browsed. So
// the homepage must state the internal-use scope, render the intro and the
// sample Q&A with no session and no popup, and keep login voluntary.
// Reason 2: AI-generated pages need a prominent label, not only a per-message
// chip. So the chat page carries a standing notice and the samples keep the
// per-bubble 「AI生成」 tag.
const lib = require('./lib');

module.exports = {
  id: 12,
  key: '12-compliance',
  title: '审核合规：内部范围说明 + 先浏览后登录 + AI 生成显著标识',
  mode: 'auto',
  async run(mini) {
    const evidence = [];
    const notes = [];

    // --- guest homepage -----------------------------------------------------
    lib.fixture('reset-user');
    const index = await lib.guestHome(mini);

    const scopeTitle = await (await index.$('.scope-notice-title')).text();
    lib.assert(scopeTitle.includes('仅限内部员工可使用'), `scope notice (got "${scopeTitle}")`);

    const scopeSub = await (await index.$('.scope-notice-sub')).text();
    lib.assert(scopeSub.includes('浏览'), `scope sub-notice tells visitors they may browse first (got "${scopeSub}")`);

    const homeAi = await (await index.$('.home-ai-notice')).text();
    lib.assert(homeAi.includes('AI 生成'), `homepage AI notice (got "${homeAi}")`);

    // Login is a button, not a gate: browsing alone must neither create a
    // session nor send the visitor anywhere.
    const loginBtn = await index.$('.login-btn');
    lib.assert(loginBtn, 'login is offered as a button on the homepage');
    lib.assert(!(await lib.storageSnapshot(mini)).auth_token, 'browsing the homepage creates no session');

    // The two voluntary login options are one row of equal controls.
    const phoneBtn = await index.$('.phone-login-btn');
    lib.assert(phoneBtn, 'phone login offered as a second option');
    const wechatSize = await loginBtn.size();
    const phoneSize = await phoneBtn.size();
    lib.assert(
      Math.abs(parseFloat(wechatSize.height) - parseFloat(phoneSize.height)) <= 1,
      `login buttons are the same height (got ${wechatSize.height} vs ${phoneSize.height})`
    );
    lib.assert(
      Math.abs(parseFloat(wechatSize.width) - parseFloat(phoneSize.width)) <= 1,
      `login buttons are the same width (got ${wechatSize.width} vs ${phoneSize.width})`
    );
    const row = await index.$('.login-actions');
    lib.assert(row, 'login options share one row');
    const rowWidth = parseFloat((await row.size()).width);
    lib.assert(
      parseFloat(wechatSize.width) > rowWidth * 0.4 && parseFloat(phoneSize.width) > rowWidth * 0.4,
      `both buttons fill the row (got ${wechatSize.width} and ${phoneSize.width} of ${rowWidth})`
    );
    const wechatOffset = await loginBtn.offset();
    const phoneOffset = await phoneBtn.offset();
    lib.assert(
      Math.abs(Number(wechatOffset.top) - Number(phoneOffset.top)) <= 1,
      `login buttons sit on the same line (got ${wechatOffset.top} vs ${phoneOffset.top})`
    );

    // Browsing must not raise any authorization or confirmation dialog.
    await mini.mockWxMethod(
      'showModal',
      "function(){ var app = getApp(); app.__modalCalls = (app.__modalCalls || 0) + 1; return { confirm: false, cancel: true, errMsg: 'showModal:fail spy' }; }"
    );
    await lib.sleep(800);
    const modalCalls = await mini.evaluate(() => Number(getApp().__modalCalls || 0));
    lib.assert(modalCalls === 0, `no dialog while browsing the homepage (got ${modalCalls})`);
    await mini.restoreWxMethod('showModal');

    // Sample Q&A renders offline and carries the AI label per answer.
    const sampleList = await index.$('.sample-messages');
    lib.assert(sampleList, 'sample conversation rendered on the homepage');
    const sampleTags = await sampleList.$$('.ai-generated-tag');
    lib.assert(sampleTags.length >= 2, `sample answers labelled AI生成 (got ${sampleTags.length})`);
    evidence.push(await lib.shot(mini, '12-guest-home-compliance'));
    notes.push(
      `guest homepage: notice "${scopeTitle.trim()}", AI notice "${homeAi.trim()}", ${sampleTags.length} sample AI labels, 0 dialogs`
    );

    // --- chat page ----------------------------------------------------------
    const chat = await lib.gotoChat(mini);

    const chatAi = await (await chat.$('.chat-ai-notice')).text();
    lib.assert(chatAi.includes('AI 生成') && chatAi.includes('仅供参考'), `chat AI notice (got "${chatAi}")`);

    // The notice is standing content, so it must survive opening the drawer.
    await lib.callPageMethod(mini, 'toggleMenu');
    await lib.waitForData(chat, (d) => d.menuOpen === true, { timeout: 10000, label: 'drawer open' });
    lib.assert(await chat.$('.chat-ai-notice'), 'chat AI notice still present with the drawer open');
    await lib.callPageMethod(mini, 'closeMenu');
    await lib.waitForData(chat, (d) => d.menuOpen === false, { timeout: 10000, label: 'drawer closed' });

    const messageArea = await chat.$('.message-area');
    lib.assert(messageArea, 'conversation rendered after bootstrap');
    const chatTags = await messageArea.$$('.ai-generated-tag');
    lib.assert(chatTags.length >= 1, `assistant bubbles keep the per-message AI label (got ${chatTags.length})`);
    evidence.push(await lib.shot(mini, '12-chat-ai-notice'));
    notes.push(`chat page: standing notice "${chatAi.trim()}" + ${chatTags.length} per-bubble AI labels`);

    return { status: 'PASS', evidence, notes };
  },
};
