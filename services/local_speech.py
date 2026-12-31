"""Transcribe a short microphone clip with the local Windows speech engine."""
import io
import os
import shutil
import subprocess
import wave
from array import array

POWERSHELL = shutil.which("powershell.exe") if os.name == "nt" else None
MAX_AUDIO_BYTES = 192_000

RECOGNIZE = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
function Get-Transcript($clip, $grammar, $minimumConfidence) {
    $audio = [System.IO.MemoryStream]::new($clip, $false)
    $recognizer = [System.Speech.Recognition.SpeechRecognitionEngine]::new([cultureinfo]'en-US')
    try {
        $recognizer.SetInputToWaveStream($audio)
        $recognizer.LoadGrammar($grammar)
        $result = $recognizer.Recognize([TimeSpan]::FromSeconds(5))
        if ($result -and $result.Confidence -ge $minimumConfidence) { $result.Text }
    } finally {
        $recognizer.Dispose()
        $audio.Dispose()
    }
}
$inputBuffer = [System.IO.MemoryStream]::new()
try {
    [Console]::OpenStandardInput().CopyTo($inputBuffer)
    $clip = $inputBuffer.ToArray()
} finally {
    $inputBuffer.Dispose()
}
$commands = [System.Speech.Recognition.Choices]::new([string[]]@(
    'next step', 'next turn', 'where am I', 'what is ahead', 'stop navigation', 'stop',
    'read family messages', 'speak slower', 'speak faster', 'detailed mode',
    'concise mode', 'standard mode'
))
$builder = [System.Speech.Recognition.GrammarBuilder]::new()
$builder.Culture = [cultureinfo]'en-US'
$builder.Append($commands)
$command = Get-Transcript $clip ([System.Speech.Recognition.Grammar]::new($builder)) 0.65
if (-not $command) {
    $command = Get-Transcript $clip ([System.Speech.Recognition.DictationGrammar]::new()) 0.4
}
if ($command) { [Console]::Write($command) }
"""


class QuietMicrophoneError(ValueError):
    """The capture did not contain enough microphone signal to transcribe."""


def transcribe(wav_bytes):
    """Accept up to five seconds of 16 kHz mono PCM. Keep the clip in memory."""
    if not POWERSHELL:
        raise RuntimeError("Local Windows speech recognition is unavailable.")
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as clip:
            frames = clip.getnframes()
            if (clip.getnchannels(), clip.getsampwidth(), clip.getframerate()) != (1, 2, 16_000):
                raise ValueError("Expected 16 kHz, mono, 16-bit PCM audio.")
            pcm = clip.readframes(min(frames, 80_000))
            if not 0 < frames <= 80_000 or len(pcm) != frames * 2:
                raise ValueError("Expected a complete audio clip up to five seconds long.")
    except (wave.Error, EOFError) as error:
        raise ValueError("Could not read the microphone clip.") from error

    samples = array("h")
    samples.frombytes(pcm)
    peak = max(map(abs, samples))
    if peak < 16:
        raise QuietMicrophoneError("The microphone signal is too low. Check the selected microphone or its mute switch.")
    gain = min(20, 8192 / peak)
    if gain > 1:
        normalized = io.BytesIO()
        with wave.open(normalized, "wb") as clip:
            clip.setparams((1, 2, 16_000, 0, "NONE", "not compressed"))
            clip.writeframes(array("h", (round(sample * gain) for sample in samples)).tobytes())
        wav_bytes = normalized.getvalue()

    try:
        result = subprocess.run(
            [POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", RECOGNIZE],
            input=wav_bytes, capture_output=True, timeout=12, check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError("The local English (US) Windows speech recognizer could not start.") from error
    return result.stdout.decode("utf-8").strip()
