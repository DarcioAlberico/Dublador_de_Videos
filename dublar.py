"""Dublador: dubla vídeos (de xadrez) para português do Brasil, um ou dezenas de uma vez.

Etapas por vídeo:
  A) preparar  : extrai o áudio -> transcreve (Whisper) -> junta em frases -> traduz (Google ou Claude)
  B) finalizar : converte notação de xadrez em fala -> gera a voz (Edge TTS, várias falas em paralelo,
                 acelerando a voz quando a fala não cabe) -> encaixa cada fala no tempo original ->
                 normaliza o volume -> MP4 com faixa dublada + legenda em português.

Em lote, a etapa A do próximo vídeo roda enquanto a etapa B do anterior termina.

Saída (padrão): pasta "Dublados" ao lado de cada vídeo, com NomeDoVideo_PTBR.mp4 e .srt.
Arquivos de trabalho: Dublados/_trabalho/<vídeo>/ (transcricao.json e traducao.json, editáveis).

Linha de comando:  python dublar.py PASTA_OU_VIDEO [...] [--voz francisca] [--tradutor claude] ...
Interface gráfica: dublador_gui.pyw
"""
import argparse
import asyncio
import datetime
import hashlib
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from dataclasses import asdict, dataclass, fields

import numpy as np

if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

def _gravavel(pasta):
    try:
        os.makedirs(pasta, exist_ok=True)
        teste = os.path.join(pasta, f".teste_{os.getpid()}")
        open(teste, "w").close()
        os.remove(teste)
        return True
    except OSError:
        return False


CONGELADO = getattr(sys, "frozen", False)  # rodando como Dublador.exe (PyInstaller)
if CONGELADO:
    RECURSOS = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    # ffmpeg vem junto com o programa: a máquina não precisa ter instalado.
    os.environ["PATH"] = os.path.join(RECURSOS, "ffmpeg") + os.pathsep + os.environ.get("PATH", "")
    # Configuração, registros e glossário ficam ao lado do .exe (portátil); se a pasta não
    # aceitar escrita (ex.: Arquivos de Programas), vão para %LOCALAPPDATA%\Dublador.
    APP_DIR = os.path.dirname(sys.executable)
    if not _gravavel(APP_DIR):
        APP_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Dublador")
        os.makedirs(APP_DIR, exist_ok=True)
    if not os.path.exists(os.path.join(APP_DIR, "glossario.txt")):
        try:
            shutil.copy(os.path.join(RECURSOS, "glossario.txt"), APP_DIR)
        except OSError:
            pass
else:
    APP_DIR = RECURSOS = os.path.dirname(os.path.abspath(__file__))
VOZES = {
    "antonio": "pt-BR-AntonioNeural",
    "francisca": "pt-BR-FranciscaNeural",
    "thalita": "pt-BR-ThalitaMultilingualNeural",
}
MODELOS = ["small", "medium", "large-v3"]
VIDEO_EXT = (".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv")
PASTA_SAIDA_PADRAO = "Dublados"
SR = 48000
MAX_ATEMPO = 1.25        # aceleração extra (ffmpeg) depois de acelerar a própria voz
MAX_VELOCIDADE_EXTRA = 35  # % a mais na velocidade da voz quando a fala não cabe no tempo
TTS_PARALELO = 4
MODELO_CLAUDE = "claude-opus-5-5"
SEM_JANELA = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


class ErroDublagem(Exception):
    pass


class Cancelado(Exception):
    pass


# ===================================================================== configuração
@dataclass
class Config:
    voz: str = "antonio"
    velocidade: int = 0            # % sobre a velocidade normal da voz (-10 a +25)
    modelo: str = "medium"
    idioma: str = ""               # vazio = detectar
    tradutor: str = "google"       # google | claude
    chave_claude: str = ""         # vazio = usa ANTHROPIC_API_KEY / login do "ant"
    audio_principal: str = "somente_portugues"  # somente_portugues | portugues | original
    legendas: bool = True
    fundo: float = 0.0             # volume do áudio original durante as falas (0 a 1)
    sons_pausas: bool = False      # mantém o áudio original nas pausas (vinhetas, música)
    pasta_saida: str = ""          # vazio = subpasta "Dublados" ao lado de cada vídeo
    pular_dublados: bool = True
    limpar_temporarios: bool = True
    atalho_perguntado: bool = False  # Dublador.exe já ofereceu o atalho na Área de Trabalho

    @classmethod
    def carregar(cls, path):
        cfg = cls()
        try:
            dados = carregar_json(path)
            nomes = {f.name for f in fields(cls)}
            for k, v in dados.items():
                if k in nomes:
                    setattr(cfg, k, v)
        except (OSError, ValueError):
            pass
        return cfg

    def salvar(self, path):
        salvar_json(path, asdict(self))


class Contexto:
    """Para onde vão as mensagens e o progresso de um vídeo; também checa o cancelamento."""

    def __init__(self, log=None, progresso=None, cancelar=None):
        self._log = log or (lambda m: print(m, flush=True))
        self._prog = progresso or (lambda f, e: None)
        self.cancelar = cancelar or threading.Event()

    def log(self, msg):
        self._log(msg)

    def checar(self):
        if self.cancelar.is_set():
            raise Cancelado()

    def progresso(self, frac, etapa):
        self.checar()
        self._prog(max(0.0, min(frac, 1.0)), etapa)


