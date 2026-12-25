# Vexa as released, plus teams-fix.js loaded into the bot's browser and each bot's meeting number in the
# address it sends audio to (which-meeting.cjs).
FROM vexaai/vexa-lite:v012
COPY teams-fix.js teams-patch.cjs teams-debug.cjs which-meeting.cjs /app/
# Fails the build if a new Vexa version no longer has the line we hook into.
RUN f=/app/core/meetings/modules/remote-browser/dist/browser.js \
 && sed -i "s|^    // Anti-detection the stealth plugin misses|    await context.addInitScript({ path: '/app/teams-fix.js' });\n    require('/app/teams-debug.cjs')(context);\n    await require('/app/teams-patch.cjs')(context);\n&|" "$f" \
 && grep -q "teams-fix.js" "$f" && grep -q "teams-debug.cjs" "$f" && grep -q "teams-patch.cjs" "$f"
# The same for the line that starts each bot. An empty answer must not wipe the config, which holds secrets.
RUN f=/usr/local/bin/vexa-bot-launch \
 && sed -i 's|^exec node dist/index.js$|c="$(node /app/which-meeting.cjs)" \&\& [ -n "$c" ] \&\& export VEXA_BOT_CONFIG="$c"\n&|' "$f" \
 && grep -q "which-meeting.cjs" "$f"
