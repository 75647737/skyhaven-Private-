"""Skyhaven TV: runs the stream like a TV channel. The World Desk is the house programme; at the times in schedule.json the
channel cuts to a Skyhaven programme block (ident, episode, end card) and then back to the World Desk.

  channel.py run              the channel (systemd runs this as skyhaven-tv.service)
  channel.py check            checks schedule.json and every media file, and prints the next 10 programmes
  channel.py guide [HOURS]    prints the programme guide (default: the next 24 hours)

How it fits the World Desk (nothing else changes, and it never sees a stream key):
  station.py ─► 127.0.0.1:9201 ─┐
                                ├─► this channel ─► 127.0.0.1:9101/9102/9103 ─► relay.py ─► YouTube / Twitch / Facebook
  programme player ─► :9300 ────┘
It passes the World Desk through untouched. For a programme it plays the prepared files (already in the stream's format,
so nothing is re-encoded) and passes those instead, then waits for the World Desk's next keyframe and cuts back cleanly.

Safe by design: a missing or damaged programme file is skipped; if a programme stops early, the World Desk comes straight
back; if this program itself stops, systemd starts it again within seconds.
To play a programme now (for a test), write its name to STATE/play-now, e.g.:  echo skyhaven > /var/lib/skyhaven-tv/play-now
"""
import datetime as dt
import json
import os
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prepare  # noqa: E402

SCHEDULE = os.environ.get("SKYHAVEN_TV_SCHEDULE", os.path.join(HERE, "schedule.json"))
STATE = os.environ.get("SKYHAVEN_TV_STATE", "/var/lib/skyhaven-tv")
DESK_IN = int(os.environ.get("SKYHAVEN_TV_DESK_PORT", "9201"))       # station.py sends here after the one-line change
PROG_IN = int(os.environ.get("SKYHAVEN_TV_PROG_PORT", "9300"))       # the programme player sends here
OUTS = [int(p) for p in os.environ.get("SKYHAVEN_TV_OUT_PORTS", "9101,9102,9103").split(",")]  # relay.py reads these
VIDEO_PID = 0x100            # ffmpeg's first stream; both station.py and prepare.py put the picture first
PROG_QUIET, RETURN_WAIT = 0.6, 3.0   # seconds without programme data = it ended; longest wait for a World Desk keyframe
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def load():
    with open(SCHEDULE) as f:
        s = json.load(f)
    s["tz"] = ZoneInfo(s.get("timezone", "UTC"))
    for slot in s["slots"]:
        if slot["programme"] not in s["programmes"]:
            raise ValueError(f"slot uses unknown programme {slot['programme']!r}")
        days = slot.get("days", "daily")
        slot["days"] = DAYS if days == "daily" else [d.lower()[:3] for d in days]
    return s


def media_path(s, name):
    return name if os.path.isabs(name) else os.path.join(s.get("media", os.path.join(HERE, "media")), name)


def upcoming(s, start, hours):
    """(local time, programme name) for every slot from start, in order."""
    out, day = [], start.date()
    end = start + dt.timedelta(hours=hours)
    while dt.datetime.combine(day, dt.time(), s["tz"]) <= end:
        for slot in s["slots"]:
            if DAYS[day.weekday()] in slot["days"]:
                for at in slot["at"]:
                    h, m = map(int, at.split(":"))
                    t = dt.datetime.combine(day, dt.time(h, m), s["tz"])
                    if start <= t <= end:
                        out.append((t, slot["programme"]))
        day += dt.timedelta(days=1)
    return sorted(out)


def playable(s, name):
    """The programme's files that exist and match the stream format, plus a note for each one skipped."""
    files, notes = [], []
    for item in s["programmes"][name]["items"]:
        path = media_path(s, item)
        problems, secs = prepare.check(path) if os.path.exists(path) else (["missing"], 0)
        if problems:
            notes.append(f"skipped {item}: {', '.join(problems)}")
        else:
            files.append((path, secs))
    return files, notes