# ===================================================================== utilidades
def run(cmd, **kw):
    try:
        return subprocess.run(cmd, check=True, creationflags=SEM_JANELA, **kw)
    except FileNotFoundError:
        raise ErroDublagem(f"'{cmd[0]}' não encontrado." + ("" if CONGELADO else
                           " Instale o ffmpeg e coloque-o no PATH."))
    except subprocess.CalledProcessError as e:
        err = e.stderr.decode("utf-8", "replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        raise ErroDublagem(f"Falha ao rodar {cmd[0]}: {err.strip()[-500:]}")


def _abrir_av(path):
    import av  # PyAV já vem com o Whisper: dispensa o ffprobe (131 MB a menos no executável)
    return av.open(path)


def duracao(path):
    try:
        with _abrir_av(path) as c:
            if c.duration:
                return c.duration / 1_000_000
            dur = [float(s.duration * s.time_base) for s in c.streams if s.duration and s.time_base]
            if dur:
                return max(dur)
    except Exception:
        pass
    raise ErroDublagem(f"Não foi possível ler a duração de {os.path.basename(path)}")


def faixas_de_audio(path):
    try:
        with _abrir_av(path) as c:
            return len(c.streams.audio)
    except Exception:
        raise ErroDublagem(f"Não foi possível ler as faixas de áudio de {os.path.basename(path)}")


def salvar_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def carregar_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def caminhos(video, cfg):
    video = os.path.abspath(video)
    pasta = cfg.pasta_saida or os.path.join(os.path.dirname(video), PASTA_SAIDA_PADRAO)
    nome = os.path.splitext(os.path.basename(video))[0]
    tag = hashlib.md5(os.path.normcase(video).encode("utf-8")).hexdigest()[:6]
    trabalho = os.path.join(pasta, "_trabalho", f"{nome}-{tag}")
    return {
        "pasta": pasta,
        "trabalho": trabalho,
        "transcricao": os.path.join(trabalho, "transcricao.json"),
        "traducao": os.path.join(trabalho, "traducao.json"),
        "mp4": os.path.join(pasta, nome + "_PTBR.mp4"),
        "srt": os.path.join(pasta, nome + "_PTBR.srt"),
        "sincronia": os.path.join(trabalho, "sincronia.json"),
    }


def estado(video, cfg):
    """srt_editado | dublado | traduzido | transcrito | novo"""
    c = caminhos(video, cfg)
    if os.path.exists(c["mp4"]):
        if os.path.exists(c["srt"]) and os.path.getmtime(c["srt"]) > os.path.getmtime(c["mp4"]) + 1:
            return "srt_editado"  # legenda salva depois do vídeo: o usuário corrigiu algo
        return "dublado"
    if os.path.exists(c["traducao"]):
        return "traduzido"
    if os.path.exists(c["transcricao"]):
        return "transcrito"
    return "novo"


def listar_videos(entradas):
    """Expande pastas (com subpastas) em vídeos, ignorando resultados e arquivos de trabalho."""
    vistos, out = set(), []

    def add(p):
        p = os.path.normpath(os.path.abspath(p))
        if os.path.isdir(p):
            if os.path.basename(p) in (PASTA_SAIDA_PADRAO, "_trabalho"):
                return
            for nome in sorted(os.listdir(p), key=str.lower):
                add(os.path.join(p, nome))
        elif p.lower().endswith(VIDEO_EXT):
            base = os.path.basename(p).lower()
            if "_ptbr" in base or base.endswith(".parcial.mp4"):
                return
            if os.path.normcase(p) not in vistos:
                vistos.add(os.path.normcase(p))
                out.append(p)
    for e in entradas:
        add(e)
    return out


def impedir_suspensao(ativo):
    """Impede o Windows de suspender durante um lote longo (vale para a thread que chama)."""
    if os.name != "nt":
        return
    import ctypes
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if ativo else 0))


# ===================================================================== transcrição
_modelos = {}
_trava_modelo = threading.Lock()
PROMPT_WHISPER = {
    "en": "Chess lesson. 1.e4 e5 2.Nf3 Nc6 3.Bb5 a6 4.Ba4 Nf6 5.O-O. Castling kingside, O-O-O, check, "
          "checkmate, en passant, a pin on the d-file, a fork, a skewer, a passed pawn, the Sicilian Najdorf, "
          "the Caro-Kann, the Queen's Gambit, the Lucena position, the endgame, Stockfish.",
    "es": "Lección de ajedrez. 1.e4 e5 2.Cf3 Cc6 3.Ab5. Enroque, jaque, jaque mate, clavada, horquilla.",
    "de": "Schachlektion. 1.e4 e5 2.Sf3 Sc6 3.Lb5. Rochade, Schach, Schachmatt, Fesselung, Gabel.",
    "fr": "Leçon d'échecs. 1.e4 e5 2.Cf3 Cc6 3.Fb5. Roque, échec, échec et mat, clouage, fourchette.",
}


def carregar_modelo(nome, ctx):
    with _trava_modelo:
        if nome not in _modelos:
            from faster_whisper import WhisperModel
            ctx.log(f"Carregando Whisper '{nome}' (na primeira vez ele é baixado, pode demorar)...")
            threads = max(2, (os.cpu_count() or 4) - 2)  # deixa núcleos para a etapa B
            _modelos[nome] = WhisperModel(nome, device="cpu", compute_type="int8", cpu_threads=threads)
        return _modelos[nome]


def transcrever(video, cfg, cam, ctx):
    if os.path.exists(cam["transcricao"]):
        ctx.log("Transcrição já existe, reaproveitando.")
        return carregar_json(cam["transcricao"])

    wav = os.path.join(cam["trabalho"], "audio16k.wav")
    run(["ffmpeg", "-v", "error", "-y", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav], capture_output=True)
    with wave.open(wav) as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    os.remove(wav)
    total = max(len(audio) / 16000, 1)

    modelo = carregar_modelo(cfg.modelo, ctx)
    idioma = cfg.idioma or None
    if not idioma:
        try:
            idioma, prob, _ = modelo.detect_language(audio, vad_filter=True, language_detection_segments=3)
            ctx.log(f"Idioma detectado: {idioma} ({prob:.0%})")
        except Exception:
            idioma = None
    ctx.progresso(0.02, "Transcrevendo")
    segs, info = modelo.transcribe(audio, language=idioma, vad_filter=True, beam_size=5,
                                   condition_on_previous_text=False,
                                   initial_prompt=PROMPT_WHISPER.get(idioma))
    res = []
    for s in segs:
        texto = s.text.strip()
        if texto:
            res.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": texto})
        ctx.progresso(0.02 + 0.58 * min(s.end / total, 1), "Transcrevendo")
    dados = {"language": info.language, "duration": round(total, 1), "segments": res}
    salvar_json(cam["transcricao"], dados)
    ctx.log(f"Transcrição: {len(res)} trechos.")
    return dados


