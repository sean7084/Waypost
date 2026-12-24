// Item 9 - image upload: mock chooseMedia (album) + pickMedia (raw path),
// real compressAndSave pipeline, instant pending chip before the upload
// resolves, real wx.uploadFile to /files/upload, then submit with text as a
// mixed turn. Album/camera popups are MANUAL.
const lib = require('./lib');
const fs = require('fs');
const path = require('path');

module.exports = {
  id: 9,
  key: '09-image',
  title: '图片上传（压缩 <=15MB / pending / 随文字 mixed 提交）',
  mode: 'mock',
  async run(mini) {
    const evidence = [];
    const notes = [];
    const chat = await lib.gotoChat(mini);
    await lib.linkCustomer(mini);
    await lib.callPageMethod(mini, 'handleCreateNewSession');
    await lib.waitForData(chat, (d) => Boolean(d.currentSessionId) && !d.sending, { timeout: 15000, label: 'fresh session' });

    // Generate a normal-content test JPEG and write it into the devtools filesystem.
    const imgPath = path.join(lib.ASSET_DIR, 'test-image.jpg');
    lib.fixture('make-image', imgPath);
    const b64 = fs.readFileSync(imgPath).toString('base64');
    const local = await mini.evaluate((data) => {
      const fsm = wx.getFileSystemManager();
      const p = `${wx.env.USER_DATA_PATH}/automator-test.jpg`;
      fsm.writeFileSync(p, data, 'base64');
      return { path: p, size: fsm.statSync(p).size };
    }, b64);
    lib.assert(local.size > 0 && local.size <= 15 * 1024 * 1024, `source image within 15MB cap (${local.size} bytes)`);

    // Mock chooseMedia (album); pickMedia returns the raw path, image
    // compression now runs inside the page's upload step (after the hint).
    await mini.mockWxMethod(
      'chooseMedia',
      `function(){ return { tempFiles: [{ tempFilePath: ${JSON.stringify(local.path)}, size: ${local.size}, fileType: 'image' }], errMsg: 'chooseMedia:ok' }; }`
    );
    const picked = await mini.evaluate(async () => {
      const image = require('utils/image');
      return image.pickMedia({ sourceType: ['album'] });
    });
    await mini.restoreWxMethod('chooseMedia');
    lib.assert(picked.mediaType === 'image', `pickMedia classified the JPEG as image (got ${picked.mediaType})`);
    lib.assert(picked.filePath, 'pickMedia returned a path');

    // The real compression pipeline still runs and keeps the upload under 15MB.
    const compressed = await mini.evaluate(async (src) => {
      const image = require('utils/image');
      const p = await image.compressAndSave(src);
      const fsm = wx.getFileSystemManager();
      return { path: p, size: fsm.statSync(p).size };
    }, picked.filePath);
    lib.assert(compressed.size > 0 && compressed.size <= 15 * 1024 * 1024, `compressed image <=15MB (${compressed.size} bytes)`);
    notes.push(`pickMedia(raw) + real compressImage/saveFile -> ${compressed.path} (${compressed.size} bytes <=15MB)`);

    // Instant hint: the chip appears before compression + upload resolve.
    lib.firePageMethod(mini, 'onSendMedia', { detail: { filePath: picked.filePath, previewPath: picked.previewPath || picked.filePath, textDraft: '' } });
    const early = await lib.waitForData(chat, (d) => (d.pendingMediaPreviewPath ? d : null), { timeout: 5000, interval: 30, label: 'instant chip' });
    lib.assert(early.pendingMediaFileId === '', 'chip rendered before the upload resolved (fileId still empty)');
    notes.push('instant chip: pendingMediaPreviewPath set while pendingMediaFileId is still empty');
    await lib.waitForData(chat, (d) => Boolean(d.pendingMediaFileId) && d.sending === false, { timeout: 60000, label: 'upload -> pendingMediaFileId' });
    const pendingId = await chat.data('pendingMediaFileId');
    const pendingType = await chat.data('pendingMediaType');
    lib.assert(pendingType === 'image', `pendingMediaType=image (got ${pendingType})`);
    evidence.push(await lib.shot(mini, '09-pending-media'));
    notes.push(`upload: real wx.uploadFile /files/upload -> file_id=${pendingId}, type=image`);

    // Submit the pending image together with text as a mixed turn.
    const mixed = lib.firePageMethod(mini, 'onSendText', { detail: { text: '请看看这张图片，描述一下你看到的内容' } });
    await lib.waitFor(
      async () => ((await chat.data('sending')) === false ? true : null),
      { timeout: 150000, interval: 300, label: 'mixed turn complete' }
    );
    await mixed.catch(() => {});
    const cleared = await chat.data('pendingMediaFileId');
    lib.assert(cleared === '', 'pendingMediaFileId cleared after mixed submit');
    const msgs = await chat.data('messages');
    lib.assert(msgs.some((m) => m.role === 'user' && m.type === 'image'), 'user image message present');
    const lastAssistant = [...msgs].reverse().find((m) => m.role === 'assistant' && m.type === 'text');
    lib.assert(lastAssistant && String(lastAssistant.content || '').length > 0, 'assistant replied to the mixed turn');
    evidence.push(await lib.shot(mini, '09-mixed-submitted'));
    notes.push(`mixed submit: text + image_file_ids=[${pendingId}] -> type mixed SSE reply (${String(lastAssistant.content).length} chars), pending cleared`);

    // The pending strip must clear when the turn lands — not after auto-speak
    // TTS. Stub playAssistantSpeech to never resolve and send a pending image
    // with autoSpeakReply: the strip must still clear (voice+attachment case).
    await mini.mockWxMethod(
      'chooseMedia',
      `function(){ return { tempFiles: [{ tempFilePath: ${JSON.stringify(local.path)}, size: ${local.size}, fileType: 'image' }], errMsg: 'chooseMedia:ok' }; }`
    );
    const picked2 = await mini.evaluate(async () => {
      const image = require('utils/image');
      return image.pickMedia({ sourceType: ['album'] });
    });
    await mini.restoreWxMethod('chooseMedia');
    await lib.callPageMethod(mini, 'onSendMedia', { detail: { filePath: picked2.filePath, previewPath: picked2.previewPath || picked2.filePath, textDraft: '' } });
    await lib.waitForData(chat, (d) => Boolean(d.pendingMediaFileId), { timeout: 60000, label: 'upload -> pendingMediaFileId (tts case)' });
    const pendingId2 = await chat.data('pendingMediaFileId');
    await mini.evaluate(() => {
      const pages = getCurrentPages();
      const page = pages[pages.length - 1];
      page.__origPlayAssistantSpeech = page.playAssistantSpeech;
      page.playAssistantSpeech = () => new Promise(() => {});
      return true;
    });
    const hungTurn = lib.firePageMethod(mini, 'callMixedBackend', {
      text: '这张图是什么内容',
      imageFileIds: [pendingId2],
      autoSpeakReply: true,
    });
    await lib.waitForData(chat, (d) => d.pendingMediaFileId === '', { timeout: 150000, interval: 300, label: 'pending cleared while TTS hangs' });
    await mini.evaluate(() => {
      const pages = getCurrentPages();
      const page = pages[pages.length - 1];
      page.playAssistantSpeech = page.__origPlayAssistantSpeech;
      delete page.__origPlayAssistantSpeech;
      return true;
    });
    await hungTurn.catch(() => {});
    evidence.push(await lib.shot(mini, '09-pending-cleared-tts-hang'));
    notes.push('pending strip cleared while playAssistantSpeech never resolved (TTS no longer gates the clear)');

    notes.push('MANUAL(真机): 「拍照/拍摄视频」「从相册选择照片/视频」两条真实入口与系统压缩需真机扫码验证。');

    return { status: 'PASS', evidence, notes, manual: ['真机「拍照/拍摄视频」「从相册选择照片/视频」入口 + 系统压缩 <=15MB'] };
  },
};