class Channel:
    def __init__(self):
        self.s = load()
        self.desk = self.sock(DESK_IN)
        self.prog = self.sock(PROG_IN)
        self.out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.mode = "desk"            # desk | programme | returning
        self.last_prog = self.returning_since = 0.0
        self.player = None
        self.now_title = "World Desk"
        self.lock = threading.Lock()
        os.makedirs(STATE, exist_ok=True)

    @staticmethod
    def sock(port):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024 * 1024)
        s.bind(("127.0.0.1", port))
        return s

    def send(self, data):
        for port in OUTS:
            try:
                self.out.sendto(data, ("127.0.0.1", port))
            except OSError:
                pass                  # a relay that isn't running must never stop the others

    @staticmethod
    def keyframe(data):
        """True if this datagram starts a picture keyframe (random access point on the video stream)."""
        for i in range(0, len(data) - 187, 188):
            if data[i] != 0x47 or not data[i + 1] & 0x40:
                continue
            pid = ((data[i + 1] & 0x1F) << 8) | data[i + 2]
            if pid == VIDEO_PID and (data[i + 3] >> 4) & 2 and data[i + 4] and data[i + 5] & 0x40:
                return True
        return False

    def play(self, name):
        with self.lock:
            if self.player and self.player.poll() is None:
                log(f"PROGRAMME {name}: not started, another programme is still on")
                return
            files, notes = playable(self.s, name)
            for n in notes:
                log(f"PROGRAMME {name}: {n}")
            if not files:
                log(f"PROGRAMME {name}: nothing playable, staying on the World Desk")
                return
            lst = tempfile.NamedTemporaryFile("w", suffix=".txt", dir=STATE, delete=False)
            lst.write("".join(f"file '{p}'\n" for p, _ in files))
            lst.close()
            self.now_title = self.s["programmes"][name].get("title", name)
            log(f"PROGRAMME {name}: on air, {len(files)} files, {sum(t for _, t in files) / 60:.1f} min")
            self.player = subprocess.Popen(
                ["ffmpeg", "-nostdin", "-v", "error", "-re", "-f", "concat", "-safe", "0", "-i", lst.name,
                 "-map", "0", "-c", "copy", "-mpegts_flags", "+resend_headers", "-f", "mpegts",
                 f"udp://127.0.0.1:{PROG_IN}?pkt_size=1316"], stdin=subprocess.DEVNULL)

    def scheduler(self):
        played = set()
        while True:
            try:
                self.s = load()
            except Exception as e:  # a broken edit of schedule.json keeps the last good schedule
                log(f"SCHEDULE: not reloaded ({e})")
            now = dt.datetime.now(self.s["tz"]).replace(second=0, microsecond=0)
            for t, name in upcoming(self.s, now - dt.timedelta(seconds=59), 0.02):
                key = (t.isoformat(), name)
                late = dt.datetime.now(self.s["tz"]) - t
                if key not in played and dt.timedelta(0) <= late < dt.timedelta(seconds=60):
                    played.add(key)
                    self.play(name)
            ask = os.path.join(STATE, "play-now")
            if os.path.exists(ask):
                name = open(ask).read().strip()
                os.remove(ask)
                if name in self.s["programmes"]:
                    self.play(name)
                else:
                    log(f"PLAY-NOW: unknown programme {name!r}")
            self.write_guide()
            time.sleep(1)

    def write_guide(self):
        nxt = upcoming(self.s, dt.datetime.now(self.s["tz"]), 24)
        data = {"now": self.now_title if self.mode != "desk" else "World Desk",
                "next": [{"at": t.isoformat(timespec="minutes"),
                          "title": self.s["programmes"][n].get("title", n)} for t, n in nxt[:5]]}
        tmp = os.path.join(STATE, "guide.json.tmp")
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, os.path.join(STATE, "guide.json"))

    def run(self):
        threading.Thread(target=self.scheduler, daemon=True).start()
        log(f"CHANNEL: World Desk in on :{DESK_IN}, programmes on :{PROG_IN}, out to {OUTS}")
        while True:
            ready, _, _ = select.select([self.desk, self.prog], [], [], 0.1)
            now = time.monotonic()
            if self.prog in ready:
                data = self.prog.recv(65536)
                if self.mode != "programme":
                    log("CUT: to the programme")
                    self.mode = "programme"
                self.last_prog = now
                self.send(data)
            if self.desk in ready:
                data = self.desk.recv(65536)
                if self.mode == "desk":
                    self.send(data)
                elif self.mode == "returning" and (self.keyframe(data) or now - self.returning_since > RETURN_WAIT):
                    log("CUT: back to the World Desk")
                    self.mode, self.now_title = "desk", "World Desk"
                    self.send(data)
            if self.mode == "programme" and now - self.last_prog > PROG_QUIET:
                self.mode, self.returning_since = "returning", now


def guide(hours=24.0):
    s = load()
    for t, name in upcoming(s, dt.datetime.now(s["tz"]), hours):
        files, _ = playable(s, name)
        mins = sum(secs for _, secs in files) / 60
        print(f"{t:%a %d %b %H:%M}  {s['programmes'][name].get('title', name)}  ({mins:.1f} min)")


def check():
    s = load()
    ok = True
    for name, prog in s["programmes"].items():
        files, notes = playable(s, name)
        print(f"{name}: {prog.get('title', name)}, {len(files)}/{len(prog['items'])} files ready, "
              f"{sum(t for _, t in files) / 60:.1f} min")
        for n in notes:
            print("   ", n)
            ok = False
    print("\nNext 10 programmes:")
    for t, name in upcoming(s, dt.datetime.now(s["tz"]), 24 * 8)[:10]:
        print(f"  {t:%a %d %b %H:%M}  {s['programmes'][name].get('title', name)}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a == ["run"]:
        Channel().run()
    elif a == ["check"]:
        check()
    elif a[:1] == ["guide"]:
        guide(float(a[1]) if len(a) > 1 else 24.0)
    else:
        sys.exit(__doc__)
