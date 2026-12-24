// node --test test_teams_patch.cjs
const test = require('node:test');
const assert = require('node:assert');
const zlib = require('zlib');
const patch = require('./teams-patch.cjs');

const section = (line) => `${line}\r\na=rtcp-mux\r\n`;
const sdp = (...lines) => `v=0\r\ns=-\r\n${lines.map(section).join('')}`;
const audio = 'm=audio 1 RTP/SAVP 0';
const video = 'm=video 0 RTP/SAVP 34';
const screen = 'm=video 0 RTP/SAVP 99';
const data = 'm=x-data 1 RTP/SAVP 127';
const kinds = (text) => text.split('\r\n').filter((l) => l.startsWith('m='));

test('the data section goes back to its place, everything else keeps its order', () => {
  const fixed = patch.keepDataAt(sdp(audio, video, screen, data), 2);
  assert.strictEqual(fixed, sdp(audio, video, data, screen));
});

test('a description that is already right is left alone', () => {
  assert.strictEqual(patch.keepDataAt(sdp(audio, video, data), 2), null);
  assert.strictEqual(patch.keepDataAt(sdp(audio, video), 2), null); // no data section
  assert.strictEqual(patch.keepDataAt(sdp(audio, data), -1), null); // place not known yet
});

// The route handler, fed the messages of a call in the order the bot sends them.
async function sender() {
  let handle;
  await patch({ route: async (_, h) => { handle = h; } });
  return async (description) => {
    const body = zlib.gzipSync(JSON.stringify({ mediaAnswer: { mediaContent: { blob: description } } }));
    let sent = body;
    await handle({
      request: () => ({ postDataBuffer: () => body }),
      continue: async (change) => { if (change) sent = change.postData; },
    });
    return JSON.parse(zlib.gunzipSync(sent)).mediaAnswer.mediaContent.blob;
  };
}

test('a later reply is corrected using the place from the first message', async () => {
  const send = await sender();
  assert.deepStrictEqual(kinds(await send(sdp(audio, video, data))), [audio, video, data]);
  assert.deepStrictEqual(kinds(await send(sdp(audio, video, screen, data))), [audio, video, data, screen]);
});
