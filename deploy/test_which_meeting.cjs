// node --test test_which_meeting.cjs
const test = require('node:test');
const assert = require('node:assert');
const { spawnSync } = require('child_process');
const path = require('path');

function run(config) {
  const env = config === undefined ? {} : { VEXA_BOT_CONFIG: config };
  const result = spawnSync(process.execPath, [path.join(__dirname, 'which-meeting.cjs')], { env, encoding: 'utf8' });
  assert.strictEqual(result.status, 0);
  assert.strictEqual(result.stderr, '');
  return result.stdout;
}

const config = (extra) => ({ meeting_id: 42, transcriptionServiceUrl: 'http://notetaker:18501', token: 's3cret', ...extra });

test('the meeting number goes into the transcription address and nothing else changes', () => {
  assert.deepStrictEqual(JSON.parse(run(JSON.stringify(config()))),
    config({ transcriptionServiceUrl: 'http://notetaker:18501/m/42' }));
});

test('trailing slashes are trimmed', () => {
  const out = run(JSON.stringify(config({ transcriptionServiceUrl: 'http://x/base///' })));
  assert.strictEqual(JSON.parse(out).transcriptionServiceUrl, 'http://x/base/m/42');
});

test('without a whole meeting number or an address the config is printed as it is', () => {
  for (const extra of [{ meeting_id: undefined }, { meeting_id: '42' }, { meeting_id: 4.5 },
    { transcriptionServiceUrl: undefined }, { transcriptionServiceUrl: '' }, { transcriptionServiceUrl: 7 }]) {
    const text = JSON.stringify(config(extra), null, 1);
    assert.strictEqual(run(text), text);
  }
});

test('what is not JSON is printed as it is', () => {
  for (const text of ['{', 'null', '', 'a "b" $(c)']) assert.strictEqual(run(text), text);
  assert.strictEqual(run(undefined), '');
});
