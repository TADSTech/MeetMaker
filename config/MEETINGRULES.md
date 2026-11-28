# MeetMaker Rules & Policies (`MEETINGRULES.md`)

MeetMaker follows a **record-first** philosophy:

> **Capture first. Understand later. Interrupt only when necessary.**

## Core Behavioral Policies

1. **Authorized Attendance Only**: MeetMaker only joins meetings using your own authenticated browser profile. It never bypasses MFA, CAPTCHAs, waiting rooms, or institutional access controls.
2. **Passive by Default**: In `record` mode (*Record & Process*), MeetMaker keeps microphone and camera muted, records audio cleanly, and defers transcription and summarization until the meeting ends.
3. **Live Attention (Optional)**: When `live` mode is explicitly enabled, MeetMaker runs incremental transcription chunks and evaluates profile triggers to send `ntfy` alerts with surrounding transcript context.
4. **Declarative Rules**: All machine-readable rules live in `config/global.yaml` and `config/profiles/*.yaml`. Markdown documents explain policies; YAML drives execution.
5. **Truthful Summarization**: The LLM cleanup and summarization pipeline must never invent missing information. Uncertain passages must remain marked as `[uncertain]`.
