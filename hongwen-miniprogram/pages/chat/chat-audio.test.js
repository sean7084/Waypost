import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

// Voice bubbles must be playable AND show the transcript together; the hint for
// an attached photo/video must appear before compression + upload complete.

const read = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');

const messageListWxml = read('../../components/message-list/message-list.wxml');
const chatJs = read('./chat.js');
const apiJs = read('../../utils/api.js');

describe('voice bubbles: playable and transcribed together', () => {
  it('renders the play row and the transcript as independent siblings', () => {
    const block = messageListWxml.split("item.type === 'audio'")[1].split('</block>')[0];
    expect(block).toContain('class="text audio-transcript"');
    expect(block).toContain('wx:if="{{item.content.transcription || item.content.transcript}}"');
    // Not the old exclusive wx:elif — playback and text must coexist.
    expect(block).not.toContain('wx:elif="{{item.content.transcription');
    // The muted placeholder only shows when neither playback nor transcript exists.
    expect(block).toContain(
      'wx:if="{{!(item.content.filePath && item.content.playable !== false && !brokenAudioMap[item.id]) && !(item.content.transcription || item.content.transcript)}}"'
    );
  });

  it('keeps a recorded voice note playable in-session', () => {
    expect(chatJs).toContain('content: { filePath, duration, playable: true }');
  });

  it('always persists the voice note (audio_file_id + optional transcript) and duration', () => {
    const body = /async sendAudio\(filePath, messageId = '', duration = 0\) \{([\s\S]*?)\n {2}\},/.exec(chatJs);
    expect(body, 'sendAudio missing').toBeTruthy();
    expect(body[1]).toContain("api.uploadFileOnly({ type: 'audio', filePath, duration })");
    expect(body[1]).toContain('audioFileId: uploaded.file_id');
    expect(body[1]).toContain('if (transcript) content.text = transcript');
    expect(body[1]).toContain('content = { audio_file_id: uploaded.file_id }');
    expect(apiJs).toContain('if (duration) formData.duration = String(duration)');
  });

  it('shows the attachment chip and hint before the upload resolves', () => {
    const body = /async onSendMedia\(e\) \{([\s\S]*?)\n {2}\},/.exec(chatJs);
    expect(body, 'onSendMedia missing').toBeTruthy();
    const setPendingAt = body[1].indexOf('this.setData({ pendingMediaPreviewPath: previewPath, pendingMediaType: mediaType })');
    const uploadAt = body[1].indexOf('await this.uploadMediaAsPending(');
    expect(setPendingAt).toBeGreaterThan(-1);
    expect(uploadAt).toBeGreaterThan(setPendingAt);
    expect(chatJs).toContain("const uploadPath = mediaType === 'image' ? await image.compressAndSave(filePath) : filePath;");
    expect(chatJs).toContain('this.removeMessage(messageId);');
  });
});
