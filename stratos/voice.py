"""Speech in (push-to-talk or adaptive-VAD always-on -> faster-whisper) and speech out (pyttsx3)."""
from __future__ import annotations

import collections
import math
import queue
import re
import threading
import time
import unicodedata

import numpy as np

HALLUCINATIONS = {
    "thank you", "thanks for watching", "thank you for watching",
    "you", "bye", "thanks", "subscribe", "subtitles by", "see you next time",
}
_NON_SPEECH_TAGS = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|[♪♫]+")


def rms_dbfs(samples: np.ndarray) -> float:
    """RMS energy in dBFS for float32 audio in [-1, 1]."""
    if samples.size == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(samples * samples)))
    if rms <= 1e-6:
        return -120.0
    return 20.0 * math.log10(min(1.0, rms))


def heard_speech(audio: np.ndarray, sample_rate: int = 16000, min_dbfs: float = -52.0) -> bool:
    """True when at least one 30ms window exceeds `min_dbfs` (filters dead silence)."""
    if audio.size == 0:
        return False
    step = max(1, int(sample_rate * 0.03))
    for i in range(0, len(audio), step):
        if rms_dbfs(audio[i : i + step]) > min_dbfs:
            return True
    return False


def preprocess_audio(audio: np.ndarray, target_peak: float = 0.7, max_gain: float = 12.0) -> np.ndarray:
    """Remove DC offset and gently normalize quiet Windows microphones before STT."""
    if audio.size == 0:
        return audio
    x = audio.astype(np.float32, copy=True)
    x -= float(np.mean(x))
    peak = float(np.max(np.abs(x)))
    if 1e-4 < peak < target_peak:
        gain = min(max_gain, target_peak / peak)
        x *= gain
    return np.clip(x, -1.0, 1.0)


def resample_audio(audio: np.ndarray, src_rate: int, dst_rate: int = 16000) -> np.ndarray:
    """Linear resample for devices that refuse 16 kHz capture."""
    if src_rate == dst_rate or audio.size == 0:
        return audio
    n_out = max(1, int(round(len(audio) * dst_rate / src_rate)))
    xp = np.linspace(0.0, 1.0, num=len(audio), endpoint=False)
    x = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    return np.interp(x, xp, audio).astype(np.float32)


def clean_transcript(text: str) -> str:
    """Strip non-speech tags and Whisper silence hallucinations."""
    cleaned = _NON_SPEECH_TAGS.sub(" ", text or "")
    if not any(unicodedata.category(ch)[0] in "LN" for ch in cleaned):
        return ""
    out = " ".join(cleaned.split()).strip()
    if out.lower().strip(" .!?,;:'\"") in HALLUCINATIONS:
        return ""
    return out


class AdaptiveVAD:
    """Adaptive noise-floor + hangover + steady-noise-escape endpointing (30ms frames)."""

    def __init__(
        self,
        sample_rate: int = 16000,
        margin_db: float = 12.0,
        min_db: float = -45.0,
        start_ms: int = 90,
        hangover_ms: int = 600,
        noise_escape_ms: int = 750,
        noise_escape_db: float = 10.0,
        noise_steady_db: float = 6.0,
        max_utterance_s: float = 25.0,
        energy_floor: float = 0.012,
    ):
        self.sample_rate = sample_rate
        self.margin_db = float(margin_db)
        floor_db = 20.0 * math.log10(max(1e-5, float(energy_floor))) if energy_floor > 0 else -45.0
        self.min_db = max(float(min_db), min(-30.0, floor_db))
        self.start_samples = max(1, int(sample_rate * start_ms / 1000))
        self.hangover_samples = max(1, int(sample_rate * hangover_ms / 1000))
        self.escape_samples = max(0, int(sample_rate * noise_escape_ms / 1000))
        self.noise_escape_db = float(noise_escape_db)
        self.noise_steady_db = float(noise_steady_db)
        self.max_samples = max(sample_rate, int(sample_rate * max_utterance_s))

        self.noise_db = -58.0
        self.active = False
        self._voiced = 0
        self._silent = 0
        self._steady = 0
        self._steady_lo = 0.0
        self._steady_hi = 0.0
        self._peak_db = -120.0
        self._pre: collections.deque[np.ndarray] = collections.deque(maxlen=12)  # ~360 ms pre-roll
        self._buf: list[np.ndarray] = []
        self._buf_samples = 0

    def reset(self) -> None:
        self.active = False
        self._voiced = self._silent = self._steady = self._buf_samples = 0
        self._peak_db = -120.0
        self._buf.clear()
        self._pre.clear()

    def feed(self, block: np.ndarray) -> tuple[str | None, np.ndarray | None]:
        """Feed one audio block. Returns ('start', None), ('end', audio), or (None, None)."""
        if block.size == 0:
            return None, None
        n = len(block)
        db = rms_dbfs(block)
        voiced = db > max(self.min_db, self.noise_db + self.margin_db)
        if not voiced and not self.active:
            self.noise_db = 0.95 * self.noise_db + 0.05 * db

        if not self.active:
            self._pre.append(block)
            self._voiced = self._voiced + n if voiced else 0
            self._peak_db = max(self._peak_db, db) if voiced else -120.0
            if self._voiced >= self.start_samples:
                self.active = True
                self._silent = 0
                self._steady = 0
                self._buf = list(self._pre)
                self._buf_samples = sum(len(b) for b in self._buf)
                return "start", None
            return None, None

        self._buf.append(block)
        self._buf_samples += n
        if voiced:
            self._peak_db = max(self._peak_db, db)
        self._silent = 0 if voiced else self._silent + n

        # Steady noise escape: if a steady fan/hum stays quiet & flat for noise_escape_ms, close
        if voiced:
            if db > self._peak_db - self.noise_escape_db:
                self._steady = 0
            else:
                lo = min(self._steady_lo, db) if self._steady else db
                hi = max(self._steady_hi, db) if self._steady else db
                if self._steady and hi - lo <= self.noise_steady_db:
                    self._steady_lo, self._steady_hi = lo, hi
                    self._steady += n
                else:
                    self._steady_lo = self._steady_hi = db
                    self._steady = n

        escaped = self.escape_samples > 0 and self._steady >= self.escape_samples
        if escaped:
            self.noise_db = max(self.noise_db, self._steady_hi)

        if self._silent >= self.hangover_samples or escaped or self._buf_samples >= self.max_samples:
            audio = np.concatenate(self._buf)
            self.reset()
            return "end", audio
        return None, None


