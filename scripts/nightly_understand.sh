#!/usr/bin/env bash
# Nightly stage 2 for the Stanford sheets, run by cron at 19:30 (see README, "Finding POIs on the maps").
# Stops before 07:00; the next night replays the reply cache and carries on. Then stage 3 on whatever is
# annotated and stage 4 on whatever is placed (done sheets are skipped; a failure just waits for the next
# night), so the review page is current each morning. Once every sheet is annotated and placed, it removes
# its own crontab line.
set -euo pipefail

PROJECT=/home/dahrs/urbex_mapping
MARKER="# urbex nightly understand"
export PATH="/home/dahrs/.local/bin:/usr/local/bin:/usr/bin:/bin"
cd "$PROJECT"
LOG="logs/nightly_understand_$(date +%F).out"

# .venv, data and logs live on the external drive: without it nothing can run.
if ! mountpoint -q /media/dahrs/My_passport; then
    echo "$(date -Is) external drive not mounted, skipping" >> "logs/nightly_understand_skipped.out" 2>/dev/null || true
    exit 1
fi

echo "$(date -Is) start" >> "$LOG"
uv run urbex understand run --source stanford --until 07:00 >> "$LOG" 2>&1
understood=$(tail -n 1 "$LOG" | grep -c " annotated, " || true)
georef_ok=0
uv run urbex georef run --source stanford >> "$LOG" 2>&1 && georef_ok=1 || echo "$(date -Is) stage 3 failed, retried next night" >> "$LOG"
uv run urbex diff run --source stanford >> "$LOG" 2>&1 || echo "$(date -Is) stage 4 failed, retried next night" >> "$LOG"
if [ "$understood" = 1 ] && [ "$georef_ok" = 1 ]; then
    # grep -v exits 1 when it keeps no line (ours was the only one): not a failure here.
    { crontab -l | grep -vF "$MARKER" || true; } | crontab -
    echo "$(date -Is) every sheet annotated and placed, removed the cron entry" >> "$LOG"
fi
