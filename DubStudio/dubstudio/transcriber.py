from __future__ import annotations

import gc
import re
import warnings
from pathlib import Path
from typing import Callable

from .chess_terms import whisper_prompt
from .subtitles import Cue, backup_subtitle, save_srt


def _words(text: str) -> list[str]:
    return re.findall(r"[\wÀ-ú]+", text.lower())


_MOVE = re.compile(r"\b(?:[KQRBN]x?)?[a-h]x?[1-8]\b|\bO-O\b")


def collapse_loops(text: str) -> str:
    """Encolhe o laço que o WhisperX às vezes escreve num silêncio: "Qxd5, Qxd5, Qxd5, Qxd5." vira "Qxd5.".

    Um trecho de 1 a 4 itens (separados por vírgula) com lance ou casa, repetido 3+ vezes seguidas, fica uma vez só;
    o resto da fala não muda.
    """
    body = text.rstrip().rstrip(",").rstrip()
    end = body[-1:] if body[-1:] in ".!?…" else ""
    items = [item.strip() for item in body.rstrip(".!?…").split(",")]
    keys = [item.lower() for item in items]
    out: list[str] = []
    i = 0
    while i < len(items):
        step = 1
        for size in range(1, 5):
            unit = keys[i : i + size]
            reps = 1
            while len(unit) == size and keys[i + reps * size : i + (reps + 1) * size] == unit:
                reps += 1
            # Só laço com lance ou casa (Qxd5, c8): "takes, takes, takes, takes" é fala de verdade numa sequência de trocas.
            if reps >= 3 and any(_MOVE.search(item) for item in items[i : i + size]):
                out.extend(items[i : i + size])
                step = reps * size
                break
        else:
            out.append(items[i])
        i += step
    if len(out) == len(items):
        return text
    return ", ".join(out) + end


ECHO_SILENCE = 3.0  # segundos de silêncio em volta de uma fala curta para ela contar como eco da dica


def drop_prompt_echoes(cues: list[Cue], hint: str | None) -> list[Cue]:
    """Tira falas em que o WhisperX só repetiu a dica de vocabulário (acontece em trechos de silêncio).

    Ex.: com a dica "... Moves like e4, Nf3, Bc4, Qxd5, O-O.", ele escreve exatamente isso numa pausa longa,
    e a dublagem leria em voz alta. Cai a fala que é um pedaço da dica, ou que começa como uma frase da dica
    ("Jugadas como e4, caballo...") e tem quase só palavras dela.
    """
    if not hint:
        return cues
    hint_words = _words(hint)
    joined = " ".join(hint_words)
    vocabulary = set(hint_words)
    openings = {tuple(_words(sentence)[:2]) for sentence in re.split(r"[.:]", hint) if len(_words(sentence)) >= 2}
    kept = []
    for n, cue in enumerate(cues):
        words = _words(cue.text)
        echo = bool(words) and (
            # Pedaço da dica com 3+ palavras ("Moves like e4"); um lance sozinho ("e4.", "Qxd5.") é fala de verdade.
            (len(words) >= 3 and " ".join(words) in joined)
            or (tuple(words[:2]) in openings and sum(w in vocabulary for w in words) >= 0.75 * len(words))
        )
        if echo and len(words) <= 3:
            # Fala curta ("Chess lesson.", "Apertura Italiana.") só é eco se vier isolada num silêncio;
            # colada nas falas vizinhas é o professor falando de verdade.
            before = cue.start - cues[n - 1].end if n > 0 else float("inf")
            after = cues[n + 1].start - cue.end if n + 1 < len(cues) else float("inf")
            echo = max(before, after) >= ECHO_SILENCE
        if not echo:
            kept.append(cue)
    return kept


def transcribe(
    video: Path, model_name: str, language: str | None, device: str,
    progress: Callable[[str], None], percent: Callable[[int], None] = lambda _: None,
    chess: bool = False,
) -> tuple[Path, str]:
    warnings.filterwarnings("ignore", category=UserWarning, module=r"pyannote\.audio\.core\.io")
    try:
        import torch
        import whisperx
    except ImportError as exc:
        raise RuntimeError("WhisperX não está instalado. Execute instalar.bat novamente.") from exc

    compute = "float16" if device == "cuda" else "int8"
    percent(2)
    progress(f"Carregando WhisperX {model_name} em {device.upper()}…")
    if device == "cuda":
        # Mais rápido na RTX sem alterar materialmente a qualidade da transcrição.
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
    # A dica de vocabulário depende do idioma falado; com detecção automática ela é omitida.
    hint = whisper_prompt(language) if chess else None
    options = {"asr_options": {"initial_prompt": hint}} if hint else {}
    try:
        # Do disco primeiro: com o modelo já baixado, uma queda de internet não pode parar a transcrição.
        model = whisperx.load_model(model_name, device, compute_type=compute, language=language, local_files_only=True, **options)
    except Exception:
        model = whisperx.load_model(model_name, device, compute_type=compute, language=language, **options)
    progress("Transcrevendo o áudio…")
    percent(10)
    audio = whisperx.load_audio(str(video))
    result = model.transcribe(audio, batch_size=4 if device == "cuda" else 2, language=language)
    percent(58)
    detected_language = str(result.get("language") or language or "")
    if not detected_language:
        raise RuntimeError("O WhisperX não conseguiu identificar o idioma do vídeo.")
    del model
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    progress("Alinhando palavras e timecodes…")
    percent(65)
    try:
        try:
            align_model, metadata = whisperx.load_align_model(language_code=detected_language, device=device, model_cache_only=True)
        except Exception:
            align_model, metadata = whisperx.load_align_model(language_code=detected_language, device=device)
        result = whisperx.align(result["segments"], align_model, metadata, audio, device, return_char_alignments=False)
        percent(90)
        del align_model
    except Exception:
        progress("Alinhamento fino indisponível; usando timecodes da transcrição.")

    cues = [Cue(float(s["start"]), float(s["end"]), str(s["text"]).strip()) for s in result["segments"] if str(s["text"]).strip()]
    cues = [Cue(c.start, c.end, collapse_loops(c.text)) for c in drop_prompt_echoes(cues, hint)]
    output = video.with_suffix(".srt")
    backup_subtitle(output)  # pode ser uma legenda que veio com o vídeo
    save_srt(cues, output)
    percent(100)
    return output, detected_language
