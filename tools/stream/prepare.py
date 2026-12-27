"""Prepares Skyhaven TV media in the exact format the World Desk stream uses, so programmes play without re-encoding.

  prepare.py video IN.mp4 OUT.ts          one episode or clip (any size; adds silence if it has no sound)
  prepare.py card OUT.ts SECONDS LINE...  a channel card: navy background, the lines in cream, quiet sound
  prepare.py check FILE.ts                says whether a file matches the stream format

Stream format (must match station.py's encode()): 1280x720, 24 fps, H.264 3000k with a keyframe every 2 s,
AAC 160k stereo at RATE (default 48000; set SKYHAVEN_TV_AUDIO_RATE to the World Desk music's sample rate), MPEG-TS. Sound that is already AAC-LC at RATE in stereo is copied untouched (every re-compression makes voices more garbled); other sound gets one fixed volume change towards -16 LUFS and is encoded at 192k.
Needs ffmpeg. Fonts come from the repo's fonts/ folder.
"""
import json
import os
import subprocess
import sys

W, H, FPS = 1280, 720, 24
RATE = int(os.environ.get("SKYHAVEN_TV_AUDIO_RATE", "48000"))   # must equal the World Desk sound's rate
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FONT = os.path.join(REPO, "fonts", "Montserrat-SemiBold.ttf")
NAVY, CREAM, RED = "0x1d2b45", "0xf3ead8", "0xc0392b"

VIDEO = ["-fps_mode", "cfr", "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
         "-b:v", "3000k", "-maxrate", "3000k", "-bufsize", "6000k", "-g", str(FPS * 2), "-keyint_min", str(FPS * 2),
         "-sc_threshold", "0", "-x264-params", "nal-hrd=cbr"]
AUDIO = ["-c:a", "aac", "-b:a", "160k", "-ar", str(RATE), "-ac", "2", "-aac_pns", "0"]
TS = ["-flags", "+global_header", "-mpegts_flags", "+resend_headers", "-f", "mpegts"]
FIT = (f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color={NAVY},"
       f"fps={FPS},format=yuv420p,setsar=1")


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit("ffmpeg failed:\n" + r.stderr[-2000:])


def has_audio(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                          "-of", "csv=p=0", path], capture_output=True, text=True).stdout
    return bool(out.strip())


def steady_gain(src, target=-16.0, peak_limit=-1.5):
    """One fixed volume change (dB) for the whole file: brings it towards -16 LUFS without letting its loudest peak pass
    -1.5 dBTP. A fixed gain keeps the mix exactly as made; a live loudness filter pumps voices up and down."""
    err = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", src, "-map", "0:a:0", "-af", "ebur128=peak=true",
                          "-f", "null", "-"], capture_output=True, text=True).stderr
    summary = err[err.rfind("Summary:"):]
    loud = peak = None
    for line in summary.splitlines():
        line = line.strip()
        if line.startswith("I:"):
            loud = float(line.split()[1])
        elif line.startswith("Peak:"):
            peak = float(line.split()[1])
    if loud is None or loud < -70:
        return 0.0
    gain = target - loud
    if peak is not None:
        gain = min(gain, peak_limit - peak)
    return round(gain, 2)


def audio_format(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                          "stream=codec_name,profile,sample_rate,channels", "-of", "csv=p=0", path],
                         capture_output=True, text=True).stdout.strip()
    return out.split(",") if out else []


def video(src, out):
    """Every time sound is compressed again, voices lose detail and start to sound garbled. So sound that is already
    AAC-LC at the stream's rate in stereo is copied untouched; only other sound is re-encoded (at 192k, one fixed gain)."""
    fmt = audio_format(src)
    if fmt[:4] == ["aac", "LC", str(RATE), "2"]:
        inputs, amap, acodec = ["-i", src], ["-map", "0:a:0"], ["-c:a", "copy"]
    elif fmt:
        gain = steady_gain(src)
        inputs, amap = ["-i", src], ["-map", "0:a:0", "-af", f"volume={gain}dB,aresample={RATE}"]
        acodec = AUDIO[:2] + ["-b:a", "192k"] + AUDIO[4:]
    else:
        inputs = ["-i", src, "-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=stereo"]
        amap, acodec = ["-map", "1:a:0", "-shortest"], AUDIO
    run(["ffmpeg", "-nostdin", "-v", "error", "-y", *inputs, "-map", "0:v:0", "-vf", FIT, *amap, *VIDEO, *acodec, *TS, out])


def esc(text):
    return text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\u2019").replace("%", "\\%")


def card(out, seconds, lines):
    """A simple, original channel card. The first line is large, the others smaller; a thin red line under the first."""
    seconds = float(seconds)
    draws, y = [], H // 2 - 40 * len(lines)
    for i, line in enumerate(lines):
        size = 64 if i == 0 else 30
        draws.append(f"drawtext=fontfile='{FONT}':text='{esc(line)}':fontsize={size}:fontcolor={CREAM}:"
                     f"x=(w-text_w)/2:y={y}:alpha='min(1,t/0.6)*min(1,({seconds}-t)/0.6)'")
        if i == 0:
            draws.append(f"drawbox=x=(iw-220)/2:y={y + 86}:w=220:h=4:color={RED}:t=fill")
        y += 110 if i == 0 else 48
    tone = f"sine=f=392:d={seconds},volume=0.04,afade=t=in:d=0.6,afade=t=out:st={max(seconds - 0.8, 0)}:d=0.8"
    run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={NAVY}:s={W}x{H}:r={FPS}:d={seconds}",
         "-f", "lavfi", "-i", tone + f",aresample={RATE}", "-map", "0:v", "-map", "1:a", "-vf", ",".join(draws) + ",format=yuv420p",
         "-t", str(seconds), *VIDEO, *AUDIO, *TS, out])


def check(path):
    info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
                                     capture_output=True, text=True).stdout or "{}")
    v = next((s for s in info.get("streams", []) if s["codec_type"] == "video"), None)
    a = next((s for s in info.get("streams", []) if s["codec_type"] == "audio"), None)
    problems = []
    if not v or (v["codec_name"], v["width"], v["height"], v["r_frame_rate"]) != ("h264", W, H, f"{FPS}/1"):
        problems.append("video is not H.264 1280x720 at 24 fps")
    if not a or (a["codec_name"], a.get("sample_rate"), a.get("channels")) != ("aac", str(RATE), 2):
        problems.append(f"sound is not AAC {RATE} Hz stereo")
    if info.get("format", {}).get("format_name") != "mpegts":
        problems.append("file is not MPEG-TS")
    return problems, float(info.get("format", {}).get("duration", 0))


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["video"] and len(a) == 3:
        video(a[1], a[2])
    elif a[:1] == ["card"] and len(a) >= 4:
        card(a[1], a[2], a[3:])
    elif a[:1] == ["check"] and len(a) == 2:
        problems, secs = check(a[1])
        print(f"{a[1]}: {secs:.1f} s, " + ("OK" if not problems else "; ".join(problems)))
        sys.exit(1 if problems else 0)
    else:
        sys.exit(__doc__)
