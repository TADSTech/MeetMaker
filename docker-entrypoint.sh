#!/usr/bin/env bash
set -euo pipefail

# Start PulseAudio in user/system-safe daemon mode and create virtual null sink
if ! pulseaudio --check 2>/dev/null; then
    pulseaudio --start --exit-idle-time=-1 --disallow-exit=true --log-target=stderr || true
fi

SINK_NAME="${MEETMAKER_PULSE_SINK:-meetmaker_sink}"
if command -v pactl >/dev/null 2>&1; then
    if ! pactl list short sinks | grep -q "${SINK_NAME}"; then
        pactl load-module module-null-sink sink_name="${SINK_NAME}" sink_properties=device.description="MeetMaker_Virtual_Sink" || true
    fi
    pactl set-default-sink "${SINK_NAME}" || true
fi

export PULSE_SINK="${SINK_NAME}"

exec "$@"
