"""After a meeting, rewrite its transcript so that Bangla comes out as Bangla.

The live transcript comes from an English model. This reads the audio the relay kept and, if anyone spoke
Bangla, transcribes the meeting again: a Bangla model for Bangla, the English model for English. The result
replaces the live transcript. It works only while no meeting is on, and deletes the audio when it is done.

The two models in ~/teams-notetaker/models on the server:
  lid         Systran/faster-whisper-base, only to tell the languages apart
  bangla-ct2  bengaliAI/tugstugi_bengaliai-asr_whisper-medium, converted with
              ct2-transformers-converter --quantization int8 --copy_files tokenizer.json preprocessor_config.json
"""
import gc
import json
import os
import re
import resource
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone

DATA = os.environ.get("DATA_DIR", "/data")
MODELS = os.environ.get("MODELS_DIR", "/models")
THREADS = int(os.environ.get("OMP_NUM_THREADS", "2"))
QUIET = 30  # seconds without new audio before a meeting counts as over
ENGLISH_SURE = 0.8  # the English model makes nonsense of Bangla, so it gets only what is clearly English
LONGEST, GAP = 28, 3  # seconds: what a model takes in one go, and the pause that ends a turn
# One wording at a time: weighing five takes several times the memory on long turns, which this server has not got.
EFFORT = {"beam_size": 1, "best_of": 1}
TRIES, KEEP = 3, 24 * 3600  # audio is deleted after this many failures, or this long, whatever happens


def vexa(path):
    req = urllib.request.Request(os.environ.get("VEXA_URL", "http://vexa:8056") + path,
                                 headers={"X-API-Key": os.environ.get("VEXA_API_KEY", "")})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def busy():
    """Whether a meeting is on. When Vexa cannot say, assume so: live transcription comes first."""
    try:
        status = vexa("/bots/status")
    except (OSError, ValueError):
        return True
    return bool(status.get("running_bots", status.get("running", [])))


def epoch(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def who_spoke(meeting_id):
    """[(start, end, speaker)] from the live transcript, the only place the names are."""
    try:
        segments = vexa(f"/transcripts/by-id/{meeting_id}").get("segments", [])
    except (OSError, ValueError):
        return []
    found = []
    for s in segments:
        if s.get("speaker") and s.get("absolute_start_time"):
            start = epoch(s["absolute_start_time"])
            end = epoch(s["absolute_end_time"]) if s.get("absolute_end_time") else start + 3
            found.append((start, max(end, start), s["speaker"]))
    return found


def speaker_at(start, end, segments):
    """Whoever the live transcript had speaking most during these seconds, or else just before or after."""
    shared = {}
    for a, b, name in segments:
        both = min(end, b) - max(start, a)
        if both > 0:
            shared[name] = shared.get(name, 0) + both
    if shared:
        return max(shared, key=shared.get)
    near = min(segments, key=lambda s: max(s[0] - end, start - s[1]), default=None)
    return near[2] if near and max(near[0] - end, start - near[1]) <= 15 else "Speaker"


def turns(scored, segments):
    """Neighbouring pieces in one language from one speaker, put together.

    A model takes as long over two seconds as over thirty, so this is what keeps a long meeting from taking hours.
    """
    found = []  # [start, end, language, speaker, [audio]]
    for (start, end, audio), _, en in scored:
        language, speaker = "en" if en >= ENGLISH_SURE else "bn", speaker_at(start, end, segments)
        last = found[-1] if found else None
        if last and last[2:4] == [language, speaker] and start - last[1] <= GAP and end - last[0] <= LONGEST:
            last[1] = end
            last[4].append(audio)
        else:
            found.append([start, end, language, speaker, [audio]])
    return found


def rewrite(utterances, detect, transcriber, segments):
    """The meeting's lines as [{time, speaker, text}], or None if nobody spoke Bangla.

    utterances is [(start, end, audio)]; detect(audio) gives how likely (Bangla, English) is;
    transcriber("bn" or "en") loads that model and gives a function from [audio] to text.
    """
    scored = [(u, *detect(u[2])) for u in utterances]
    del detect  # its model is not needed any more, and the next ones are large
    gc.collect()
    if not any(bn >= 0.1 and bn > en and end - start >= 1.5 for (start, end, _), bn, en in scored):
        return None
    spoken = turns(scored, segments)
    texts = [""] * len(spoken)
    for language in ("bn", "en"):
        wanted = [i for i, turn in enumerate(spoken) if turn[2] == language]
        if wanted:
            say = transcriber(language)
            for i in wanted:
                texts[i] = say(spoken[i][4])
            del say
            gc.collect()  # one big model at a time
    return [{"time": datetime.fromtimestamp(start, timezone.utc).isoformat().replace("+00:00", "Z"),
             "speaker": speaker, "text": text}
            for (start, _, _, speaker, _), text in zip(spoken, texts) if re.search(r"\w", text)]


def sound(samples):
    """The 16-bit samples as the models want them."""
    import numpy

    return numpy.asarray(samples, numpy.float32) / 32768


def utterances(folder):
    """The kept audio cut into [(start, end, samples)] at the pauses, in the order spoken.

    The samples stay on disk until they are needed, so a long meeting takes no more memory than a short one.
    """
    import numpy
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    options = VadOptions(min_silence_duration_ms=500, max_speech_duration_s=15, speech_pad_ms=200)
    found = []
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if name.endswith(".pcm") and os.path.getsize(path):
            samples = numpy.memmap(path, numpy.int16, "r")
            began = int(name[:-4]) / 1000
            found += [(began + s["start"] / 16000, began + s["end"] / 16000, samples[s["start"]:s["end"]])
                      for s in get_speech_timestamps(sound(samples), options)]
    return sorted(found, key=lambda u: u[0])


def load(model):
    from faster_whisper import WhisperModel

    return WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=THREADS, local_files_only=True)