def juntar_frases(segs, pausa=0.8, max_dur=14.0):
    """Junta pedaços quebrados no meio da frase, para a tradução ter contexto."""
    out = []
    for s in segs:
        if out:
            a = out[-1]
            frase_aberta = not a["text"].rstrip().endswith((".", "?", "!"))
            if frase_aberta and s["start"] - a["end"] < pausa and s["end"] - a["start"] < max_dur:
                a["text"] += " " + s["text"]
                a["end"] = s["end"]
                continue
        out.append(dict(s))
    return out


# ===================================================================== tradução
def caminho_glossario():
    return os.path.join(APP_DIR, "glossario.txt")


def carregar_glossario():
    """Lê glossario.txt (linhas 'errado = certo') da pasta do programa."""
    pares = []
    if os.path.exists(caminho_glossario()):
        with open(caminho_glossario(), encoding="utf-8") as f:
            for linha in f:
                linha = linha.strip()
                if linha and not linha.startswith("#") and "=" in linha:
                    errado, certo = (p.strip() for p in linha.split("=", 1))
                    if errado:
                        pares.append((errado, certo))
    pares.sort(key=lambda p: -len(p[0]))  # frases mais longas primeiro
    return pares


def adicionar_ao_glossario(errado, certo):
    with open(caminho_glossario(), "a", encoding="utf-8") as f:
        f.write(f"\n{errado} = {certo}")


def aplicar_glossario(texto, pares):
    for errado, certo in pares:
        def troca(m, certo=certo):
            return certo[:1].upper() + certo[1:] if m.group(0)[:1].isupper() else certo
        texto = re.sub(r"(?<!\w)" + re.escape(errado) + r"(?!\w)", troca, texto, flags=re.IGNORECASE)
    return texto


def google_traduzir(texto, origem, tentativas=6):
    import requests
    for n in range(tentativas):
        try:
            r = requests.post("https://translate.googleapis.com/translate_a/single",
                              params={"client": "gtx", "sl": origem, "tl": "pt", "dt": "t"},
                              data={"q": texto}, timeout=30)
            if r.status_code == 200:
                r.encoding = "utf-8"
                return "".join(parte[0] for parte in r.json()[0] if parte[0]).strip()
        except (requests.RequestException, ValueError, IndexError, TypeError):
            pass
        time.sleep(min(3 * (n + 1), 15))
    raise ErroDublagem("Falha ao traduzir com o Google (sem internet ou serviço bloqueado).")


def traduzir_google(textos, origem, ctx, ini, fim):
    """Traduz em blocos de linhas (menos pedidos e mais contexto); refaz linha a linha se o bloco desalinhar."""
    out, i = [], 0
    while i < len(textos):
        j, tam = i, 0
        while j < len(textos) and (j == i or tam + len(textos[j]) < 3000):
            tam += len(textos[j]) + 1
            j += 1
        bloco = [t.replace("\n", " ") for t in textos[i:j]]
        res = [r.strip() for r in google_traduzir("\n".join(bloco), origem).split("\n")]
        if len(res) != len(bloco):
            res = [google_traduzir(t, origem) for t in bloco]
        out += res
        i = j
        ctx.progresso(ini + (fim - ini) * i / len(textos), "Traduzindo")
        time.sleep(0.4)
    return out


SISTEMA_CLAUDE = """Você traduz vídeos de xadrez para dublagem em português do Brasil.

Para cada fala recebida, escreva o que um narrador brasileiro de xadrez diria no mesmo trecho.
- Terminologia usada no Brasil: cavalo, bispo, torre, dama, rei, peão; roque/rocar (roque pequeno, roque grande), xeque, xeque-mate, cravada (pin), garfo/ataque duplo (fork), espeto (skewer), ataque descoberto, peão passado, coluna (file), fileira (rank), diagonal, abertura, meio-jogo, final (endgame), gambito, afogamento (stalemate), en passant, promoção, troca, sacrifício, iniciativa, tempo, lance, partida, engine/motor de análise.
- Lances em notação algébrica com as letras do português: R=rei, D=dama, T=torre, B=bispo, C=cavalo (ex.: Nf3 -> Cf3, Qxd5 -> Dxd5, Rook e1 -> Te1, O-O fica O-O).
- Nomes de aberturas como são conhecidos no Brasil (Defesa Siciliana, Gambito da Dama, Abertura Espanhola/Ruy López, Defesa Francesa...). Nomes de jogadores não se traduzem.
- A dublagem precisa caber no tempo da fala original (campo "segundos"): seja conciso, corte hesitações, repetições e muletas ("um", "you know", "basically") sem perder o conteúdo.
- Responda com exatamente uma tradução por id, na mesma ordem. Não junte nem divida falas; use as falas vizinhas como contexto.
- Se a fala for só ruído ou hesitação, devolva texto vazio."""

ESQUEMA_CLAUDE = {
    "type": "object",
    "properties": {"falas": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "integer"}, "pt": {"type": "string"}},
        "required": ["id", "pt"], "additionalProperties": False}}},
    "required": ["falas"], "additionalProperties": False,
}


