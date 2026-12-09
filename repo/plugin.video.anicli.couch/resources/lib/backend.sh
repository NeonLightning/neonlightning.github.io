#!/bin/sh
# Load extraction functions from the installed ani-cli without running its CLI UI.
ani_cli=$(command -v ani-cli) || { echo 'ani-cli is not installed' >&2; exit 1; }
if ! grep -q '^# MAIN$' "$ani_cli"; then
    echo 'Installed ani-cli has an unsupported layout' >&2
    exit 1
fi
library=$(mktemp)
trap 'rm -f "$library"' EXIT HUP INT TERM
sed '/^# MAIN$/,$d' "$ani_cli" > "$library"
# shellcheck disable=SC1090
. "$library" || exit 1
miruro_base='https://miruro.cx'
agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36'
curl_exe=$(dep_ch_failover 'curl_firefox135,curl_chrome136,curl_chrome116,curl_ff117,curl') || die 'curl not found'
case "${1:-}" in
    search)
        [ $# -eq 2 ] || exit 2
        miruro_search "$2"
        ;;
    episodes)
        [ $# -eq 2 ] || exit 2
        miruro_episodes "$2"
        ;;
    stream)
        [ $# -eq 5 ] || exit 2
        anime_id=$2
        ep_no=$3
        mode=$4
        quality=$5
        miruro_media "$ep_no" "$mode" || die "No $mode sources found"
        select_quality "$quality"
        [ -n "$video_link" ] || die 'No playable source found'
        printf '%s\n' "$video_link" "$refr" "$origin" "$hls" "$audio_link" "$sub_link"
        ;;
    *) echo 'Usage: backend.sh search QUERY | episodes ID | stream ID EP MODE QUALITY' >&2; exit 2 ;;
esac
