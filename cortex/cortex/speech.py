import re, os, html
from functools import lru_cache


def timestamp(x):
    a = x.replace(",", ".").split(":")
    return sum(float(v) * 60**i for i, v in enumerate(reversed(a)))


def parse(text):
    """Preserve native cue times and speaker names; plain text gets unknown timestamps."""
    out = []
    if text.lstrip("\ufeff").startswith("WEBVTT"):
        for block in re.split(r"\n\s*\n", text.replace("\r", "")):
            lines = block.splitlines()
            idx = next((i for i, l in enumerate(lines) if "-->" in l), None)
            if idx is None:
                continue
            a, b = lines[idx].split("-->", 1)
            body = " ".join(lines[idx + 1 :])
            m = re.search(r"<v\s+([^>]+)>", body)
            clean = html.unescape(re.sub(r"<[^>]+>", "", body)).strip()
            if clean:
                out.append(
                    {
                        "id": f"s{len(out) + 1}",
                        "start": timestamp(a.strip()),
                        "end": timestamp(b.strip().split()[0]),
                        "speaker": html.unescape(m.group(1)) if m else "Unknown",
                        "text": clean,
                        "timed": True,
                    }
                )
    else:
        for line in text.splitlines():
            if line.strip():
                out.append(
                    {
                        "id": f"s{len(out) + 1}",
                        "start": 0.0,
                        "end": 0.0,
                        "speaker": "Unknown",
                        "text": line.strip(),
                        "timed": False,
                    }
                )
    if not out:
        raise ValueError("No transcript segments found")
    return out


@lru_cache(maxsize=2)
def model(name):
    from faster_whisper import WhisperModel

    return WhisperModel(
        name, device=os.getenv("CORTEX_ASR_DEVICE", "cpu"), compute_type=os.getenv("CORTEX_ASR_COMPUTE", "int8")
    )


@lru_cache(maxsize=1)
def diarizer(name):
    from pyannote.audio import Pipeline

    return Pipeline.from_pretrained(name, token=os.getenv("HF_TOKEN") or None)


def transcribe(path, vocabulary=()):
    m = model(os.getenv("CORTEX_ASR_MODEL", "large-v3"))
    segments, info = m.transcribe(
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
        import subprocess, tempfile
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
