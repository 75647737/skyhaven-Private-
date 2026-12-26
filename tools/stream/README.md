# Skyhaven TV: the stream as a TV channel

The World Desk stream on the Contabo server runs all day. Skyhaven TV turns it into a channel with a programme schedule:
at set times it cuts from the World Desk to a Skyhaven programme block, then back, the way a TV channel runs between shows.

```
08:00  Skyhaven ident ▸ "Up next: Skyhaven" ▸ episode ▸ end card ▸ "Next: The World Desk"
08:04  World Desk (the house programme) ...
10:00  Skyhaven ident ▸ "Coming soon" ▸ 3D first looks ▸ end card ▸ "Next: The World Desk"
```

## How it fits the World Desk

```
station.py ─► 127.0.0.1:9201 ─┐
                              ├─► channel.py ─► 127.0.0.1:9101/9102/9103 ─► relay.py ─► YouTube / Twitch / Facebook
programme player ─► :9300 ────┘
```

- `relay.py` and the stream keys don't change. The channel never sees a key.
- `station.py` changes one line: it sends its video to port 9201 instead of straight to the relays.
- Programmes are prepared once in the stream's exact format, so they play with no live re-encoding (almost no CPU).
- The cut back to the World Desk waits for its next keyframe, so viewers see a clean cut.
- If a programme file is missing or damaged it is skipped. If a programme stops early, the World Desk comes straight back.

Tested on a copy of the setup with `relay.py`'s own copy command: the relay keeps running through every cut, the video has
no gaps or backward timestamps, and the recording decodes without errors.

## Files

| File | What it does |
|---|---|
| `channel.py` | The channel: passes the World Desk through, plays programmes on schedule. `run`, `check`, `guide` |
| `schedule.json` | The programme schedule: programmes (lists of files) and the times they air, in Nairobi time |
| `prepare.py` | Converts an episode or makes a channel card in the stream's exact format; `check` tests a file |
| `build_media.sh` | Builds all cards and episodes into a media folder |
| `skyhaven-tv.service` | The systemd service |

## Install on the stream server (once)

Run as root. The repo is public, so it clones without a login.

1. Get the code and the videos:
   ```bash
   apt-get install -y git-lfs
   git clone -b main https://github.com/75647737/skyhaven-Private-.git /opt/skyhaven-tv
   cd /opt/skyhaven-tv && git lfs pull --include "videos/*.mp4"
   ```
2. **Match the sound.** Programmes must use the same sample rate as the World Desk's sound, or the relay's copy gets
   duplicate timestamps. Read the music's rate:
   ```bash
   ffprobe -v error -show_entries stream=sample_rate -of csv=p=0 /opt/world-desk-music/skytrade-2.wav
   ```
   If it isn't `48000`, change `SKYHAVEN_TV_AUDIO_RATE` in `tools/stream/skyhaven-tv.service` to that number and run the
   next step with `SKYHAVEN_TV_AUDIO_RATE=<number>` in front.
3. Build the media (about 2 minutes) and hand it to the stream user:
   ```bash
   tools/stream/build_media.sh /opt/skyhaven-tv/media
   chown -R skystream:skystream /opt/skyhaven-tv
   ```
4. Check the schedule and files:
   ```bash
   sudo -u skystream python3 /opt/skyhaven-tv/tools/stream/channel.py check
   ```
5. Start the channel, then point `station.py` at it (this is the one change to World Desk; a backup is kept):
   ```bash
   cp tools/stream/skyhaven-tv.service /etc/systemd/system/ && systemctl daemon-reload && systemctl enable --now skyhaven-tv
   cp /opt/world-desk-0.12/world-desk/station.py /opt/world-desk-0.12/world-desk/station.py.before-skyhaven
   sed -i 's/\*outputs(SHARE.values())/*outputs([9201])/' /opt/world-desk-0.12/world-desk/station.py
   grep -n "outputs(\[9201\])" /opt/world-desk-0.12/world-desk/station.py && systemctl restart world-desk-video
   ```
6. Test a programme now instead of waiting for the schedule:
   ```bash
   echo skyhaven > /var/lib/skyhaven-tv/play-now
   journalctl -u skyhaven-tv -f
   ```
   You should see `PROGRAMME skyhaven: on air`, `CUT: to the programme`, and about 3.5 minutes later
   `CUT: back to the World Desk`.

**To undo:** put the backup back and restart; the World Desk then goes straight to the relays again:
```bash
cp /opt/world-desk-0.12/world-desk/station.py.before-skyhaven /opt/world-desk-0.12/world-desk/station.py
systemctl restart world-desk-video && systemctl disable --now skyhaven-tv
```

## Everyday use

- **Change the schedule:** edit `schedule.json`. The channel reloads it every second; a broken edit is ignored and the last
  good schedule keeps running (`channel.py check` shows what's wrong).
- **Add an episode:** add a `clip` line to `build_media.sh` (or run `prepare.py video IN.mp4 OUT.ts`), add the file to a
  programme in `schedule.json`, then `channel.py check`.
- **See the programme guide:** `python3 channel.py guide 24`. The current and next programmes are also written to
  `/var/lib/skyhaven-tv/guide.json`, ready for the World Desk page to show "Now / Next".
- **Update the code:** `cd /opt/skyhaven-tv && git pull && systemctl restart skyhaven-tv`.