def traduzir_claude(segs, origem, cfg, glossario, ctx, ini, fim, bloco=120):
    import anthropic
    try:
        cliente = anthropic.Anthropic(api_key=cfg.chave_claude or None, max_retries=4)
    except Exception as e:
        raise ErroDublagem(f"Não foi possível iniciar o Claude: {e}")
    sistema = SISTEMA_CLAUDE
    if glossario:
        sistema += "\n\nCorreções obrigatórias do usuário (errado = certo):\n" + \
            "\n".join(f"- {e} = {c}" for e, c in glossario)
    out = []
    for i in range(0, len(segs), bloco):
        parte = segs[i:i + bloco]
        entrada = [{"id": i + k, "texto": s["text"], "segundos": round(s["end"] - s["start"], 1)}
                   for k, s in enumerate(parte)]
        antes = [s["text"] for s in segs[max(0, i - 3):i]]
        pedido = (f"Idioma original: {origem or 'detectar'}.\n"
                  + (f"Contexto anterior (não traduzir): {json.dumps(antes, ensure_ascii=False)}\n" if antes else "")
                  + "Falas:\n" + json.dumps(entrada, ensure_ascii=False))
        try:
            with cliente.beta.messages.stream(
                model=MODELO_CLAUDE, max_tokens=64000,
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": ESQUEMA_CLAUDE}},
                system=sistema, messages=[{"role": "user", "content": pedido}],
            ) as stream:
                msg = stream.get_final_message()
        except anthropic.AuthenticationError:
            raise ErroDublagem("Chave da API do Claude inválida.")
        except anthropic.APIError as e:
            raise ErroDublagem(f"Erro na API do Claude: {e}")
        except TypeError as e:  # o SDK acusa falta de credencial assim
            if "authentication" in str(e).lower():
                raise ErroDublagem("Nenhuma chave da API do Claude configurada.")
            raise
        if msg.stop_reason in ("refusal", "max_tokens"):
            raise ErroDublagem(f"O Claude não concluiu a tradução ({msg.stop_reason}).")
        texto = next((b.text for b in msg.content if b.type == "text"), "")
        por_id = {f["id"]: f["pt"].strip() for f in json.loads(texto)["falas"]}
        faltando = [e["id"] for e in entrada if e["id"] not in por_id]
        if faltando:
            raise ErroDublagem(f"O Claude não devolveu {len(faltando)} fala(s).")
        out += [por_id[e["id"]] for e in entrada]
        ctx.progresso(ini + (fim - ini) * min(i + bloco, len(segs)) / len(segs), "Traduzindo (Claude)")
    return out


def traduzir(dados, cfg, cam, ctx):
    if os.path.exists(cam["traducao"]):
        ctx.log("Tradução já existe, reaproveitando.")
        return carregar_json(cam["traducao"])

    segs = juntar_frases(dados["segments"])
    origem = cfg.idioma or dados.get("language") or "auto"
    glossario = carregar_glossario()
    tradutor = cfg.tradutor
    if not segs:
        textos = []
    elif tradutor == "claude":
        ctx.log(f"Traduzindo {len(segs)} falas com o Claude...")
        try:
            textos = traduzir_claude(segs, origem, cfg, glossario, ctx, 0.6, 0.66)
        except ErroDublagem as e:
            ctx.log(f"Aviso: {e} Usando o Google neste vídeo.")
            tradutor = "google"
    if segs and tradutor == "google":
        ctx.log(f"Traduzindo {len(segs)} falas com o Google...")
        textos = traduzir_google([s["text"] for s in segs], origem, ctx, 0.6, 0.66)
    for s, t in zip(segs, textos):
        s["pt"] = aplicar_glossario(t, glossario)
    trad = {"language": origem, "tradutor": tradutor, "segments": segs}
    salvar_json(cam["traducao"], trad)
    return trad


# ===================================================================== xadrez -> fala
PECAS = {"K": "Rei", "R": "Rei", "Q": "Dama", "D": "Dama", "T": "Torre",
         "B": "Bispo", "N": "Cavalo", "C": "Cavalo"}
_ROQUE = re.compile(r"(?<![\w-])(O-O-O|0-0-0|O-O|0-0)([+#]?)(?![\w-])")
_LANCE = re.compile(
    r"(?<![\w/.])(?P<num>\d{1,3}\.(?:\.\.)?\s?)?"
    r"(?P<peca>[KQRBNDTC])?(?P<de>[a-h]?[1-8]?)(?P<x>[x:])?(?P<casa>[a-h][1-8])"
    r"(?:=?(?P<promo>[QRBNDTC]))?(?P<xq>[+#])?(?P<aval>[!?]{1,2})?(?![\w])")


def _casa(c):
    return ("é " + c[1]) if c[0] == "e" else c  # "e4" isolado é lido como "e quatro"


def _lance_falado(m):
    if not (m["peca"] or m["x"] or m["num"] or m["promo"] or m["xq"]):
        return _casa(m["casa"])  # casa solta, ex.: "o peão em e4"
    if not m["peca"] and m["de"] and not m["x"]:
        return m.group(0)  # não parece lance
    partes = []
    if m["num"]:
        partes.append(m["num"].strip(" .") + ".")
    if m["peca"]:
        # "R" com desambiguação (Rfe1) só pode ser torre em notação inglesa: o rei nunca precisa.
        partes.append("Torre" if m["peca"] == "R" and m["de"] else PECAS[m["peca"]])
    if m["de"]:
        partes.append(_casa(m["de"]) if len(m["de"]) == 2 else ("é" if m["de"] == "e" else m["de"]))
    if m["x"]:
        partes.append("toma")
    partes.append(_casa(m["casa"]))
    if m["promo"]:
        partes.append("promove a " + PECAS[m["promo"]].lower())
    if m["xq"]:
        partes.append("xeque-mate" if m["xq"] == "#" else "xeque")
    return " ".join(partes)


