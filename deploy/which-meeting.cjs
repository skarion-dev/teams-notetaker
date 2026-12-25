// Prints the bot's config (VEXA_BOT_CONFIG) with its meeting's number in the address it sends audio to, so
// that the relay can tell several meetings apart. The config holds secrets: it comes in by environment, goes
// out on stdout to the launcher alone, and is never logged. Anything unexpected is printed back unchanged.
const raw = process.env.VEXA_BOT_CONFIG || '';
let out = raw;
try {
  const config = JSON.parse(raw);
  const { meeting_id: meeting, transcriptionServiceUrl: url } = config;
  if (Number.isInteger(meeting) && typeof url === 'string' && url) {
    config.transcriptionServiceUrl = `${url.replace(/\/+$/, '')}/m/${meeting}`;
    out = JSON.stringify(config);
  }
} catch { /* not JSON: the bot will say what is wrong with it */ }
process.stdout.write(out);
