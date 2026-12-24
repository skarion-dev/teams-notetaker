"""End-to-end check on the server, run inside the notetaker container: python check.py speech.wav
Sends real speech through the relay and Whisper, then checks that Pause and Resume behave."""
import base64
import json
import os
import sys
import time
import urllib.request

audio = open(sys.argv[1], "rb").read()
relay, panel = "http://127.0.0.1:18501", "http://127.0.0.1:18500"


def send():
    b = "xx"
    fields = "".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                     for k, v in (("model", "whisper-1"), ("response_format", "verbose_json")))
    body = (fields + f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
            "Content-Type: audio/wav\r\n\r\n").encode() + audio + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(relay + "/v1/audio/transcriptions", body, {
        "Authorization": "Bearer " + os.environ["RELAY_TOKEN"],
        "Content-Type": "multipart/form-data; boundary=" + b})
    start = time.time()
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r), time.time() - start


def press(action):
    auth = base64.b64encode(f"skarion:{os.environ['PANEL_PASSWORD']}".encode()).decode()
    req = urllib.request.Request(panel + "/api/" + action, b"", {"Authorization": "Basic " + auth, "X-Panel": "1"})
    urllib.request.urlopen(req, timeout=30).read()


result, took = send()
print(f"transcribed {result.get('duration', 0):.1f}s of speech in {took:.1f}s: {result.get('text', '').strip()}")
press("pause")
try:
    result, took = send()
    print(f"while paused: {result['text']!r} ({took:.2f}s)")
finally:
    press("resume")
result, _ = send()
print(f"just after resume, same clip resent: {result['text']!r}")
