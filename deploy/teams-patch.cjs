// Corrects what Teams' calling code sends, before it leaves the bot's browser.
//
// The sections of a call description must keep their positions for the whole call. When the server adds a
// screen-share section after the data section, Teams' reply puts the new section before it instead, and the
// server ends the call a few seconds after admission: "Invalid (or unexpected) media offered by remote
// participant in SDP answer". The data section is put back where it was when the call began.
const zlib = require('zlib');

const split = (sdp) => sdp.split(/(?=^m=)/m); // [session header, one entry per section]
const isData = (section) => /^m=(x-data|application) /.test(section);
const dataIndex = (sdp) => split(sdp).slice(1).findIndex(isData);

// The description with its data section back at `index`, or null when nothing has to move.
function keepDataAt(sdp, index) {
  const [head, ...sections] = split(sdp);
  const at = sections.findIndex(isData);
  if (at < 0 || index < 0 || at === index || index >= sections.length) return null;
  const whole = sections.map((s) => (s.endsWith('\n') ? s : `${s}\r\n`));
  whole.splice(index, 0, ...whole.splice(at, 1));
  return head + whole.join('');
}

// Calls visit(holder, key) for every call description inside a message.
function descriptions(node, visit) {
  if (!node || typeof node !== 'object') return;
  for (const [key, value] of Object.entries(node)) {
    if (typeof value === 'string' && value.startsWith('v=0') && value.includes('\nm=')) visit(node, key);
    else descriptions(value, visit);
  }
}

module.exports = async (context) => {
  let position = -1; // where the data section sits; one bot process handles one meeting
  await context.route(/flightproxy\.teams\.microsoft\.com\/api\/v2\/(epconv|ep\/)/, async (route) => {
    try {
      const raw = route.request().postDataBuffer();
      if (raw) {
        const zipped = raw[0] === 0x1f && raw[1] === 0x8b; // Teams gzips these
        const message = JSON.parse((zipped ? zlib.gunzipSync(raw) : raw).toString('utf8'));
        let moved = false;
        descriptions(message, (holder, key) => {
          if (position < 0) position = dataIndex(holder[key]);
          const fixed = keepDataAt(holder[key], position);
          if (fixed) { holder[key] = fixed; moved = true; }
        });
        if (moved) {
          console.log('[teams-patch] put the data section back in its place in a call message');
          const text = Buffer.from(JSON.stringify(message));
          return await route.continue({ postData: zipped ? zlib.gzipSync(text) : text });
        }
      }
    } catch { /* not a call message: send it as it is */ }
    return route.continue().catch(() => {});
  });
};
Object.assign(module.exports, { keepDataAt, dataIndex });
