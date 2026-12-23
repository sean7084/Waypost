// Item 13 - video direct send: a video carries its own audio, so a pending
// video can be sent with no text/voice. Mock chooseMedia (album) for a real
// tiny mp4 (committed fixture), run the real upload -> pending chip ->
// handleSendPendingMedia -> real mixed SSE turn with only video_file_ids,
// then assert a restored history video row stays type 'video'.
const lib = require('./lib');
const fs = require('fs');
const path = require('path');

const VIDEO_FIXTURE = path.join(__dirname, 'fixtures', 'test-video.mp4');

module.exports = {
  id: 13,
  key: '13-video-direct',
  title: '视频直发（pending 视频无文字直接发送 + 历史恢复）',
  mode: 'mock',
  async run(mini) {
    const evidence = [];
    const notes = [];
    if (!fs.existsSync(VIDEO_FIXTURE)) {
      throw new Error(`missing committed video fixture: ${VIDEO_FIXTURE}`);
    }
    const chat = await lib.gotoChat(mini);
    await lib.linkCustomer(mini);
    await lib.callPageMethod(mini, 'handleCreateNewSession');
    await lib.waitForData(chat, (d) => Boolean(d.currentSessionId) && !d.sending, { timeout: 15000, label: 'fresh session' });

    // Write the committed tiny mp4 into the devtools filesystem.
    const b64 = fs.readFileSync(VIDEO_FIXTURE).toString('base64');
    const local = await mini.evaluate((data) => {
      const fsm = wx.getFileSystemManager();
      const p = `${wx.env.USER_DATA_PATH}/automator-test.mp4`;
      fsm.writeFileSync(p, data, 'base64');
      return { path: p, size: fsm.statSync(p).size };
    }, b64);
    lib.assert(local.size > 0 && local.size <= 15 * 1024 * 1024, `source video within 15MB cap (${local.size} bytes)`);

    // Mock chooseMedia (album) for a video; pickVideo runs for real through utils/image.
    await mini.mockWxMethod(
      'chooseMedia',
      `function(){ return { tempFiles: [{ tempFilePath: ${JSON.stringify(local.path)}, size: ${local.size}, fileType: 'video', thumbTempFilePath: '' }], errMsg: 'chooseMedia:ok' }; }`
    );
    const picked = await mini.evaluate(async () => {
      const image = require('utils/image');
      return image.pickMedia({ sourceType: ['album'] });
    });
    await mini.restoreWxMethod('chooseMedia');
    lib.assert(picked && picked.filePath, 'pickMedia returned a video path');
    lib.assert(picked.mediaType === 'video', `pickMedia classified the clip as video (got ${picked.mediaType})`);

    // Real uploadFile through the page handler -> pendingMediaFileId (no text draft).
    await lib.callPageMethod(mini, 'onSendMedia', {
      detail: { filePath: picked.filePath, previewPath: picked.previewPath || '', textDraft: '', mediaType: 'video' },
    });
    await lib.waitForData(chat, (d) => Boolean(d.pendingMediaFileId), { timeout: 90000, label: 'upload -> pendingMediaFileId' });
    const pendingId = await chat.data('pendingMediaFileId');
    const pendingType = await chat.data('pendingMediaType');
    lib.assert(pendingType === 'video', `pendingMediaType=video (got ${pendingType})`);
    evidence.push(await lib.shot(mini, '13-pending-video'));
    notes.push(`upload: real wx.uploadFile /files/upload -> file_id=${pendingId}, type=video, no text draft`);

    // Send the pending video alone — no text, no voice.
    const direct = lib.firePageMethod(mini, 'handleSendPendingMedia');
    await lib.waitForData(
      chat,
      (d) => d.sending === false && d.pendingMediaFileId === ''
        && d.messages.some((m) => m.role === 'assistant' && String(m.content || '').length > 0),
      { timeout: 150000, interval: 300, label: 'video-only mixed turn complete' }
    );
    await direct.catch(() => {});
    const msgs = await chat.data('messages');
    lib.assert(msgs.some((m) => m.role === 'user' && m.type === 'video'), 'user video message present');
    const lastAssistant = [...msgs].reverse().find((m) => m.role === 'assistant' && m.type === 'text');
    lib.assert(lastAssistant && String(lastAssistant.content || '').length > 0, 'assistant replied to the video-only turn');
    evidence.push(await lib.shot(mini, '13-video-direct-sent'));
    notes.push(`direct send: no text, video_file_ids=[${pendingId}] -> mixed SSE reply (${String(lastAssistant.content).length} chars), pending cleared`);

    // History restore: a backend video row must normalize back to type 'video'
    // (the v0.10.0 client had no video branch and rendered [object Object]).
    const restored = await lib.callPageMethod(
      mini,
      'normalizeHistoryMessage',
      { type: 'video', role: 'user', content: { filePath: '/api/uploads/x__clip.mp4', duration: 2 } },
      0
    );
    lib.assert(restored && restored.type === 'video', `history video row stays video (got ${restored && restored.type})`);
    lib.assert(
      String((restored && restored.content && restored.content.filePath) || '').includes('x__clip.mp4'),
      'history video keeps its filePath'
    );
    notes.push('history restore: type video row -> normalized type=video with filePath (no [object Object])');
    notes.push('MANUAL(真机): 「拍照/拍摄视频」「从相册选择照片/视频」两条真实入口与系统缩略图需真机扫码验证。');

    return { status: 'PASS', evidence, notes, manual: ['真机「拍照/拍摄视频」「从相册选择照片/视频」入口 + 系统缩略图'] };
  },
};
