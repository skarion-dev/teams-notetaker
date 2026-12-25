"""After a meeting, rewrite its transcript so that Bangla comes out as Bangla.

The live transcript comes from an English model. This reads the audio the relay kept and, if anyone spoke
Bangla, transcribes the meeting again: a Bangla model for Bangla, the English model for English. The result
replaces the live transcript. It works only while no meeting is on, and deletes the audio when it is done.

When storage is on (DATA_DIR/archive/settings.json exists), the audio is first mixed into one recording,
DATA_DIR/archive/audio/<meeting>.m4a (.wav if that cannot be made), for archive.py to upload. If that fails,
the audio is kept for up to a week and tried again.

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
import wave
from datetime import datetime, timezone
from fractions import Fraction

DATA = os.environ.get("DATA_DIR", "/data")
MODELS = os.environ.get("MODELS_DIR", "/models")
THREADS = int(os.environ.get("OMP_NUM_THREADS", "2"))
QUIET = 30  # seconds without new audio before a meeting counts as over
ENGLISH_SURE = 0.8  # the English model makes nonsense of Bangla, so it gets only what is clearly English
LONGEST, GAP = 28, 3  # seconds: what a model takes in one go, and the pause that ends a turn
# One wording at a time: weighing five takes several times the memory on long turns, which this server has not got.
EFFORT = {"beam_size": 1, "best_of": 1}
TRIES, KEEP = 3, 24 * 3600  # the rewrite is given up after this many failures, or this long
MOST = 7 * 24 * 3600  # audio that cannot be made into a recording is deleted after this long
RATE, BLOCK = 16000, 60 * 16000  # samples a second, and how many are mixed at a time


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


def storing():
    return os.path.exists(os.path.join(DATA, "archive", "settings.json"))


def tracks(folder):
    """[(start ms, path, samples)] of the raw audio, earliest first."""
    found = []
    try:
        for name in os.listdir(folder):
            if name.endswith(".pcm"):
                path = os.path.join(folder, name)
                samples = os.path.getsize(path) // 2
                if samples:
                    found.append((int(name[:-4]), path, samples))
    except FileNotFoundError:  # deleted from the panel just now
        return []
    return sorted(found)


def mixed(found):
    """All tracks on one timeline, a block at a time: silence between them, overlaps added up and clipped."""
    import numpy

    first = found[0][0]
    placed = [((began - first) * RATE // 1000, path, samples) for began, path, samples in found]
    total = max(at + samples for at, _, samples in placed)
    for start in range(0, total, BLOCK):
        block = numpy.zeros(min(BLOCK, total - start), numpy.int32)
        for at, path, samples in placed:
            low, high = max(start, at), min(start + len(block), at + samples)
            if low < high:
                # Mapped anew for each block, so what has been read does not stay in memory.
                block[low - start:high - start] += numpy.memmap(path, numpy.int16, "r", (low - at) * 2, (high - low,))
        yield numpy.clip(block, -32768, 32767).astype(numpy.int16)


def write_m4a(path, blocks):
    import av

    with av.open(path, "w", format="mp4") as out:
        stream = out.add_stream("aac", rate=RATE)
        stream.codec_context.layout = "mono"
        stream.codec_context.bit_rate = 48000
        done = 0
        for block in blocks:
            frame = av.AudioFrame.from_ndarray(block.reshape(1, -1), format="s16", layout="mono")
            frame.sample_rate = RATE
            frame.time_base, frame.pts = Fraction(1, RATE), done  # older av has to be told where each block goes
            done += len(block)
            out.mux(stream.encode(frame))
        out.mux(stream.encode(None))


def write_wav(path, blocks):
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        for block in blocks:
            out.writeframes(block.tobytes())


def record(meeting_id):
    """Mix a meeting's audio into the one recording that will be saved."""
    folder = os.path.join(DATA, "audio", meeting_id)
    found = tracks(folder)
    if not found or not storing():
        return
    target = os.path.join(DATA, "archive", "audio", meeting_id)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    part, kind, other = target + ".part", ".m4a", ".wav"
    try:
        write_m4a(part, mixed(found))
    except Exception as e:  # av is missing, or differs from what this expects
        print(f"meeting {meeting_id}: no m4a ({type(e).__name__}), writing wav", flush=True)
        kind, other = other, kind
        write_wav(part, mixed(found))
    os.replace(part, target + kind)
    if os.path.exists(target + other):
        os.remove(target + other)
    # Deleted from the panel, or storage turned off, while this was at work.
    if not os.path.isdir(folder) or not storing():
        os.remove(target + kind)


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


def attempt(name, what="--meeting"):
    return subprocess.run([sys.executable, "-u", os.path.abspath(__file__), what, name]).returncode == 0


def keep(name):
    return attempt(name, "--record")


def look(now, run=attempt, save=keep):
    """One round: handle each finished meeting, and delete its audio once that and any recording are settled."""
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
        if storing() and tracks(folder):
            if age < KEEP:
                # The rewrite is settled: if only the recording fails, the rewrite must not run again.
                note = os.path.join(folder, "tries")
                stamp = os.path.getmtime(folder)
                with open(note, "w") as f:
                    f.write(str(TRIES))
                os.utime(note, (stamp - QUIET, stamp - QUIET))
            if not save(name):
                if age < MOST:
                    continue
                print(f"meeting {name}: no recording after a week, the audio is deleted", flush=True)
                part = os.path.join(DATA, "archive", "audio", name + ".part")
                if os.path.exists(part):
                    os.remove(part)
        shutil.rmtree(folder, ignore_errors=True)


def main():
    if sys.argv[1:2] == ["--meeting"]:
        return meeting(sys.argv[2])
    if sys.argv[1:2] == ["--record"]:
        return record(sys.argv[2])
    print("waiting for finished meetings", flush=True)
    while True:
        look(time.time())
        time.sleep(30)


if __name__ == "__main__":
    main()