class Speaker:
    """Offline TTS on its own thread. busy() lets the mic ignore our own voice."""

    def __init__(self, cfg):
        self.enabled = bool(cfg.tts.enabled)
        self.rate = int(cfg.tts.rate)
        self._q: queue.Queue[str] = queue.Queue()
        self._pending = 0
        self._tail = 0.0
        self._lock = threading.Lock()
        self._engine = None
        if self.enabled:
            threading.Thread(target=self._loop, daemon=True).start()

    def say(self, text: str) -> None:
        if not self.enabled or not text.strip():
            return
        with self._lock:
            self._pending += 1
        self._q.put(text)

    def busy(self) -> bool:
        return self._pending > 0 or time.time() < self._tail

    def stop(self) -> None:
        try:
            while True:
                self._q.get_nowait()
                with self._lock:
                    self._pending = max(0, self._pending - 1)
        except queue.Empty:
            pass
        try:
            if self._engine:
                self._engine.stop()
        except Exception:
            pass

    def _loop(self) -> None:
        try:
            import pyttsx3

            self._engine = pyttsx3.init()
            self._engine.setProperty("rate", self.rate)
        except Exception as e:  # noqa: BLE001
            print(f"[tts] disabled: {e}")
            self.enabled = False
            return
        while True:
            text = self._q.get()
            try:
                self._engine.say(text)
                self._engine.runAndWait()
            except Exception:
                pass
            finally:
                with self._lock:
                    self._pending = max(0, self._pending - 1)
                self._tail = time.time() + 0.4


class Transcriber:
    def __init__(self, cfg):
        self.cfg = cfg
        self._m = None
        self._lock = threading.Lock()

    def load(self):
        with self._lock:
            if self._m is None:
                from faster_whisper import WhisperModel

                s = self.cfg.stt
                self._m = WhisperModel(s.model, device=s.device, compute_type=s.compute_type)
        return self._m

    def transcribe(self, audio: np.ndarray) -> str:
        if not heard_speech(audio):
            return ""
        clean_audio = preprocess_audio(audio)
        m = self.load()
        s = self.cfg.stt
        beam = max(1, int(getattr(s, "beam_size", 2)))
        prompt = str(getattr(s, "initial_prompt", "") or "") or None
        segs, _ = m.transcribe(
            clean_audio,
            language=(s.language or None),
            beam_size=beam,
            vad_filter=True,
            condition_on_previous_text=False,
            initial_prompt=prompt,
        )
        raw = " ".join(seg.text.strip() for seg in segs if seg.no_speech_prob < 0.65).strip()
        return clean_transcript(raw)