def detector():
    model = load(os.path.join(MODELS, "lid"))

    def detect(audio):
        _, info = model.transcribe(sound(audio), language=None)  # the words are never read, so this only guesses
        scores = dict(info.all_language_probs)
        return scores.get("bn", 0), scores.get("en", 0)

    return detect


def transcriber(language):
    if language == "bn":
        model, options = load(os.path.join(MODELS, "bangla-ct2")), {"without_timestamps": True}
    else:
        model = load(os.environ.get("WHISPER_MODEL", "Systran/faster-whisper-small.en"))
        options = {"hotwords": os.environ.get("NAMES") or None}

    def say(pieces):
        import numpy

        while busy():  # a new meeting has started: its live transcript needs the processor
            time.sleep(30)
        breath = numpy.zeros(4800, numpy.float32)  # 0.3 s, so words from two pieces do not run together
        audio = numpy.concatenate([x for piece in pieces for x in (sound(piece), breath)])
        segments, _ = model.transcribe(audio, language=language, condition_on_previous_text=False, **EFFORT,
                                       **options)
        return " ".join(s.text.strip() for s in segments
                        if not (s.no_speech_prob > 0.6 and s.avg_logprob < -1))

    return say


def peak_memory():
    """The most this process has used, in GB."""
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6  # Linux counts in KB


def meeting(meeting_id):
    """Rewrite one meeting's transcript, if it needs it."""
    begun = time.monotonic()
    folder = os.path.join(DATA, "audio", meeting_id)
    spoken = utterances(folder)
    lines = rewrite(spoken, detector(), transcriber, who_spoke(meeting_id)) if spoken else None
    seconds = sum(end - start for start, end, _ in spoken)
    if not lines:
        print(f"meeting {meeting_id}: no Bangla in {seconds:.0f} s of speech, the live transcript stays", flush=True)
        return
    if not os.path.isdir(folder):  # deleted from the panel while this was at work
        return
    os.makedirs(os.path.join(DATA, "transcripts"), exist_ok=True)
    path = os.path.join(DATA, "transcripts", f"{meeting_id}.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(lines, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)
    print(f"meeting {meeting_id}: rewrote {seconds:.0f} s of speech as {len(lines)} lines "
          f"in {time.monotonic() - begun:.0f} s, peak memory {peak_memory():.1f} GB", flush=True)


def waiting(now):
    """Meetings whose audio has stopped arriving."""
    root = os.path.join(DATA, "audio")
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        folder = os.path.join(root, name)
        try:
            newest = max([os.path.getmtime(os.path.join(folder, f)) for f in os.listdir(folder)]
                         or [os.path.getmtime(folder)])
        except FileNotFoundError:  # deleted from the panel just now
            continue
        if now - newest >= QUIET:
            yield name, folder, now - newest


def attempt(name):
    return subprocess.run([sys.executable, "-u", os.path.abspath(__file__), "--meeting", name]).returncode == 0


def look(now, run=attempt):
    """One round: handle each finished meeting, and delete its audio once that is settled."""
    for name, folder, age in list(waiting(now)):
        if age < KEEP:
            if busy():
                return
            if not os.path.isdir(folder):  # deleted from the panel meanwhile
                continue
            note = os.path.join(folder, "tries")
            tries = 0
            if os.path.exists(note):
                with open(note) as f:
                    tries = int(f.read() or 0)
            if tries < TRIES:
                # Counted before the attempt, so one that takes the whole container down counts too.
                stamp = os.path.getmtime(folder)
                with open(note, "w") as f:
                    f.write(str(tries + 1))
                os.utime(note, (stamp - QUIET, stamp - QUIET))  # writing the note is not new audio
                if not run(name) and tries + 1 < TRIES:
                    continue
        shutil.rmtree(folder, ignore_errors=True)


def main():
    if sys.argv[1:2] == ["--meeting"]:
        return meeting(sys.argv[2])
    print("waiting for finished meetings", flush=True)
    while True:
        look(time.time())
        time.sleep(30)


if __name__ == "__main__":
    main()