def texto_falado(texto):
    """Converte notação de xadrez em algo que a voz lê bem: 'Cf3+' -> 'Cavalo f3 xeque'."""
    def roque(m):
        r = "grande roque" if len(m[1]) == 5 else "roque"
        return r + ({"+": " xeque", "#": " xeque-mate"}.get(m[2], ""))
    texto = _ROQUE.sub(roque, texto)
    partes, ultimo, fim_lance = [], 0, None
    for m in _LANCE.finditer(texto):
        meio = texto[ultimo:m.start()]
        if fim_lance is not None and meio.strip() == "" and meio:
            meio = ", "  # lances seguidos: "1.e4 e5 2.Cf3" -> "1. é 4, é 5, 2. Cavalo f3"
        partes += [meio, _lance_falado(m)]
        ultimo, fim_lance = m.end(), m.end()
    partes.append(texto[ultimo:])
    return "".join(partes)


# ===================================================================== voz
async def _tts(texto, voz, velocidade, destino, limite=90):
    """Gera a fala em `destino`. Arquivo temporário único e limite de tempo: uma conexão presa
    com o serviço de voz não pode travar um lote de horas."""
    import edge_tts
    tmp = f"{destino}.{os.getpid()}-{threading.get_ident()}.part"
    try:
        await asyncio.wait_for(edge_tts.Communicate(texto, voz, rate=f"{velocidade:+d}%").save(tmp), limite)
        os.replace(tmp, destino)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def decodificar(path, tempo=1.0):
    af = ["-af", f"atempo={tempo:.4f}"] if abs(tempo - 1) > 1e-3 else []
    raw = run(["ffmpeg", "-v", "error", "-i", path, *af, "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
              capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def aparar(a, limiar=0.01):
    idx = np.where(np.abs(a) > limiar)[0]
    return a[max(idx[0] - 480, 0): idx[-1] + 2400] if len(idx) else a


def duracao_fala(path):
    return len(aparar(decodificar(path))) / SR


async def sintetizar(segs, cfg, pasta_voz, ctx):
    """Gera a voz de todas as falas (várias ao mesmo tempo). Se uma fala não cabe no espaço até a
    próxima, gera de novo com a voz mais rápida (soa melhor que acelerar o áudio depois)."""
    voz = VOZES.get(cfg.voz, cfg.voz)
    sem = asyncio.Semaphore(TTS_PARALELO)
    feitos = [0]

    async def gerar(texto, vel):
        chave = hashlib.md5(f"{voz}|{vel}|{texto}".encode("utf-8")).hexdigest()[:14]
        p = os.path.join(pasta_voz, chave + ".mp3")
        if not os.path.exists(p):
            async with sem:
                for n in range(5):
                    try:
                        await _tts(texto, voz, vel, p)
                        break
                    except Exception as e:  # rede instável ou serviço lento: tenta de novo
                        motivo = "tempo esgotado" if isinstance(e, asyncio.TimeoutError) else str(e) or type(e).__name__
                        if n == 4:
                            raise ErroDublagem(f"Falha ao gerar a voz depois de 5 tentativas ({motivo}).")
                        ctx.log(f"Voz: tentativa {n + 1} falhou ({motivo}); tentando de novo.")
                        await asyncio.sleep(5 * (n + 1))
        return p

    async def uma(i):
        s = segs[i]
        falado = texto_falado(s["pt"])
        espaco = (segs[i + 1]["start"] - s["start"]) if i + 1 < len(segs) else 1e9
        vel = cfg.velocidade
        p = await gerar(falado, vel)
        d = await asyncio.to_thread(duracao_fala, p)
        if d > espaco * 1.03:
            extra = min(math.ceil((d / espaco - 1) * 100), MAX_VELOCIDADE_EXTRA)
            if extra >= 3:
                vel = cfg.velocidade + extra
                p = await gerar(falado, vel)
        feitos[0] += 1
        ctx.progresso(0.66 + 0.24 * feitos[0] / len(segs), f"Gerando voz {feitos[0]}/{len(segs)}")
        return p

    return await asyncio.gather(*(uma(i) for i in range(len(segs))))


# ===================================================================== mixagem e vídeo
def _suavizar(x, n):
    if n <= 1:
        return x
    k = np.ones(n) / n
    return np.convolve(np.pad(x, (n // 2, n - 1 - n // 2), mode="edge"), k, mode="valid")


def montar(video, segs, falas, cam, cfg, ctx):
    dur = duracao(video)
    n = int(dur * SR)
    faixa = np.zeros(n + 60 * SR, dtype=np.float32)
    cursor, estouros, colocadas = 0, 0, []
    for i, (s, p) in enumerate(zip(segs, falas)):
        inicio = max(int(s["start"] * SR), cursor)
        prox = int(segs[i + 1]["start"] * SR) if i + 1 < len(segs) else len(faixa)
        espaco = max(prox - inicio, int(0.4 * SR))
        a = aparar(decodificar(p))
        if len(a) > espaco:
            a = aparar(decodificar(p, min(len(a) / espaco, MAX_ATEMPO)))
        a = a[:len(faixa) - inicio]
        faixa[inicio:inicio + len(a)] += a
        colocadas.append((inicio / SR, (inicio + len(a)) / SR, s["pt"]))
        cursor = inicio + len(a) + int(0.08 * SR)
        if cursor > prox:
            estouros += 1
        ctx.progresso(0.9 + 0.05 * (i + 1) / len(segs), "Sincronizando")
    if estouros:
        ctx.log(f"Aviso: {estouros} fala(s) mais longas que o original atrasaram um pouco a seguinte.")

    faixa = faixa[:max(n, min(cursor, len(faixa)))]
    pico = np.abs(faixa).max()
    if pico > 0:
        faixa *= 0.89 / pico

    if cfg.fundo > 0 or cfg.sons_pausas:
        # Envelope a 100 Hz: volume "fundo" onde há fala (original ou dublada), "pausa" no resto.
        pausa = 1.0 if cfg.sons_pausas else cfg.fundo
        env = np.full(len(faixa) // (SR // 100) + 1, pausa, dtype=np.float32)
        for a, b in [(s["start"], s["end"]) for s in segs] + [(a, b) for a, b, _ in colocadas]:
            env[max(int((a - 0.25) * 100), 0):int((b + 0.25) * 100)] = cfg.fundo
        env = np.repeat(_suavizar(env, 30), SR // 100)[:len(faixa)]
        orig = decodificar(video)[:len(faixa)]
        faixa[:len(orig)] += orig * env[:len(orig)]

    wav = os.path.join(cam["trabalho"], "dublagem.wav")
    run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "-",
         "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-ar", str(SR), wav],
        input=faixa.astype(np.float32).tobytes(), capture_output=True)
    return wav, colocadas


def _tempo_srt(t):
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def _quebrar(texto, largura=42):
    linhas, atual = [], ""
    for p in texto.split():
        if atual and len(atual) + 1 + len(p) > largura:
            linhas.append(atual)
            atual = p
        else:
            atual = f"{atual} {p}".strip()
    if atual:
        linhas.append(atual)
    if len(linhas) > 2:  # no máximo 2 linhas: redistribui ao meio
        palavras = texto.split()
        meio = len(palavras) // 2
        linhas = [" ".join(palavras[:meio]), " ".join(palavras[meio:])]
    return "\n".join(linhas)


def escrever_srt(colocadas, path):
    with open(path, "w", encoding="utf-8") as f:
        for i, (a, b, texto) in enumerate(colocadas, 1):
            f.write(f"{i}\n{_tempo_srt(a)} --> {_tempo_srt(max(b, a + 1.0))}\n{_quebrar(texto)}\n\n")
    return path


_TEMPO_SRT = re.compile(r"(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})")


def ler_srt(path):
    """Lê uma legenda .srt (UTF-8 ou ANSI) e devolve [(início, fim, texto)] em ordem de tempo."""
    with open(path, "rb") as f:
        bruto = f.read()
    for cod in ("utf-8-sig", "cp1252", "latin-1"):  # latin-1 nunca falha
        try:
            texto = bruto.decode(cod)
            break
        except UnicodeDecodeError:
            continue
    texto = texto.replace("\r\n", "\n").replace("\r", "\n")
    blocos = []
    for bloco in re.split(r"\n[ \t]*\n", texto.strip()):
        linhas = bloco.split("\n")
        for k, linha in enumerate(linhas):
            tempos = list(_TEMPO_SRT.finditer(linha)) if "-->" in linha else []
            if len(tempos) >= 2:
                a, b = ((int(h) * 3600 + int(m) * 60 + int(sg) + int(ms.ljust(3, "0")) / 1000)
                        for h, m, sg, ms in (t.groups() for t in tempos[:2]))
                fala = " ".join(x.strip() for x in linhas[k + 1:] if x.strip())
                fala = re.sub(r"<[^>]+>|\{\\[^}]*\}", "", fala)  # tags <i>, {\an8}...
                blocos.append((a, b, " ".join(fala.split())))
                break
    return sorted(blocos, key=lambda x: x[0])


def importar_srt(video, cfg):
    """Usa a legenda (possivelmente editada) como nova tradução do vídeo.
    Falas cujo horário não mudou voltam ao tempo da fala original (guardado em sincronia.json),
    para que atrasos da dublagem anterior não fiquem congelados; falas com horário novo usam o da legenda.
    Devolve (total de falas, falas alteradas)."""
    cam = caminhos(video, cfg)
    if not os.path.exists(cam["srt"]):
        raise ErroDublagem("Legenda (.srt) não encontrada.")
    blocos = ler_srt(cam["srt"])
    if not blocos:
        raise ErroDublagem("A legenda está vazia ou num formato não reconhecido.")
    sinc = {}
    if os.path.exists(cam["sincronia"]):
        sinc = {e["srt_ms"]: e for e in carregar_json(cam["sincronia"])}
    trad = carregar_json(cam["traducao"]) if os.path.exists(cam["traducao"]) else {"segments": []}
    antigos = trad.get("segments", [])
    novos, alteradas, sem_par = [], 0, 0
    for a, b, fala in blocos:
        e = sinc.get(int(round(a * 1000)))
        if e:
            novos.append({"start": e["start"], "end": e["end"], "text": e["text"], "pt": fala})
            alteradas += fala != " ".join(e["pt"].split())
        else:  # horário mudou ou fala nova: vale o tempo da legenda
            orig = " ".join(s["text"] for s in antigos if s["start"] < b and s["end"] > a)
            novos.append({"start": round(a, 3), "end": round(b, 3), "text": orig, "pt": fala})
            alteradas += 1
            sem_par += 1
    # falas da dublagem anterior que sumiram da legenda (as de horário mudado já contaram acima)
    casadas = len(novos) - sem_par
    removidas = max(len(sinc) - casadas - sem_par, 0)
    os.makedirs(cam["trabalho"], exist_ok=True)
    if os.path.exists(cam["traducao"]):
        shutil.copy(cam["traducao"], os.path.join(cam["trabalho"], "traducao.antes_da_legenda.json"))
    trad["segments"] = sorted(novos, key=lambda s: s["start"])
    trad["da_legenda"] = True
    salvar_json(cam["traducao"], trad)
    return len(novos), alteradas + removidas


def gerar_video(video, wav, saida, audio_principal="portugues", legenda=None):
    if audio_principal not in ("portugues", "original", "somente_portugues"):
        raise ValueError("Áudio principal inválido")
    quantidade = faixas_de_audio(video)
    if audio_principal == "somente_portugues":
        quantidade = 0
    original_primeiro = audio_principal == "original" and quantidade > 0
    mapas = ["-map", "0:a?", "-map", "1:a"] if original_primeiro else ["-map", "1:a"]
    if not original_primeiro and audio_principal != "somente_portugues":
        mapas += ["-map", "0:a?"]
    indice_pt = quantidade if original_primeiro else 0
    entradas = ["-i", video, "-i", wav] + (["-i", legenda] if legenda else [])
    cmd = ["ffmpeg", "-v", "error", "-y", *entradas, "-map", "0:v:0", *mapas]
    if legenda:
        cmd += ["-map", "2:0", "-c:s", "mov_text", "-metadata:s:s:0", "language=por",
                "-metadata:s:s:0", "title=Português (BR)", "-disposition:s:0", "0"]  # disponível, mas desligada
    cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            f"-metadata:s:a:{indice_pt}", "language=por",
            f"-metadata:s:a:{indice_pt}", "title=Português (BR)"]
    for indice in range(quantidade + 1):
        cmd += [f"-disposition:a:{indice}", "default" if indice == 0 else "0"]
    parcial = os.path.splitext(saida)[0] + ".parcial.mp4"  # só vira o arquivo final se terminar
    run([*cmd, "-movflags", "+faststart", parcial], capture_output=True)
    os.replace(parcial, saida)


# ===================================================================== etapas
def preparar(video, cfg, ctx):
    """Etapa A: transcreve e traduz. Devolve a tradução."""
    cam = caminhos(video, cfg)
    os.makedirs(cam["trabalho"], exist_ok=True)
    dados = transcrever(video, cfg, cam, ctx)
    trad = traduzir(dados, cfg, cam, ctx)
    ctx.progresso(0.66, "Traduzido")
    return trad


def finalizar(video, cfg, ctx):
    """Etapa B: voz, mixagem e MP4. Devolve o caminho do vídeo dublado."""
    cam = caminhos(video, cfg)
    if not os.path.exists(cam["traducao"]):
        raise ErroDublagem("Vídeo ainda não traduzido.")
    trad = carregar_json(cam["traducao"])
    segs = [s for s in trad["segments"] if s.get("pt", "").strip()]
    if not segs:
        raise ErroDublagem("Nenhuma fala encontrada no vídeo.")
    pasta_voz = os.path.join(cam["trabalho"], "voz")
    os.makedirs(pasta_voz, exist_ok=True)
    falas = asyncio.run(sintetizar(segs, cfg, pasta_voz, ctx))
    wav, colocadas = montar(video, segs, falas, cam, cfg, ctx)
    ctx.progresso(0.96, "Gerando o MP4")
    srt = escrever_srt(colocadas, cam["srt"]) if cfg.legendas else None
    # Guarda, para cada legenda, o tempo da fala original: permite refazer a partir do .srt editado.
    salvar_json(cam["sincronia"], [{"srt_ms": int(round(a * 1000)), "start": s["start"], "end": s["end"],
                                    "text": s["text"], "pt": s["pt"]} for s, (a, b, _) in zip(segs, colocadas)])
    gerar_video(video, wav, cam["mp4"], cfg.audio_principal, srt)
    os.remove(wav)
    if cfg.limpar_temporarios:
        shutil.rmtree(pasta_voz, ignore_errors=True)
    ctx.progresso(1.0, "Pronto")
    return cam["mp4"]


def processar(video, cfg=None, ctx=None):
    """Dubla um vídeo do começo ao fim."""
    cfg, ctx = cfg or Config(), ctx or Contexto()
    preparar(video, cfg, ctx)
    return finalizar(video, cfg, ctx)


def refazer(video, cfg, desde="traducao"):
    """Apaga resultados para refazer: desde='traducao' (mantém a transcrição) ou 'tudo'."""
    cam = caminhos(video, cfg)
    for p in (cam["mp4"], cam["srt"]):
        if os.path.exists(p):
            os.remove(p)
    if desde == "tudo":
        shutil.rmtree(cam["trabalho"], ignore_errors=True)
    elif os.path.exists(cam["traducao"]):
        os.remove(cam["traducao"])


# ===================================================================== lote
class Eventos:
    """Recebe notícias do lote. A interface gráfica substitui estes métodos."""

    def log(self, msg):
        print(msg, flush=True)

    def status(self, video, texto):
        print(f"[{os.path.basename(video)}] {texto}", flush=True)

    def progresso(self, video, frac, etapa):
        pass

    def concluido(self, video, saida):
        pass


class Lote:
    """Dubla vários vídeos. modo='completo' (A+B) ou 'preparar' (só A, para revisar antes).
    A etapa A (CPU: Whisper) do próximo vídeo roda em paralelo com a B (rede/ffmpeg) do anterior."""

    def __init__(self, videos, cfg, modo="completo", eventos=None):
        self.videos, self.cfg, self.modo = list(videos), cfg, modo
        self.ev = eventos or Eventos()
        self.cancelar = threading.Event()
        self.resumo = {"feitos": 0, "preparados": 0, "erros": 0, "pulados": 0, "ultimo": None}
        self._trava = threading.Lock()
        self._sinal = time.time()  # última notícia de progresso (para o vigia)
        pasta_logs = os.path.join(APP_DIR, "logs")
        os.makedirs(pasta_logs, exist_ok=True)
        self.arquivo_log = os.path.join(pasta_logs, datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S.log"))

    def log(self, msg):
        linha = f"{datetime.datetime.now():%H:%M:%S} {msg}"
        with self._trava, open(self.arquivo_log, "a", encoding="utf-8") as f:
            f.write(linha + "\n")
        self.ev.log(msg)

    def _ctx(self, video):
        nome = os.path.basename(video)

        def progresso(f, e):
            self._sinal = time.time()
            self.ev.progresso(video, f, e)
        return Contexto(log=lambda m: self.log(f"[{nome}] {m}"), progresso=progresso, cancelar=self.cancelar)

    def _vigiar(self, fim, minutos=15):
        """Se nada progredir por muito tempo, grava no registro onde cada etapa está parada."""
        avisado = False
        while not fim.wait(30):
            parado = time.time() - self._sinal
            if parado > minutos * 60 and not avisado:
                import faulthandler
                self.log(f"AVISO: nenhum progresso há {parado / 60:.0f} min. Estado gravado no registro.")
                with self._trava, open(self.arquivo_log, "a", encoding="utf-8") as f:
                    faulthandler.dump_traceback(file=f, all_threads=True)
                avisado = True
            elif parado < 60:
                avisado = False

    def _erro(self, video, e):
        with self._trava:
            self.resumo["erros"] += 1
        self.ev.status(video, "✖ erro")
        self.log(f"[{os.path.basename(video)}] ERRO: {e}")

    def executar(self):
        impedir_suspensao(True)
        inicio = time.time()
        fila = queue.Queue()
        self.log(f"Lote: {len(self.videos)} vídeo(s), modo {self.modo}, tradutor {self.cfg.tradutor}, "
                 f"voz {self.cfg.voz}, modelo {self.cfg.modelo}.")

        def etapa_a():
            try:
                for v in self.videos:
                    if self.cancelar.is_set():
                        break
                    st = estado(v, self.cfg)
                    if st == "dublado" and self.cfg.pular_dublados:
                        self.resumo["pulados"] += 1
                        self.ev.status(v, "✔ já dublado")
                        continue
                    if st == "srt_editado":
                        try:
                            total, alt = importar_srt(v, self.cfg)
                        except Exception as e:
                            self._erro(v, e)
                            continue
                        self.log(f"[{os.path.basename(v)}] Legenda editada: {alt} alteração(ões), {total} fala(s) "
                                 "na legenda; refazendo a dublagem com ela.")
                        if self.modo == "completo":
                            self.ev.status(v, "na fila da voz")
                            fila.put(v)
                        else:
                            self.resumo["preparados"] += 1
                            self.ev.status(v, "✎ pronto p/ revisar")
                        continue
                    if self.modo == "completo" and st == "traduzido":
                        self.ev.status(v, "na fila da voz")
                        fila.put(v)  # tradução pronta (talvez revisada): vai direto para a voz
                        continue
                    self.ev.status(v, "transcrevendo…")
                    try:
                        preparar(v, self.cfg, self._ctx(v))
                    except Cancelado:
                        self.ev.status(v, "cancelado")
                        break
                    except Exception as e:
                        self._erro(v, e)
                        continue
                    if self.modo == "completo":
                        self.ev.status(v, "na fila da voz")
                        fila.put(v)
                    else:
                        self.resumo["preparados"] += 1
                        self.ev.status(v, "✎ pronto p/ revisar")
            finally:
                fila.put(None)

        def etapa_b():
            while (v := fila.get()) is not None:
                if self.cancelar.is_set():
                    self.ev.status(v, "cancelado")
                    continue
                self.ev.status(v, "gerando voz…")
                try:
                    saida = finalizar(v, self.cfg, self._ctx(v))
                except Cancelado:
                    self.ev.status(v, "cancelado")
                    continue
                except Exception as e:
                    self._erro(v, e)
                    continue
                with self._trava:
                    self.resumo["feitos"] += 1
                    self.resumo["ultimo"] = saida
                self.ev.status(v, "✔ dublado")
                self.ev.concluido(v, saida)
                self.log(f"[{os.path.basename(v)}] Pronto: {saida}")

        ta = threading.Thread(target=etapa_a, daemon=True)
        tb = threading.Thread(target=etapa_b, daemon=True)
        fim = threading.Event()
        tv = threading.Thread(target=self._vigiar, args=(fim,), daemon=True)
        ta.start()
        tb.start()
        tv.start()
        ta.join()
        tb.join()
        fim.set()
        impedir_suspensao(False)
        r = self.resumo
        mins = (time.time() - inicio) / 60
        self.log(f"Fim do lote em {mins:.0f} min: {r['feitos']} dublado(s), {r['preparados']} preparado(s), "
                 f"{r['pulados']} pulado(s), {r['erros']} com erro.")
        return r


# ===================================================================== linha de comando
def main():
    ap = argparse.ArgumentParser(description="Dubla vídeos para português do Brasil.")
    ap.add_argument("entradas", nargs="+", help="vídeos e/ou pastas (subpastas incluídas)")
    ap.add_argument("--voz", default="antonio", choices=VOZES)
    ap.add_argument("--velocidade", type=int, default=0, help="%% sobre a velocidade normal da voz")
    ap.add_argument("--modelo", default="medium", choices=MODELOS)
    ap.add_argument("--idioma", default="", help="idioma falado (en, es, de...); padrão: detectar")
    ap.add_argument("--tradutor", default="google", choices=["google", "claude"])
    ap.add_argument("--so-preparar", action="store_true", help="só transcreve e traduz (para revisar)")
    ap.add_argument("--fundo", type=float, default=0.0, help="volume do original durante as falas (0-1)")
    ap.add_argument("--sons-pausas", action="store_true", help="mantém o som original nas pausas")
    ap.add_argument("--saida", default="", help="pasta de saída (padrão: 'Dublados' ao lado do vídeo)")
    ap.add_argument("--audio-principal", choices=["portugues", "original", "somente_portugues"],
                    default="portugues")
    ap.add_argument("--sem-legendas", action="store_true")
    ap.add_argument("--refazer", action="store_true", help="não pula vídeos já dublados")
    a = ap.parse_args()
    cfg = Config(voz=a.voz, velocidade=a.velocidade, modelo=a.modelo, idioma=a.idioma, tradutor=a.tradutor,
                 audio_principal=a.audio_principal, legendas=not a.sem_legendas, fundo=a.fundo,
                 sons_pausas=a.sons_pausas, pasta_saida=a.saida, pular_dublados=not a.refazer)
    videos = listar_videos(a.entradas)
    if not videos:
        sys.exit("Nenhum vídeo encontrado.")
    lote = Lote(videos, cfg, "preparar" if a.so_preparar else "completo")
    try:
        r = lote.executar()
    except KeyboardInterrupt:
        lote.cancelar.set()
        sys.exit("Cancelado.")
    sys.exit(1 if r["erros"] else 0)


if __name__ == "__main__":
    main()
