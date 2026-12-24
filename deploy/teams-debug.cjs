// Flight recorder for a bot that misbehaves. Off unless the file /tmp/teams-debug exists in the container.
//
// Writes /tmp/vexa-workloads/debug-<time>.jsonl: the page's console, calling requests and replies, websocket
// messages and which scripts were loaded. If that file contains the word "errors", every error thrown is
// recorded too, also the ones Teams catches itself; that slows the page enough to make joining time out.
// The file holds session tokens and meeting details. It stays in the container and goes when it is rebuilt.
const fs = require('fs');
const zlib = require('zlib');

module.exports = (context) => {
  if (!fs.existsSync('/tmp/teams-debug')) return;
  const errors = fs.readFileSync('/tmp/teams-debug', 'utf8').includes('errors');
  const out = fs.createWriteStream(`/tmp/vexa-workloads/debug-${Date.now()}.jsonl`, { mode: 0o600 });
  const log = (kind, data) => out.write(`${JSON.stringify({ t: Date.now(), kind, ...data })}\n`);
  const clip = (s, n = 30000) => (typeof s === 'string' && s.length > n ? `${s.slice(0, n)}…(${s.length})` : s);
  const bare = (url) => url.split('?')[0];
  const data = (request) => ['fetch', 'xhr', 'ping'].includes(request.resourceType());
  const sent = (request) => {
    const body = request.postDataBuffer();
    if (!body) return undefined;
    try {
      return (body[0] === 0x1f && body[1] === 0x8b ? zlib.gunzipSync(body) : body).toString('utf8'); // Teams gzips these
    } catch {
      return body.toString('base64');
    }
  };

  context.on('request', (request) => {
    if (request.resourceType() === 'script') log('script', { url: request.url() });
    else if (data(request)) log('request', { method: request.method(), url: bare(request.url()), body: clip(sent(request), 200000) });
  });
  context.on('response', async (response) => {
    const request = response.request();
    if (!data(request)) return;
    let body;
    try {
      if (/json|text/.test(response.headers()['content-type'] || '')) body = clip(await response.text());
    } catch { /* gone */ }
    log('response', { status: response.status(), url: bare(request.url()), body });
  });

  const watch = async (page) => {
    page.on('console', (m) => log('console', { type: m.type(), text: clip(m.text(), 6000) }));
    page.on('pageerror', (e) => log('pageerror', { text: clip(String((e && e.stack) || e), 6000) }));
    page.on('websocket', (socket) => {
      const url = bare(socket.url());
      const frame = (kind) => (f) => log(kind, { url, data: clip(typeof f.payload === 'string' ? f.payload : f.payload.toString('base64')) });
      socket.on('framereceived', frame('ws-in'));
      socket.on('framesent', frame('ws-out'));
    });
    if (!errors) return;
    try {
      const cdp = await context.newCDPSession(page);
      cdp.on('Debugger.paused', (p) => {
        const frames = p.callFrames.slice(0, 6).map((f) =>
          `${f.functionName || '?'}@${(f.url || '').split('/').pop()}:${f.location.lineNumber}:${f.location.columnNumber}`);
        const thrown = p.data || {};
        log('thrown', { text: clip(thrown.description || String(thrown.value), 800), frames });
        cdp.send('Debugger.resume').catch(() => {});
      });
      await cdp.send('Debugger.enable');
      await cdp.send('Debugger.setPauseOnExceptions', { state: 'all' });
    } catch (e) {
      log('recorder', { text: `errors not captured: ${e.message}` });
    }
  };
  context.pages().forEach(watch);
  context.on('page', watch);
};
