"""Preferências do aplicativo, guardadas em configuracoes.json na pasta do projeto.

Fica na pasta do projeto (e não no registro do Windows) para acompanhar a
instalação portátil quando ela é copiada para outro computador.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path

SETTINGS_PATH = Path(__file__).resolve().parent.parent / "configuracoes.json"

VOICES = [
    ("Dora — PT feminina", "pf_dora"),
    ("Alex — PT masculina", "pm_alex"),
    ("Heart — feminina premium", "af_heart"),
    ("Bella — feminina suave", "af_bella"),
    ("Nicole — feminina profunda", "af_nicole"),
    ("Sarah — feminina clara", "af_sarah"),
    ("Michael — masculina premium", "am_michael"),
    ("Adam — masculina grave", "am_adam"),
    ("George — masculina madura", "bm_george"),
    ("Dora + Heart — híbrida", "pf_dora,af_heart"),
    ("Alex + Michael — híbrida", "pm_alex,am_michael"),
]
WHISPER_MODELS = ["small", "medium", "large-v3", "large-v3-turbo"]
SOURCE_LANGUAGES = [
    ("Detectar automaticamente", ""), ("Inglês", "en"), ("Espanhol", "es"), ("Português", "pt"),
    ("Alemão", "de"), ("Francês", "fr"), ("Italiano", "it"), ("Holandês", "nl"), ("Polonês", "pl"),
    ("Russo", "ru"), ("Ucraniano", "uk"), ("Turco", "tr"), ("Japonês", "ja"), ("Coreano", "ko"),
    ("Chinês", "zh"), ("Árabe", "ar"), ("Hindi", "hi"), ("Indonésio", "id"), ("Vietnamita", "vi"),
    ("Grego", "el"), ("Hebraico", "he"), ("Sueco", "sv"), ("Dinamarquês", "da"), ("Norueguês", "no"),
    ("Finlandês", "fi"), ("Tcheco", "cs"), ("Romeno", "ro"), ("Húngaro", "hu"), ("Búlgaro", "bg"),
    ("Catalão", "ca"),
]
DEVICES = [("Automático (GPU se houver)", "auto"), ("GPU NVIDIA (CUDA)", "cuda"), ("Processador (CPU)", "cpu")]
ENGINES = [("IA local — privada/offline", "local"), ("Gemini — contextual/online", "gemini")]


@dataclass
class Settings:
    # Transcrição
    whisper_model: str = "medium"
    source_language: str = ""
    device: str = "auto"
    # Tradução
    translation_engine: str = "local"
    gemini_model: str = "gemini-3.5-flash"
    chess_mode: bool = True
    # Voz
    voice: str = "pf_dora"
    speed: float = 1.0
    original_volume: int = 18          # % do áudio original na exportação e na voz ao vivo
    # Tempo da dublagem
    use_pauses: bool = True            # a fala pode ocupar a pausa até a próxima legenda
    gap_seconds: float = 0.08
    tail_seconds: float = 1.5
    max_voice_speed: float = 1.35
    # Lote (dublar pasta)
    batch_skip_done: bool = True
    batch_reuse_transcript: bool = True
    batch_reuse_translation: bool = True   # dubla a legenda PT-BR que já existe, sem traduzir de novo
    batch_original_volume: int = 0
    output_suffix: str = "_DUBLADO"
    # Geral
    last_folder: str = ""
    player_volume: int = 80

    def clamp(self) -> "Settings":
        """Mantém valores dentro de faixas seguras mesmo se o JSON for editado à mão."""
        self.speed = min(1.4, max(0.7, float(self.speed)))
        self.original_volume = min(100, max(0, int(self.original_volume)))
        self.batch_original_volume = min(100, max(0, int(self.batch_original_volume)))
        self.player_volume = min(100, max(0, int(self.player_volume)))
        self.gap_seconds = min(1.0, max(0.0, float(self.gap_seconds)))
        self.tail_seconds = min(5.0, max(0.0, float(self.tail_seconds)))
        self.max_voice_speed = min(1.6, max(1.0, float(self.max_voice_speed)))
        if self.whisper_model not in WHISPER_MODELS:
            self.whisper_model = "medium"
        if self.device not in {code for _, code in DEVICES}:
            self.device = "auto"
        if self.translation_engine not in {code for _, code in ENGINES}:
            self.translation_engine = "local"
        if not self.output_suffix.strip():
            self.output_suffix = "_DUBLADO"
        return self


def load_settings(path: Path | None = None) -> Settings:
    path = path or SETTINGS_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return Settings()
    known = {f.name for f in fields(Settings)}
    defaults = asdict(Settings())
    values = {}
    for key, value in data.items():
        # Ignora chaves desconhecidas e valores de tipo errado em vez de falhar ao abrir.
        if key not in known:
            continue
        default = defaults[key]
        if isinstance(default, bool):
            valid = isinstance(value, bool)
        elif isinstance(default, (int, float)):
            valid = isinstance(value, (int, float)) and not isinstance(value, bool)
        else:
            valid = isinstance(value, str)
        if valid:
            values[key] = type(default)(value)
    return Settings(**values).clamp()


def write_atomic(path: Path, text: str) -> None:
    """Grava num arquivo temporário e troca de uma vez: quem lê nunca vê o arquivo pela metade."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as file:
            file.write(text)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def save_settings(settings: Settings, path: Path | None = None) -> None:
    write_atomic(path or SETTINGS_PATH, json.dumps(asdict(settings.clamp()), ensure_ascii=False, indent=2) + "\n")
