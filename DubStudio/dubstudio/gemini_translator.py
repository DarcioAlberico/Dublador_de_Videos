from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Callable

from .chess_terms import gemini_instructions, load_glossary, postprocess_cues
from .subtitles import Cue, load_subtitles, save_srt


def _extract_json(text: str) -> list[dict]:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end < start:
        raise RuntimeError("O Gemini respondeu sem a lista JSON esperada.")
    value = json.loads(text[start : end + 1])
    if not isinstance(value, list):
        raise RuntimeError("Resposta inesperada do Gemini.")
    return value


def translate_cues_gemini(
    cues: list[Cue], source: str, api_key: str, progress: Callable[[str], None],
    percent: Callable[[int], None] = lambda _: None, model: str = "gemini-3.5-flash",
    chess: bool = False,
) -> list[Cue]:
    try:
        from google import genai
    except ImportError as exc:
        raise RuntimeError("Integração Gemini não instalada. Execute instalar.bat.") from exc
    key = api_key.strip() or os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Informe uma chave GEMINI_API_KEY para usar a tradução contextual.")
    glossary = load_glossary() if chess else None
    chess_block = f"\n{gemini_instructions(source, glossary)}\n" if glossary else ""
    client = genai.Client(api_key=key)
    translated: list[Cue] = []
    batch_size = 30
    for offset in range(0, len(cues), batch_size):
        batch = cues[offset : offset + batch_size]
        payload = [
            {"id": offset + i, "text": cue.text, "seconds": round(cue.duration, 2)}
            for i, cue in enumerate(batch)
        ]
        prompt = f"""Você é um tradutor profissional de dublagem e legendas.
Traduza do idioma {source or 'detectado automaticamente'} para português brasileiro natural e falado.
Use o contexto entre todas as falas. Preserve significado, nomes e terminologia.
Cada tradução deve ser concisa o suficiente para ser falada no campo seconds.
Não una, remova, divida ou reordene itens. Devolva SOMENTE JSON no formato
[{{"id": 0, "text": "tradução"}}], com exatamente os mesmos IDs.
{chess_block}
ENTRADA:
{json.dumps(payload, ensure_ascii=False)}"""
        progress(f"Gemini: traduzindo falas {offset + 1}–{offset + len(batch)} de {len(cues)}…")
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                response = client.models.generate_content(model=model, contents=prompt)
                rows = _extract_json(response.text or "")
                mapping = {int(row["id"]): str(row["text"]).strip() for row in rows}
                for i, cue in enumerate(batch):
                    item_id = offset + i
                    if item_id not in mapping:
                        raise RuntimeError(f"O Gemini não devolveu a fala {item_id}.")
                    translated.append(Cue(cue.start, cue.end, mapping[item_id]))
                break
            except Exception as exc:
                last_error = exc
                if attempt == 2:
                    raise RuntimeError(f"Falha na tradução Gemini: {exc}") from exc
                time.sleep(2 ** attempt)
        percent(round((offset + len(batch)) / len(cues) * 100))
    return postprocess_cues(translated, source, glossary) if glossary else translated


def translate_file_gemini(
    path: Path, output: Path, source: str, api_key: str, progress: Callable[[str], None],
    percent: Callable[[int], None] = lambda _: None, chess: bool = False, model: str = "gemini-3.5-flash",
) -> Path:
    cues = load_subtitles(path)
    return save_srt(translate_cues_gemini(cues, source, api_key, progress, percent, model=model, chess=chess), output)
