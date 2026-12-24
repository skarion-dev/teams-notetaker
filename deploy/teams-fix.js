// Runs in the bot's browser before the meeting page's own scripts.
//
// 1. Teams' "video layers allocation" (VLA) is switched back to its built-in default, off. Teams' downloaded
//    configuration turns it on, and its code then adds that header extension on a fixed id, 10, which this
//    Chromium already uses for something else. The call update is refused or goes unanswered, and Teams drops
//    the bot. VLA only describes video being sent, and the bot sends none.
//    Should any other id clash remain, the extra entry is left out. Nothing is renumbered.
// 2. A server has no camera. Teams asks for mic and camera together, so the whole request fails and the
//    bot joins "without audio or video". The Skarion mark stands in for the camera: a guest cannot have a
//    profile picture, so this is what others see in the notetaker's tile.
// 3. The call connection's state is written to the bot's log ("[teams-fix] …"), with no addresses or
//    keys, along with refused calling requests, so a dropped call can be explained.
(() => {
  // The bot's logger appears a moment after the page starts, so earlier messages wait for it.
  const waiting = [];
  const say = (text) => {
    waiting.push(`[teams-fix] ${text}`);
    if (window.logBot) waiting.splice(0).forEach((message) => window.logBot(message)); // Teams cannot silence it
  };

  // Teams copies its settings into the object its call code reads. Defined here, the copy has no effect and
  // the setting reads as off, wherever the value came from.
  for (const name of ['enableVla', 'allowRemoteVla', 'enableNonAdvVla']) {
    let reported = false;
    Object.defineProperty(Object.prototype, name, {
      configurable: true, // not enumerable, so it does not show up when objects are listed
      get: () => false,
      set(value) {
        if (value && !reported) {
          reported = true;
          say(`video layers: Teams tried to switch ${name} on, kept off`);
        }
      },
    });
  }

  const devices = navigator.mediaDevices;
  if (devices && devices.getUserMedia) {
    // The Skarion mark, on the 1080x1080 grid of the original picture.
    const mark = [
      ['#122462', '357,328 426,397 365,458 517,610 568,560 637,629 555,710 517,672 478,710 254,486 295,445 268,417'],
      ['#fe686a', '532,379 572,419 612,379 826,593 782,637 818,674 740,752 671,683 724,630 572,478 516,534 447,465'],
    ];
    let picture;
    const logo = () => {
      if (!picture) {
        picture = Object.assign(document.createElement('canvas'), { width: 640, height: 360 });
        const pen = picture.getContext('2d');
        const draw = () => {
          pen.setTransform(1, 0, 0, 1, 0, 0);
          pen.fillStyle = '#ffffff';
          pen.fillRect(0, 0, 640, 360);
          // Centred, and small enough to survive a tile that crops the sides to a square.
          pen.setTransform(0.5, 0, 0, 0.5, 320 - 540 * 0.5, 180 - 540 * 0.5);
          for (const [colour, points] of mark) {
            pen.fillStyle = colour;
            pen.beginPath();
            points.split(' ').forEach((point) => pen.lineTo(...point.split(',').map(Number)));
            pen.fill();
          }
        };
        draw();
        setInterval(draw, 500); // a canvas only sends a picture when it is drawn on
      }
      return picture.captureStream(5).getVideoTracks()[0];
    };

    const ask = devices.getUserMedia.bind(devices);
    devices.getUserMedia = async (constraints = {}) => {
      if (!constraints.video) return ask(constraints);
      const stream = constraints.audio ? await ask({ audio: constraints.audio }) : new MediaStream();
      stream.addTrack(logo());
      say('camera: showing the logo');
      return stream;
    };

    const list = devices.enumerateDevices.bind(devices);
    devices.enumerateDevices = async () => {
      const found = await list();
      if (found.some((device) => device.kind === 'videoinput')) return found;
      const camera = { deviceId: 'logo', groupId: 'logo', kind: 'videoinput', label: 'Logo' };
      return [...found, { ...camera, toJSON: () => camera }];
    };
  }

  // Requests to the calling service that were refused, without query strings (they can carry tokens).
  let refusals = 0;
  const refused = (status, method, url) => {
    if (status < 400 || !/call|conv|media|negotiat|skype/i.test(url) || ++refusals > 40) return;
    try { const u = new URL(url, location.href); say(`http ${status} ${method} ${u.host}${u.pathname.slice(0, 90)}`); } catch { /* not a url */ }
  };
  const nativeFetch = window.fetch;
  if (nativeFetch) {
    window.fetch = function (input, init) {
      return nativeFetch.apply(this, arguments).then((response) => {
        refused(response.status, (init && init.method) || (input && input.method) || 'GET', String((input && input.url) || input));
        return response;
      });
    };
  }
  const xhr = window.XMLHttpRequest && window.XMLHttpRequest.prototype;
  if (xhr) {
    const open = xhr.open;
    xhr.open = function (method, url) {
      this.addEventListener('loadend', () => refused(this.status, method, String(url)));
      return open.apply(this, arguments);
    };
  }

  const proto = window.RTCPeerConnection && window.RTCPeerConnection.prototype;
  if (!proto) return;

  const line = /^a=extmap:(\d+)(?:\/\w+)? (\S+)/;
  const short = (uri) => uri.split(/[/:]/).pop();

  // Where one id means two things, keep one and leave the other out. "video-layers-allocation" is what
  // Teams adds itself; it only describes video being sent, and the bot sends none.
  function dropClashes(sdp) {
    const rows = sdp.split('\r\n');
    const uses = new Map();
    for (const row of rows) {
      const m = line.exec(row);
      if (m) uses.set(m[1], (uses.get(m[1]) || new Set()).add(m[2]));
    }
    const keep = new Map();
    const dropped = [];
    for (const [id, set] of uses) {
      if (set.size < 2) continue;
      const all = [...set];
      const winner = all.find((uri) => !uri.includes('video-layers-allocation')) || all[0];
      keep.set(id, winner);
      dropped.push(`${all.filter((uri) => uri !== winner).map(short).join('+')} at ${id} (kept ${short(winner)})`);
    }
    const out = rows.filter((row) => {
      const m = line.exec(row);
      return !m || !keep.has(m[1]) || keep.get(m[1]) === m[2];
    });
    return { sdp: out.join('\r\n'), dropped };
  }

  // "audio{1=ssrc-audio-level …} video{…}": which number stands for what, per kind of stream.
  function ids(sdp) {
    const table = {};
    let kind = '';
    for (const row of sdp.split('\r\n')) {
      if (row.startsWith('m=')) kind = row.slice(2, row.indexOf(' '));
      const m = line.exec(row);
      if (m) ((table[kind] ||= {})[m[1]] ||= new Set()).add(short(m[2]));
    }
    return Object.entries(table).map(([name, map]) =>
      `${name}{${Object.entries(map).map(([id, set]) => `${id}=${[...set].join('/')}`).join(' ')}}`).join(' ');
  }

  // "audio:sendrecv,video:recvonly" — which streams a setup asks for, nothing else.
  const outline = (sdp) => sdp.split(/(?=^m=)/m).slice(1).map((s) => {
    const direction = /^a=(sendrecv|sendonly|recvonly|inactive)/m.exec(s);
    return `${s.slice(2, s.indexOf(' '))}:${direction ? direction[1] : '?'}${/^m=\S+ 0 /.test(s) ? '(off)' : ''}`;
  }).join(',');

  async function traffic(pc) {
    const all = [...(await pc.getStats()).values()];
    const byId = new Map(all.map((s) => [s.id, s]));
    const transport = all.find((s) => s.type === 'transport');
    const pair = transport && byId.get(transport.selectedCandidatePairId);
    const kind = (id) => (byId.has(id) ? `${byId.get(id).candidateType}/${byId.get(id).protocol}` : '?');
    const streams = all.filter((s) => s.type === 'inbound-rtp' || s.type === 'outbound-rtp').map((s) =>
      `${s.type.slice(0, -4)} ${s.kind} ${(byId.get(s.codecId) || {}).mimeType || '?'}`
      + ` packets=${s.packetsReceived ?? s.packetsSent}`
      + (s.totalSamplesReceived === undefined ? '' : ` samples=${s.totalSamplesReceived}`));
    const path = pair ? `${kind(pair.localCandidateId)}->${kind(pair.remoteCandidateId)} ${pair.state}`
      + ` sent=${pair.bytesSent} received=${pair.bytesReceived}` : 'none';
    return `dtls=${transport ? transport.dtlsState : '?'} path=${path} | ${streams.join('; ')}`;
  }

  const numbers = new WeakMap();
  let count = 0;

  function watch(pc) {
    if (numbers.has(pc)) return numbers.get(pc);
    const n = `pc${++count}`;
    numbers.set(pc, n);
    const state = () => say(`${n} connection=${pc.connectionState} ice=${pc.iceConnectionState}`);
    pc.addEventListener('connectionstatechange', state);
    pc.addEventListener('iceconnectionstatechange', state);
    let ticks = 0;
    const timer = setInterval(async () => {
      if (++ticks > 20 || pc.signalingState === 'closed') return clearInterval(timer);
      try { say(`${n} ${await traffic(pc)}`); } catch { /* closed meanwhile */ }
    }, 1500);
    const close = pc.close;
    pc.close = function () {
      const limit = Error.stackTraceLimit;
      Error.stackTraceLimit = 40; // to find, in Teams' code, what decided to close
      const by = new Error().stack.split('\n').slice(2).map((f) => f.trim().replace(/https:\/\/[^\s)]*\//, '')).join(' < ');
      Error.stackTraceLimit = limit;
      say(`${n} closed by the page, connection=${this.connectionState} ice=${this.iceConnectionState} by: ${by}`);
      clearInterval(timer);
      return close.call(this);
    };
    return n;
  }

  for (const method of ['setLocalDescription', 'setRemoteDescription']) {
    const original = proto[method];
    proto[method] = function (description, ...callbacks) {
      const n = watch(this);
      const attempt = original.call(this, description, ...callbacks);
      if (!description || !description.sdp || callbacks.length) return attempt;
      const what = `${n} ${method} ${description.type} [${outline(description.sdp)}]`;
      say(`${n} ${method} ${description.type} ids: ${ids(description.sdp)}`);
      return attempt.then(
        (result) => { say(`${what} ok`); return result; },
        (error) => {
          if (!/header extension id/.test(error.message)) {
            say(`${what} failed: ${error.message.slice(0, 200)}`);
            throw error;
          }
          const { sdp, dropped } = dropClashes(description.sdp);
          say(`${what} left out clashing header extensions: ${dropped.join(', ')}`);
          try { description.sdp = sdp; } catch { /* read-only: the call below still gets the new text */ }
          return original.call(this, { type: description.type, sdp });
        });
    };
  }
})();
