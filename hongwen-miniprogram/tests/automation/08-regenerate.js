// Item 8 - regenerate: only the latest reply is eligible, the action chip drives
// a real SSE re-answer, and a provider failure rolls back to the original text.
const lib = require('./lib');

async function sendAndWait(mini, chat, text) {
  const p = lib.firePageMethod(mini, 'onSendText', { detail: { text } });
  await lib.waitFor(
    async () => ((await chat.data('sending')) === false ? true : null),
    { timeout: 120000, interval: 200, label: `reply to "${text.slice(0, 12)}"` }
  );
  await p.catch(() => {});
  const id = await chat.data('latestAssistantId');
  const msgs = await chat.data('messages');
  const msg = msgs.find((m) => m.id === id);
  return { id, content: String((msg && msg.content) || '') };
}

async function regenerateChip(chat) {
  const ml = await chat.$('.message-area');
  const chips = await ml.$$('.action-chip');
  for (const chip of chips) {
    const action = await chip.attribute('data-action');
    if (action === 'regenerate') return chip;
  }
  return null;
}

module.exports = {
  id: 8,
  key: '08-regenerate',
  title: '重答 regenerate（仅最新可用 / 失败回滚）',
  mode: 'auto',
  async run(mini) {
    const evidence = [];
    const notes = [];
    const chat = await lib.gotoChat(mini);
    const call = (m, ...a) => lib.callPageMethod(mini, m, ...a);
    await lib.linkCustomer(mini);
    await call('handleCreateNewSession');
    await lib.waitForData(chat, (d) => Boolean(d.currentSessionId) && !d.sending, { timeout: 15000, label: 'fresh session' });

    const first = await sendAndWait(mini, chat, '请用一句话说明路由器重启的作用');
    lib.assert(first.content, 'first assistant reply present');
    const second = await sendAndWait(mini, chat, '再用一句话说明如何检查网线是否插紧');
    lib.assert(second.id !== first.id, 'second reply is a distinct latest message');

    // older reply is not eligible
    const olderResult = await call('regenerateAssistantMessage', first.id);
    lib.assert(olderResult === false, 'regenerate on an older reply returns false');
    const msgsAfterOlder = await chat.data('messages');
    const olderMsg = msgsAfterOlder.find((m) => m.id === first.id);
    lib.assert(String(olderMsg.content) === first.content, 'older reply content unchanged');
    notes.push('eligibility: regenerateAssistantMessage(older id) -> false, "仅支持重答最新回复", content unchanged');

    // latest reply via the real action chip tap
    const chip = await regenerateChip(chat);
    lib.assert(chip, '.action-chip[data-action=regenerate] rendered for latest reply');
    const beforeLatest = second.content;
    await chip.tap();
    // `sending` is still false in the tick after tap(), and onStart clears the bubble, so
    // waiting on the flag alone captures a half-written (or empty) reply and the later
    // rollback comparison can never match it. Require: flag clear, text non-empty, value
    // stable across two polls.
    let settled = null;
    await lib.waitFor(
      async () => {
        const sending = await chat.data('sending');
        const id = await chat.data('latestAssistantId');
        const list = await chat.data('messages');
        const row = list.find((x) => x.id === id);
        const text = String((row && row.content) || '');
        const done = sending === false && text.trim().length > 0 && settled === text;
        settled = text;
        return done ? true : null;
      },
      { timeout: 120000, interval: 200, label: 'regenerate stream complete' }
    );
    const latestId = await chat.data('latestAssistantId');
    const msgs = await chat.data('messages');
    const reMsg = msgs.find((m) => m.id === latestId);
    const reContent = String((reMsg && reMsg.content) || '');
    lib.assert(reContent.length > 0, 'regenerated reply non-empty');
    evidence.push(await lib.shot(mini, '08-regenerated'));
    notes.push(`chip tap regenerate: latest ${latestId} re-answered (${beforeLatest.length} -> ${reContent.length} chars, real SSE)`);

    // Failure rollback: fail the transport itself. Patching utils/api from
    // evaluate is unreliable - automator compiles evaluate bodies with the global
    // Function constructor, so that require() can land on a different module
    // instance than the page holds, leaving the real provider in place.
    // mockWxMethod acts on the shared wx object, so the failure always lands.
    await mini.mockWxMethod('request', function () {
      return { errMsg: 'request:fail mock-provider-failure' };
    });
    const failResult = await call('regenerateAssistantMessage', latestId);
    await mini.restoreWxMethod('request');
    lib.assert(failResult === false, 'regenerate returns false on provider failure');
    // The rollback setData lands after the page method resolves, so poll instead
    // of reading once (a single read races it under load).
    const rollbackMsg = await lib.waitFor(
      async () => {
        const list = await chat.data('messages');
        const m = list.find((x) => x.id === latestId);
        return m && String(m.content).trim() === reContent.trim() ? m : null;
      },
      { timeout: 30000, interval: 300, label: 'original text restored after provider failure' }
    );
    lib.assert(rollbackMsg, 'original text restored after provider failure');
    evidence.push(await lib.shot(mini, '08-rollback'));
    notes.push('rollback: mocked wx.request failure -> returns false, content restored to original');

    return { status: 'PASS', evidence, notes };
  },
};