class VoiceInput:
    SR = 16000
    BLOCK = 480  # 30 ms at 16 kHz

    def __init__(self, cfg, on_utterance, speaker=None, ui=None):
        self.cfg = cfg
        self.on_utterance = on_utterance
        self.speaker = speaker
        self.ui = ui
        self.voice_mode = "ptt" if cfg.stt.mode == "push_to_talk" else "auto"
        self.muted = False
        self.audio_q: queue.Queue[np.ndarray] = queue.Queue()
        self.stt_q: queue.Queue[np.ndarray] = queue.Queue()
        self.transcriber = Transcriber(cfg)
        self.ptt_down = threading.Event()
        self._run = True
        self._stream = None
        self._capture_sr = self.SR
        self._vad = AdaptiveVAD(
            sample_rate=self.SR,
            margin_db=float(getattr(cfg.stt, "vad_margin_db", 12.0)),
            hangover_ms=int(cfg.stt.silence_ms),
            noise_escape_ms=int(getattr(cfg.stt, "noise_escape_ms", 750)),
            energy_floor=float(cfg.stt.energy_threshold),
        )

    def set_voice_mode(self, mode: str) -> None:
        """Switch live between 'ptt' (F9), 'auto' (adaptive VAD), and 'muted'."""
        m = str(mode).lower()
        if m == "muted":
            self.muted = True
            self.ptt_down.clear()
        elif m in ("ptt", "auto"):
            self.muted = False
            self.voice_mode = m
            self._vad.reset()

    def start(self) -> None:
        import sounddevice as sd

        dev = self.cfg.stt.input_device
        try:
            self._stream = sd.InputStream(
                samplerate=self.SR, channels=1, dtype="float32", blocksize=self.BLOCK,
                device=dev, callback=self._cb,
            )
            self._capture_sr = self.SR
        except Exception:
            info = sd.query_devices(dev, kind="input") if dev is not None else sd.query_devices(kind="input")
            sr = int(info.get("default_samplerate") or 48000)
            blk = max(256, int(round(sr * 0.03)))
            self._stream = sd.InputStream(
                samplerate=sr, channels=1, dtype="float32", blocksize=blk,
                device=dev, callback=self._cb,
            )
            self._capture_sr = sr
        self._stream.start()
        for fn in (self._segment_loop, self._stt_loop, self.transcriber.load):
            threading.Thread(target=fn, daemon=True).start()
        self._start_ptt_listener()

    def stop(self) -> None:
        self._run = False
        if self._stream:
            self._stream.stop()
            self._stream.close()

    def _cb(self, indata, frames, t, status) -> None:
        blk = indata[:, 0].copy()
        if self._capture_sr != self.SR:
            blk = resample_audio(blk, self._capture_sr, self.SR)
        self.audio_q.put(blk)

    def _start_ptt_listener(self) -> None:
        from pynput import keyboard

        name = str(self.cfg.stt.ptt_key).lower()
        target = getattr(keyboard.Key, name, None) or keyboard.KeyCode.from_char(name)

        def matches(k) -> bool:
            if k == target:
                return True
            kc = getattr(k, "char", None)
            tc = getattr(target, "char", None)
            return bool(kc and tc and kc.lower() == tc.lower())

        def on_press(k):
            if not self.muted and self.voice_mode == "ptt" and matches(k):
                self.ptt_down.set()

        def on_release(k):
            if matches(k):
                self.ptt_down.clear()

        keyboard.Listener(on_press=on_press, on_release=on_release, daemon=True).start()

    def _status(self, s: str) -> None:
        if self.ui:
            self.ui.status(s)

    def _mic_level(self, blk: np.ndarray) -> None:
        fn = getattr(self.ui, "mic_level", None) if self.ui else None
        if fn:
            rms = float(np.sqrt(np.mean(blk * blk))) if blk.size else 0.0
            fn(min(1.0, rms * 12.0))

    def _emit(self, audio: np.ndarray) -> None:
        if len(audio) < self.SR * 0.25 or not heard_speech(audio):
            self._status("Idle")
            return
        self._status("Transcribing")
        self.stt_q.put(audio)

    def _segment_loop(self) -> None:
        max_blocks = int(25000 / 30)
        ptt_pre: collections.deque[np.ndarray] = collections.deque(maxlen=10)  # 300ms pre-roll
        ptt_buf: list[np.ndarray] = []
        ptt_tail = 0

        while self._run:
            try:
                blk = self.audio_q.get(timeout=0.2)
            except queue.Empty:
                continue
            if self.muted or (self.speaker and self.speaker.busy()):
                ptt_buf.clear()
                ptt_tail = 0
                ptt_pre.clear()
                self._vad.reset()
                continue

            if self.voice_mode == "ptt":
                if self.ptt_down.is_set():
                    if not ptt_buf:
                        ptt_buf.extend(ptt_pre)
                        self._status("Listening")
                    self._mic_level(blk)
                    ptt_buf.append(blk)
                    ptt_tail = 4  # 120ms post-roll after key release
                    if len(ptt_buf) > max_blocks:
                        self._emit(np.concatenate(ptt_buf))
                        ptt_buf.clear()
                        ptt_tail = 0
                elif ptt_buf:
                    if ptt_tail > 0:
                        ptt_buf.append(blk)
                        ptt_tail -= 1
                    else:
                        self._emit(np.concatenate(ptt_buf))
                        ptt_buf.clear()
                else:
                    ptt_pre.append(blk)
                continue

            ev, audio = self._vad.feed(blk)
            if ev == "start":
                self._status("Listening")
            if self._vad.active:
                self._mic_level(blk)
            if ev == "end" and audio is not None:
                self._emit(audio)

    def _stt_loop(self) -> None:
        while self._run:
            try:
                audio = self.stt_q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                text = self.transcriber.transcribe(audio)
            except Exception as e:  # noqa: BLE001
                print(f"[stt] error: {e}")
                text = ""
            if text:
                self.on_utterance(text)
            else:
                self._status("Idle")
