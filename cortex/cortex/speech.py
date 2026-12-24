import html
import os
import re
from functools import lru_cache

# The first line of a Teams transcript without speaker names, which has no WEBVTT line.
CUE = re.compile(r"(\d+:\d\d:\d\d\.\d+)[ \t]+-->[ \t]+(\d+:\d\d:\d\d\.\d+)[ \t]*(?=\n|$)")


class Unavailable(RuntimeError):
    """This worker cannot do speech recognition. The message is safe to show."""


def timestamp(x):
    a = x.replace(",", ".").split(":")
    return sum(float(v) * 60**i for i, v in enumerate(reversed(a)))


# <v Name> or <v.loud.other Name>
VOICE = re.compile(r"<v(?:\.[^\s>]*)?[ \t\n]+([^>]*)>")


def voices(body):
    """Split a cue into (speaker, text) parts, one per voice tag."""
    pieces = VOICE.split(body)
    speakers = ["Unknown"] + [html.unescape(x).strip() or "Unknown" for x in pieces[1::2]]
    out = []
    for speaker, piece in zip(speakers, pieces[0::2]):
        text = " ".join(html.unescape(re.sub(r"<[^>]*>", "", piece)).split())
        if text:
            out.append((speaker, text))
    return out


def parse(text):
    """Preserve native cue times and speaker names; plain text gets unknown timestamps."""
    out = []

    def add(start, end, speaker, body, timed):
        out.append(
            {"id": f"s{len(out) + 1}", "start": start, "end": end, "speaker": speaker, "text": body, "timed": timed}
        )

    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if CUE.match(text.lstrip()):
        # Times on their own lines, each followed by what was said, with or without blank lines between.
        cues = []
        for line in text.split("\n"):
            if found := CUE.match(line.strip()):
                cues.append((found, []))
            elif line.strip():
                cues[-1][1].append(line.strip())
        for found, lines in cues:
            if lines:
                add(timestamp(found[1]), timestamp(found[2]), "Unknown", " ".join(lines), True)
    elif text.startswith("WEBVTT"):
        for block in re.split(r"\n[ \t]*\n", text):
            lines = block.strip("\n").split("\n")
            if re.match(r"(NOTE|STYLE|REGION)(\s|$)", lines[0]):
                continue
            idx = next((i for i, line in enumerate(lines) if "-->" in line), None)
            if idx is None:
                continue
            a, b = lines[idx].split("-->", 1)
            settings = b.split()
            if not settings:
                raise ValueError("Cue without an end time")
            start, end = timestamp(a.strip()), timestamp(settings[0])
            for speaker, body in voices("\n".join(lines[idx + 1 :])):
                add(start, end, speaker, body, True)
    else:
        for line in text.split("\n"):
            if line.strip():
                add(0.0, 0.0, "Unknown", line.strip(), False)
    if not out:
        raise ValueError("No transcript segments found")
    return out


@lru_cache(maxsize=2)
def model(name):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise Unavailable(
            "Speech recognition is not installed on this worker. Audio needs the speech worker image (faster-whisper)."
        ) from None

    return WhisperModel(
        name, device=os.getenv("CORTEX_ASR_DEVICE", "cpu"), compute_type=os.getenv("CORTEX_ASR_COMPUTE", "int8")
    )


@lru_cache(maxsize=1)
def diarizer(name):
    from pyannote.audio import Pipeline

    return Pipeline.from_pretrained(name, token=os.getenv("HF_TOKEN") or None)


def transcribe(path, vocabulary=()):
    m = model(os.getenv("CORTEX_ASR_MODEL", "large-v3"))
    segments, _info = m.transcribe(
        str(path),
        task="transcribe",
        multilingual=True,
        word_timestamps=True,
        vad_filter=True,
        condition_on_previous_text=False,
        initial_prompt="Bangla and English workplace conversation. Vocabulary: " + ", ".join(vocabulary[:40]),
        beam_size=5,
    )
    out = []
    for s in segments:
        if s.text.strip():
            out.append(
                {
                    "id": f"s{len(out) + 1}",
                    "start": s.start,
                    "end": s.end,
                    "speaker": "Unknown",
                    "text": s.text.strip(),
                    "timed": True,
                    "avg_logprob": s.avg_logprob,
                    "review": s.avg_logprob < -0.8,
                    "words": [
                        {"text": w.word, "start": w.start, "end": w.end, "probability": w.probability}
                        for w in (s.words or [])
                    ],
                }
            )
    if not out:
        raise ValueError("No speech recognized")
    name = os.getenv("CORTEX_DIARIZATION_MODEL")
    if name:
        # Decode to mono WAV for diarization; never identify a person from their voice.
        import subprocess
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as d:
            wav = Path(d) / "mono.wav"
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "16000", str(wav)],
                check=True,
                timeout=1800,
            )
            annotation = diarizer(name)(str(wav)).exclusive_speaker_diarization
            turns = list(annotation.itertracks(yield_label=True))
            for s in out:
                matches = [(max(0, min(s["end"], t.end) - max(s["start"], t.start)), label) for t, _, label in turns]
                if matches and max(matches)[0] > 0:
                    s["speaker"] = max(matches)[1]
    return out
