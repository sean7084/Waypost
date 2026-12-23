import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

// The pending-media strip must clear as soon as the turn lands. It used to be
// cleared by callers after callMixedBackend resolved, but streamReply awaits
// playAssistantSpeech (TTS synthesis + download) before returning on the voice
// path — so a voice note with an attachment kept the strip on screen long
// after the reply. streamReply now clears it before any auto-speak work.

const jsSource = readFileSync(new URL('./chat.js', import.meta.url), 'utf8');

describe('pending attachment clears before auto-speak', () => {
  it('streamReply clears pending media after finalize, before playAssistantSpeech', () => {
    const body = /async streamReply\(\{ type, content, autoSpeakReply = false \}\) \{([\s\S]*?)\n {2}\},/.exec(jsSource);
    expect(body, 'streamReply missing').toBeTruthy();
    const clearAt = body[1].indexOf('if (finalPayload) this.clearPendingMedia();');
    const speakAt = body[1].indexOf('await this.playAssistantSpeech(');
    expect(clearAt, 'streamReply must clear pending media').toBeGreaterThan(-1);
    expect(speakAt, 'streamReply must still auto-speak').toBeGreaterThan(-1);
    expect(clearAt).toBeLessThan(speakAt);
  });

  it('callers no longer gate the clear on the reply', () => {
    expect(jsSource).not.toContain('if (reply) this.clearPendingMedia()');
  });
});
