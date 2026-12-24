"""Visible, explicitly started microphone dictation. Local only; no background capture."""

import tempfile
import threading
import tkinter as tk
import wave
from pathlib import Path
from tkinter import messagebox, ttk

import sounddevice as sd

from cortex import intelligence, speech


class Flow:
    def __init__(self, root):
        self.root = root
        self.stream = None
        self.frames = []
        self.busy = False
        self.max_frames = 16000 * 2 * 300
        self.size = 0
        self.full = False
        root.title("Skarion Cortex Flow — local dictation")
        root.geometry("760x510")
        ttk.Label(root, text="CORTEX FLOW", font=("Segoe UI", 18, "bold")).pack(pady=12)
        self.status = tk.StringVar(value="Ready — records only after Start. No automatic upload.")
        ttk.Label(root, textvariable=self.status, wraplength=700).pack(pady=6)
        bar = ttk.Frame(root)
        bar.pack(pady=8)
        self.start_btn = ttk.Button(bar, text="Start (Ctrl+R)", command=self.start)
        self.start_btn.pack(side="left", padx=4)
        self.stop_btn = ttk.Button(bar, text="Stop / transcribe (Ctrl+S)", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=4)
        ttk.Button(bar, text="Copy text", command=self.copy).pack(side="left", padx=4)
        self.mode = tk.StringVar(value="original")
        ttk.Combobox(
            root,
            textvariable=self.mode,
            values=["original", "english", "polished email", "polished Teams message"],
            state="readonly",
        ).pack()
        self.text = tk.Text(root, wrap="word", font=("Segoe UI", 12))
        self.text.pack(expand=True, fill="both", padx=12, pady=12)
        root.bind("<Control-r>", lambda e: self.start())
        root.bind("<Control-s>", lambda e: self.stop())
        root.protocol("WM_DELETE_WINDOW", self.close)

    def start(self):
        if self.stream or self.busy:
            return
        self.frames = []
        self.size = 0
        self.full = False

        def callback(indata, frames, time, status):
            chunk = bytes(indata)
            if self.size + len(chunk) > self.max_frames:
                self.full = True
                raise sd.CallbackStop
            self.frames.append(chunk)
            self.size += len(chunk)

        try:
            self.stream = sd.RawInputStream(samplerate=16000, channels=1, dtype="int16", callback=callback)
            self.stream.start()
        except Exception as e:  # noqa: BLE001 - shown to the user
            if self.stream:
                self.stream.close()
            self.stream = None
            messagebox.showerror("Microphone", type(e).__name__)
            return
        self.status.set("● RECORDING — microphone only, maximum 5 minutes")
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.root.after(500, self.check_cap)

    def check_cap(self):
        if self.stream:
            if self.full:
                self.stop()
            else:
                self.root.after(500, self.check_cap)

    def stop(self):
        if not self.stream:
            return
        self.stream.stop()
        self.stream.close()
        self.stream = None
        frames = self.frames
        self.frames = []
        mode = self.mode.get()
        self.busy = True
        self.stop_btn.config(state="disabled")
        self.status.set("Processing locally…")

        def work():
            try:
                with tempfile.TemporaryDirectory() as d:
                    p = Path(d) / "dictation.wav"
                    with wave.open(str(p), "wb") as f:
                        f.setnchannels(1)
                        f.setsampwidth(2)
                        f.setframerate(16000)
                        f.writeframes(b"".join(frames))
                    raw = " ".join(s["text"] for s in speech.transcribe(p, ["Skarion", "OPT", "EAD", "OSP", "FTTH"]))
                result = raw
                note = "Ready — original dictation"
                if mode != "original":
                    x = intelligence.llm(
                        "Convert this Bangla/English/Banglish dictation to requested English format. Preserve meaning, names and dates. Do not invent details or send anything. Return {text:string}.",
                        {"mode": mode, "dictation": raw},
                    )
                    if isinstance(x, dict) and isinstance(x.get("text"), str):
                        result = x["text"]
                        note = "Ready — review generated text before use"
                    else:
                        note = "No local language model configured — original text shown"
                self.root.after(0, lambda: self.finish(result, note))
            except Exception as e:  # noqa: BLE001 - shown to the user
                message = f"Processing failed: {type(e).__name__}"
                self.root.after(0, lambda: self.finish("", message))

        threading.Thread(target=work, daemon=True).start()

    def finish(self, result, note):
        self.busy = False
        self.text.delete("1.0", "end")
        self.text.insert("1.0", result)
        self.status.set(note)
        self.start_btn.config(state="normal")

    def copy(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.text.get("1.0", "end-1c"))
        self.status.set("Copied — paste manually into your chosen application")

    def close(self):
        if self.stream:
            self.stream.stop()
            self.stream.close()
        self.root.destroy()


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    r = tk.Tk()
    Flow(r)
    r.mainloop()
