from __future__ import annotations

import gc
from pathlib import Path
from typing import Callable

from .chess_terms import load_glossary, postprocess_cues
from .subtitles import Cue, load_subtitles, save_srt


LANGUAGE_CODES = {
    "pt": "por_Latn", "es": "spa_Latn", "en": "eng_Latn", "de": "deu_Latn",
    "fr": "fra_Latn", "it": "ita_Latn", "ja": "jpn_Jpan", "ko": "kor_Hang",
    "zh": "zho_Hans", "ru": "rus_Cyrl", "ar": "arb_Arab", "hi": "hin_Deva",
    "nl": "nld_Latn", "pl": "pol_Latn", "tr": "tur_Latn", "uk": "ukr_Cyrl",
    "cs": "ces_Latn", "da": "dan_Latn", "sv": "swe_Latn", "no": "nob_Latn",
    "fi": "fin_Latn", "el": "ell_Grek", "he": "heb_Hebr", "id": "ind_Latn",
    "vi": "vie_Latn", "th": "tha_Thai", "ro": "ron_Latn", "hu": "hun_Latn",
    "bg": "bul_Cyrl", "hr": "hrv_Latn", "sk": "slk_Latn", "ca": "cat_Latn",
}


def is_degenerate(source: str, text: str) -> bool:
    """Tradução que entrou em loop ("um valor de um valor de...") ou ficou desproporcional."""
    words = text.split()
    if len(text) > 3 * len(source) + 40:
        return True
    for size in (1, 2, 3, 4):
        grams = [" ".join(words[i : i + size]).lower() for i in range(len(words) - size + 1)]
        for gram in set(grams):
            if len(gram) > 2 and grams.count(gram) >= 5 and grams.count(gram) * size > len(words) * 0.5:
                return True
    return False


def detect_subtitle_language(cues: list[Cue]) -> str:
    try:
        from langdetect import DetectorFactory, detect
    except ImportError as exc:
        raise RuntimeError("Detector de idioma não instalado. Execute instalar.bat.") from exc
    DetectorFactory.seed = 0
    sample = " ".join(c.text for c in cues[:80])[:12000]
    if len(sample.strip()) < 20:
        raise RuntimeError("A legenda tem pouco texto para detectar o idioma automaticamente.")
    detected = detect(sample)
    # O detector pode distinguir chinês simplificado/tradicional; o tradutor usa zh.
    aliases = {"zh-cn": "zh", "zh-tw": "zh", "iw": "he", "nb": "no"}
    return aliases.get(detected, detected)


def translate_cues(
    cues: list[Cue], source: str, target: str, progress: Callable[[str], None],
    percent: Callable[[int], None] = lambda _: None, chess: bool = False,
) -> list[Cue]:
    if source == target:
        return postprocess_cues(cues, source) if chess else cues
    if source not in LANGUAGE_CODES or target not in LANGUAGE_CODES:
        raise RuntimeError(f"Tradução ainda não configurada para {source} → {target}.")
    try:
        import torch
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
    except ImportError as exc:
        raise RuntimeError("Motor de tradução não instalado. Execute instalar.bat.") from exc

    model_id = "facebook/nllb-200-distilled-600M"
    progress("Carregando tradutor local NLLB (o primeiro uso baixa o modelo)…")
    percent(3)
    use_cuda = torch.cuda.is_available()
    dtype = torch.float16 if use_cuda else torch.float32

    def load(local_only: bool):
        tok = AutoTokenizer.from_pretrained(model_id, src_lang=LANGUAGE_CODES[source], local_files_only=local_only)
        mod = AutoModelForSeq2SeqLM.from_pretrained(model_id, dtype=dtype, local_files_only=local_only)
        return tok, mod

    try:
        # Primeiro só do disco: sem isso, uma queda de internet derruba a tradução mesmo com o modelo já baixado,
        # porque o transformers consulta o huggingface.co antes de carregar.
        tokenizer, model = load(local_only=True)
    except OSError:
        tokenizer, model = load(local_only=False)  # primeiro uso: baixa o modelo
    model = model.to("cuda" if use_cuda else "cpu")
    percent(12)
    forced_bos = tokenizer.convert_tokens_to_ids(LANGUAGE_CODES[target])
    translated: list[Cue] = []
    batch_size = 12 if use_cuda else 4
    for offset in range(0, len(cues), batch_size):
        batch = cues[offset : offset + batch_size]
        progress(f"Traduzindo falas {offset + 1}–{offset + len(batch)} de {len(cues)}…")
        inputs = tokenizer([c.text for c in batch], return_tensors="pt", padding=True, truncation=True, max_length=256)
        inputs = {k: v.to(model.device) for k, v in inputs.items()}
        # Limite proporcional à frase: impede que um loop do modelo encha a fala de lixo.
        limit = min(256, int(inputs["input_ids"].shape[1] * 2.2) + 16)
        with torch.inference_mode():
            tokens = model.generate(**inputs, forced_bos_token_id=forced_bos, max_new_tokens=limit)
        texts = [t.strip() for t in tokenizer.batch_decode(tokens, skip_special_tokens=True)]
        for index, (cue, text) in enumerate(zip(batch, texts)):
            if is_degenerate(cue.text, text):
                texts[index] = _retranslate(model, tokenizer, forced_bos, cue.text, torch)
        translated.extend(Cue(c.start, c.end, text) for c, text in zip(batch, texts))
        percent(12 + round((offset + len(batch)) / len(cues) * 86))
    del model, tokenizer
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    if chess:
        progress("Aplicando o glossário de xadrez…")
        translated = postprocess_cues(translated, source, load_glossary())
    percent(100)
    return translated


def _retranslate(model, tokenizer, forced_bos: int, text: str, torch) -> str:
    """Segunda tentativa, mais cuidadosa, para uma fala que entrou em loop.

    Se ainda assim falhar, mantém o texto original: lances e nomes continuam
    compreensíveis, e o glossário ainda corrige a notação.
    """
    inputs = tokenizer([text], return_tensors="pt", truncation=True, max_length=256)
    inputs = {k: v.to(model.device) for k, v in inputs.items()}
    with torch.inference_mode():
        tokens = model.generate(
            **inputs, forced_bos_token_id=forced_bos, num_beams=4, no_repeat_ngram_size=3,
            repetition_penalty=1.3, max_new_tokens=min(256, int(inputs["input_ids"].shape[1] * 2) + 10),
        )
    result = tokenizer.batch_decode(tokens, skip_special_tokens=True)[0].strip()
    return text if is_degenerate(text, result) or not result else result


def translate_file(
    path: Path, output: Path, source: str, target: str, progress: Callable[[str], None],
    percent: Callable[[int], None] = lambda _: None, chess: bool = False,
) -> Path:
    cues = translate_cues(load_subtitles(path), source, target, progress, percent, chess=chess)
    return save_srt(cues, output)
