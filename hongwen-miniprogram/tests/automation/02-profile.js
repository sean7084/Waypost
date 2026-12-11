// Item 2 - avatar/nickname authorization is gone.
//
// Review rejection reason 1 named 头像/昵称 authorization on entry. The client
// must contain no wx.getUserProfile / update_wx_user path at all, so this is
// checked two ways: a static scan of the shipped source, and a runtime spy that
// counts any getUserProfile call while a guest logs in.
const fs = require('fs');
const path = require('path');
const lib = require('./lib');

const MINI_DIR = path.resolve(__dirname, '..', '..');
const SCANNED = [
  'pages/index/index.js',
  'pages/index/index.wxml',
  'pages/chat/chat.wxml',
  'utils/api.js',
  'utils/auth.js',
];
const FORBIDDEN = /getUserProfile|update_wx_user|updateWxUser|handleAuthorize|chooseAvatar|open-type="getUserInfo"/;

module.exports = {
  id: 2,
  key: '02-profile',
  title: '头像昵称授权已移除 (无 getUserProfile)',
  mode: 'auto',
  async run(mini) {
    const evidence = [];
    const notes = [];

    for (const rel of SCANNED) {
      const text = fs.readFileSync(path.join(MINI_DIR, rel), 'utf-8');
      lib.assert(!FORBIDDEN.test(text), `${rel} must not reference profile authorization`);
    }
    notes.push(`source scan clean: ${SCANNED.join(', ')}`);

    const apiHasUpdate = await mini.evaluate(() => {
      const api = require('utils/api');
      return api.updateWxUser === undefined;
    });
    lib.assert(apiHasUpdate, 'utils/api no longer exports updateWxUser');

    lib.fixture('reset-user');
    await lib.guestHome(mini);
    await lib.installProfileSpy(mini);
    const chat = await lib.gotoChat(mini);
    lib.assert((await lib.profileCallCount(mini)) === 0, 'no getUserProfile call on the login path');
    await mini.restoreWxMethod('getUserProfile');

    const snap = await lib.storageSnapshot(mini);
    lib.assert(!snap.nickname, `nickname is not persisted (got "${snap.nickname}")`);
    lib.assert(snap.external_user_id, 'login still yields a customer identity');
    evidence.push(await lib.shot(mini, '02-no-profile-auth'));
    notes.push('login path issues no profile authorization and stores no nickname/avatar');
    notes.push(`chat bootstrap session_id=${await chat.data('currentSessionId')}`);

    return { status: 'PASS', evidence, notes };
  },
};
