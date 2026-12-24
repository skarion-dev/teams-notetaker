# Vexa as released, plus teams-fix.js loaded into the bot's browser.
FROM vexaai/vexa-lite:v012
COPY teams-fix.js teams-patch.cjs teams-debug.cjs /app/
# Fails the build if a new Vexa version no longer has the line we hook into.
RUN f=/app/core/meetings/modules/remote-browser/dist/browser.js \
 && sed -i "s|^    // Anti-detection the stealth plugin misses|    await context.addInitScript({ path: '/app/teams-fix.js' });\n    require('/app/teams-debug.cjs')(context);\n    await require('/app/teams-patch.cjs')(context);\n&|" "$f" \
 && grep -q "teams-fix.js" "$f" && grep -q "teams-debug.cjs" "$f" && grep -q "teams-patch.cjs" "$f"
