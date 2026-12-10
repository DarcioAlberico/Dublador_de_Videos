"""Glossário de xadrez: prompt do Gemini, correções pós-tradução e leitura da notação.

O glossário fica em ``glossario_xadrez.json`` na raiz do aplicativo e é relido a cada
uso, para que edições do usuário valham sem reiniciar.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from .subtitles import Cue

GLOSSARY_PATH = Path(__file__).resolve().parent.parent / "glossario_xadrez.json"
IMPORTED_NAME = "glossario_importado.json"  # gerado por ferramentas/extrair_substituicoes.py

_PT_PIECES = {"R": "rei", "D": "dama", "T": "torre", "B": "bispo", "C": "cavalo"}
_LETTERS = {"a": "á", "b": "bê", "c": "cê", "d": "dê", "e": "é", "f": "éfe", "g": "gê", "h": "agá"}
_NUMBERS = {"1": "um", "2": "dois", "3": "três", "4": "quatro", "5": "cinco", "6": "seis", "7": "sete", "8": "oito"}
_SUFFIX = {"+": " xeque", "#": " mate", "": ""}

# Lances em notação brasileira: peça, desambiguação, captura, casa, promoção, xeque/mate.
_PIECE_MOVE = re.compile(r"(?<!\w)([RDTBC])([a-h]?[1-8]?)([x:]?)([a-h][1-8])(?:=?([DTBC]))?([+#]?)(?![\w])")
_PAWN_MOVE = re.compile(r"(?<!\w)([a-h])(?:([x:])([a-h][1-8])|([1-8]))(?:=?([DTBC]))?([+#]?)(?![\w])")
_LONG_MOVE = re.compile(r"(?<=[a-h][1-8])-(?=[a-h][1-8](?!\w))")
_FILE_LETTER = re.compile(r"(?<!\w)(colunas?)\s+([a-hA-H])(?!\w)", re.IGNORECASE)
_CASTLE = re.compile(r"(?<![\w-])([O0])-\1(-\1)?([+#]?)(?![\w-])")


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(f"Glossário de xadrez não encontrado: {path}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{path.name} tem um erro de formato (linha {exc.lineno}): {exc.msg}") from exc


def load_glossary(path: Path | None = None) -> dict:
    """Lê o glossário e junta o importado (verbos e correções), se existir ao lado.

    Verbos do próprio glossário vencem os importados; correções importadas listadas
    em "importadas_desativadas" (aba Importadas do editor) ficam de fora.
    """
    path = path or GLOSSARY_PATH
    glossary = _read_json(path)
    imported = path.with_name(IMPORTED_NAME)
    if imported.exists():
        extra = _read_json(imported)
        disabled = {key.lower() for key in glossary.get("importadas_desativadas", [])}
        glossary["verbos_plural"] = {**extra.get("verbos_plural", {}), **glossary.get("verbos_plural", {})}
        glossary["correcoes_importadas"] = {
            key: value for key, value in extra.get("correcoes_importadas", {}).items() if key.lower() not in disabled
        }
    return glossary


def whisper_prompt(language: str | None, glossary: dict | None = None) -> str | None:
    """Texto curto com o vocabulário de xadrez no idioma falado, para orientar o WhisperX."""
    if not language:
        return None
    glossary = glossary or load_glossary()
    return glossary.get("dica_transcricao", {}).get(language) or None


def gemini_instructions(source: str | None, glossary: dict | None = None) -> str:
    """Bloco de contexto e terminologia obrigatória para o prompt do Gemini."""
    glossary = glossary or load_glossary()
    languages = [source] if source in ("en", "es") else ["en", "es"]
    lines = []
    for term in glossary.get("termos", []):
        originals = [word for lang in languages for word in term.get(lang, [])]
        if not originals:
            continue
        line = f"- {' / '.join(dict.fromkeys(originals))} → {term['pt']}"
        if term.get("nunca"):
            line += f" (nunca: {', '.join(term['nunca'])})"
        if term.get("nota"):
            line += f" [{term['nota']}]"
        lines.append(line)
    return (
        "CONTEXTO: este vídeo é uma aula/comentário de XADREZ. Use a terminologia de xadrez "
        "usada no Brasil, de forma consistente em todas as falas.\n"
        "TERMINOLOGIA OBRIGATÓRIA (original → português):\n"
        + "\n".join(lines)
        + "\nNOTAÇÃO: copie lances e casas exatamente como no original (ex.: Nf3, Qxd5, e4, O-O); "
        "eles são convertidos para a notação brasileira automaticamente depois."
    )


def _keep_case(original: str, replacement: str) -> str:
    if original.isupper() and len(original) > 1:
        return replacement.upper()
    if original[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement


@lru_cache(maxsize=8)
def _corrections_pattern(words: tuple[str, ...]) -> re.Pattern:
    """Palavra inteira; chaves que começam/terminam com hífen ou ponto ('-file.') não exigem borda."""
    parts = []
    for word in sorted(words, key=len, reverse=True):
        start = r"(?<![\w-])" if word[:1].isalnum() else ""
        end = r"(?![\w-])" if word[-1:].isalnum() else ""
        parts.append(start + re.escape(word) + end)
    return re.compile("|".join(parts), re.IGNORECASE)


def _replace(text: str, fixes: dict[str, str]) -> str:
    if not fixes:
        return text
    lowered: dict[str, str] = {}
    for key, value in fixes.items():
        # "o quadrado" e "O quadrado" viram a mesma chave: vale a versão minúscula,
        # senão "A casa" apareceria no meio da frase (a maiúscula do início é refeita por _keep_case).
        if key.lower() not in lowered or key == key.lower():
            lowered[key.lower()] = value
    fixes = lowered
    pattern = _corrections_pattern(tuple(fixes))
    return pattern.sub(lambda m: _keep_case(m.group(0), fixes[m.group(0).lower()]), text)


def apply_corrections(text: str, glossary: dict | None = None) -> str:
    """Troca termos que nunca estão certos num vídeo de xadrez (cavaleiro → cavalo).

    Uma passada com as importadas do Substituicoes.txt e as do glossário principal
    juntas (vence o trecho mais longo; na mesma chave, o glossário principal) e outra
    só com as principais, para o que a importada deixou ("a troca de rainhas" → damas).
    """
    glossary = glossary or load_glossary()
    own = glossary.get("correcoes_automaticas", {})
    def lowered(fixes: dict[str, str]) -> dict[str, str]:
        # "O quadrado"/"o quadrado" viram uma chave só; vale a versão minúscula ("a casa"), e _keep_case
        # refaz a maiúscula só quando o texto a tinha. Sem isso, "enfraquece o quadrado b5" virava "A casa".
        out: dict[str, str] = {}
        for key, value in fixes.items():
            if key.lower() not in out or key == key.lower():
                out[key.lower()] = value
        return out

    merged = lowered(glossary.get("correcoes_importadas", {})) | lowered(own)
    return _replace(_replace(text, merged), own)


# "o branco joga" → "as brancas jogam": o tradutor local trata os lados como
# "o branco/o preto/os negros/White"; em português de xadrez são "as brancas/as pretas".
_SIDE_ARTICLES = {
    "o": "as", "os": "as", "a": "as", "ao": "às", "aos": "às", "à": "às", "do": "das", "dos": "das",
    "da": "das", "no": "nas", "nos": "nas", "na": "nas", "pelo": "pelas", "pelos": "pelas", "pela": "pelas",
    "de": "das", "por": "pelas", "as": "as", "às": "às", "das": "das", "nas": "nas", "pelas": "pelas",
}
_SUBJECT_ARTICLES = {"o", "os", "a", "as", ""}
_SIDE_WORDS = {"branco": "brancas", "brancos": "brancas", "white": "brancas", "brancas": "brancas", "pretas": "pretas",
               "preto": "pretas", "pretos": "pretas", "negro": "pretas", "negros": "pretas", "black": "pretas"}
_SIDE = re.compile(
    r"(?<![\w-])(?:(?P<art>os|o|aos|ao|dos|do|nos|no|pelos|pelo|por|as|às|das|nas|pelas|a|à|da|na|pela|de)\s+)?"
    r"(?P<side>brancos?|pretos?|negros?|brancas|pretas|White|Black)(?![\w-])"
    r"(?P<tail>(?:\s+(?:não|já|também|ainda|agora|então|só|apenas|logo|sempre|nunca|se|lhe|"
    r"normalmente|geralmente|provavelmente|realmente|simplesmente|imediatamente)(?!\w))*)"
    r"(?:\s+(?P<verb>\w+))?",
    re.IGNORECASE,
)


_INFINITIVE_CONTEXT = re.compile(r"(?<!\w)(se|quando|para|caso|sem|até|assim que|depois de|antes de)\s*$", re.IGNORECASE)
# "o problema para as brancas é que…": depois de preposição o lado não é o sujeito do verbo.
_PREPOSITION_BEFORE = re.compile(r"(?<!\w)(para|contra|com|sem|entre|sobre)\s*$", re.IGNORECASE)
_NOT_VERBS = {"lugar", "par", "mar", "bar", "ar", "mulher", "colher", "melhor", "pior", "maior", "menor", "qualquer"}


def fix_sides(text: str, glossary: dict | None = None) -> str:
    """Troca o lado pelo plural feminino e concorda o verbo que vem logo depois."""
    glossary = glossary or load_glossary()
    verbs = glossary.get("verbos_plural", {})

    def sub(m: re.Match) -> str:
        article, side, word = m.group("art") or "", m.group("side"), m.group("side").lower()
        english = word in ("white", "black")
        if not article and not english:
            return m.group(0)  # "peão branco", "casas pretas": adjetivo, não o lado
        if word in ("brancas", "pretas") and article.lower() not in ("as", "às", "das", "nas", "pelas"):
            return m.group(0)  # "a dama e as torres pretas" etc.: só o lado com artigo feminino plural
        if article.lower() in ("a", "à", "da", "na", "pela", "de") and not english:
            return m.group(0)  # "a branca", "de branco": outro sentido
        new_article = _SIDE_ARTICLES[article.lower()] if article else "as"
        if article:
            new_article = _keep_case(article, new_article)
        elif not text[: m.start()].rstrip() or text[: m.start()].rstrip()[-1] in ".!?:":
            new_article = "As"  # "White" sozinho só vira maiúscula no começo da frase
        result = new_article + " " + _SIDE_WORDS[word] + m.group("tail")
        verb = m.group("verb")
        if verb:
            plural = verbs.get(verb.lower()) if article.lower() in _SUBJECT_ARTICLES else None
            if plural and _PREPOSITION_BEFORE.search(text[: m.start()]):
                plural = None
            if plural and verb.lower() == "é" and re.match(r"\s+que(?!\w)", text[m.end():]):
                plural = None  # "as brancas é que têm chances": ênfase, o "é" não concorda
            already_plural = word in ("brancas", "pretas")  # "para as brancas se puder": já estava em português
            if (not plural and not already_plural and article.lower() in _SUBJECT_ARTICLES
                    and _INFINITIVE_CONTEXT.search(text[: m.start()])):
                # "Se o preto trocar" → "Se as pretas trocarem"; "para o branco definir" → "definirem"
                if re.fullmatch(r"[\wÀ-ú]+[aei]r", verb, re.IGNORECASE) and verb.lower() not in _NOT_VERBS:
                    plural = verb.lower() + "em"
            result += " " + (_keep_case(verb, plural) if plural else verb)
        return result

    return _SIDE.sub(sub, text)


def convert_notation(text: str, source: str | None, glossary: dict | None = None) -> str:
    """Converte as letras das peças da notação original para a brasileira (Nf3 → Cf3)."""
    glossary = glossary or load_glossary()
    mapping = glossary.get("notacao", {}).get(source or "")
    if not mapping or mapping == {k: k for k in mapping}:
        return text
    letters = "".join(re.escape(k) for k in mapping)
    piece = re.compile(rf"(?<![\w-])([{letters}])([a-h]?[1-8]?[x:]?[a-h][1-8])(?:(=?)([{letters}]))?([+#]?)(?![\w])")
    promotion = re.compile(rf"(?<![\w-])((?:[a-h][x:])?[a-h][18])(=?)([{letters}])([+#]?)(?![\w])")

    def piece_sub(m: re.Match) -> str:
        promo = f"{m.group(3)}{mapping[m.group(4)]}" if m.group(4) else ""
        return f"{mapping[m.group(1)]}{m.group(2)}{promo}{m.group(5)}"

    text = piece.sub(piece_sub, text)
    return promotion.sub(lambda m: f"{m.group(1)}{m.group(2)}{mapping[m.group(3)]}{m.group(4)}", text)


_UPPER_MOVE = re.compile(r"(?<![\w-])([A-Z])([A-H]?[1-8]?)([X:])?([A-H][1-8])([+#]?)(?![\w])")


def lower_moves(text: str, source: str | None, glossary: dict | None = None) -> str:
    """'NF3' → 'Nf3', 'CXD4' → 'cxd4': o tradutor local às vezes escreve o lance em maiúsculas.

    A primeira letra só continua maiúscula se for uma peça na notação do idioma
    original; senão é a coluna de um lance de peão (em inglês, CXD4 é cxd4).
    """
    glossary = glossary or load_glossary()
    pieces = set(glossary.get("notacao", {}).get(source or "", {}))
    if not pieces:
        return text

    def sub(m: re.Match) -> str:
        first = m.group(1) if m.group(1) in pieces else m.group(1).lower()
        if first.islower() and first not in "abcdefgh":
            return m.group(0)
        return first + m.group(2).lower() + (m.group(3) or "").lower() + m.group(4).lower() + m.group(5)
    return _UPPER_MOVE.sub(sub, text)


_UPPER_SQUARE = re.compile(r"(?<![\w-])([A-H])([1-8])(?![\w])")
_FILE_WORD = re.compile(r"(?<!\w)(?:(o|no|do|pelo|ao|um|num)\s+)?(arquivo)[\s-]+([a-hA-H])(?!\w)", re.IGNORECASE)
# "leva A casa d3": artigo com maiúscula no meio da frase (vindo de regras "O quadrado" → "A casa").
_MIDDLE_CAPITAL = re.compile(r"(?<=[\w,;] )(A|As|O|Os|Na|Nas|No|Nos|Da|Das|Do|Dos) (?=(?:casas?|colunas?|alas?|fileiras?|diagona(?:l|is))\b)")
_FEMININE = {"o": "a", "no": "na", "do": "da", "pelo": "pela", "ao": "à", "um": "uma", "num": "numa",
             "este": "esta", "esse": "essa", "aquele": "aquela", "deste": "desta", "desse": "dessa",
             "neste": "nesta", "nesse": "nessa"}
# "o e2 quadrado" (ordem do inglês "the e2 square") → "a casa e2". Uma letra solta grudada
# antes da casa ("dc5", o WhisperX ouvindo "the c5") é descartada.
_SQUARE_AFTER = re.compile(
    r"(?<!\w)(?:(o|no|do|pelo|ao|um|num|este|esse|aquele|deste|desse|neste|nesse)\s+)?"
    r"[a-h]?([a-h][1-8])\s+quadrado(?!\w)",
    re.IGNORECASE,
)
# "a casa de d4" (espanhol "la casilla de d4") → "a casa d4".
_SQUARE_OF = re.compile(r"(?<!\w)(casas?)\s+de\s+([a-h][1-8])(?!\w)", re.IGNORECASE)


def fix_squares_and_files(text: str) -> str:
    """'E4' → 'e4' (o tradutor local capitaliza casas), 'o arquivo c' → 'a coluna c'
    e 'o e2 quadrado' → 'a casa e2'."""
    text = _MIDDLE_CAPITAL.sub(lambda m: m.group(1).lower() + " ", text)
    def file_sub(m: re.Match) -> str:
        article = m.group(1)
        prefix = _keep_case(article, _FEMININE[article.lower()]) + " " if article else ""
        noun = "coluna" if article else _keep_case(m.group(2), "coluna")
        return f"{prefix}{noun} {m.group(3).lower()}"

    def square_sub(m: re.Match) -> str:
        article = m.group(1)
        prefix = _keep_case(article, _FEMININE[article.lower()]) if article else "a"
        return f"{prefix} casa {m.group(2)}"

    text = _UPPER_SQUARE.sub(lambda m: m.group(1).lower() + m.group(2), text)
    text = _SQUARE_AFTER.sub(square_sub, text)
    text = _SQUARE_OF.sub(lambda m: f"{m.group(1)} {m.group(2)}", text)
    return _FILE_WORD.sub(file_sub, text)


# Peças em espanhol que o WhisperX/NLLB deformam: "alfilxf4", "alfilg4", "alfile 2" (alfil e2),
# "alfilo", "alfila", "alfinha", "damaxd4".
_PIECE_WORDS = {"alfil": "B", "dama": "D", "torre": "T", "cavalo": "C", "caballo": "C", "rei": "R", "rey": "R", "bispo": "B"}
_GLUED_MOVE = re.compile(r"(?<![\w-])(alfil|dama|torre|cavalo|caballo|rei|rey|bispo)(x?[a-h]?[1-8]?x?[a-h][1-8])(?![\w])", re.IGNORECASE)
_ALFIL_E = re.compile(r"(?<![\w-])alfile\s?([1-8])(?![\w])", re.IGNORECASE)
_ALFIL_WORD = re.compile(r"(?<![\w])(?:a-)?alfi(?:l|lo|le|la|lha|nha|lho)(e?s)?(?![\w])", re.IGNORECASE)


# Sobras do inglês que o NLLB deixa: "H-pawn" → "peão h", "King f7" → "rei f7", aspas em volta
# de uma palavra só ("Rouck"), e "rank" traduzido como "fila"/"grau" → "fileira".
_EN_PAWN = re.compile(r"(?<![\w-])([a-hA-H])-pawn(s?)(?![\w-])")
_EN_PIECE_SQUARE = re.compile(r"(?<![\w-])(King|Queen|Rook|Rouck|Tower|Bishop|Knight)\s+(x?[a-h][1-8])(?![\w])", re.IGNORECASE)
_EN_PIECE_PT = {"king": "rei", "queen": "dama", "rook": "torre", "rouck": "torre", "tower": "torre", "bishop": "bispo", "knight": "cavalo"}
_QUOTED_WORD = re.compile(r"[\"“”]([^\"“”\s]{1,20})[\"“”]")
_ORDINALS = "primeir|segund|terceir|quart|quint|sext|sétim|oitav"
_RANK_WORD = re.compile(
    rf"(?<!\w)(?:(o|no|do|ao|pelo|a|na|da|à|pela)\s+)?({_ORDINALS})[oa]\s+(?:grau|fila|categoria|classe)(?!\w)",
    re.IGNORECASE,
)
# "o Xeque", "jogar Rei f7": nome de peça/lance com maiúscula no meio da frase.
# "Índia do Rei", "Gambito da Dama", "Peão da Dama": nome de abertura mantém a maiúscula.
_OPENING_BEFORE = re.compile(r"(?:Índia|Indiana|Gambito|Peão|Ataque|Defesa|Abertura)\s+d[oa]\s*$")
_MIDDLE_PIECE = re.compile(r"(?<=[a-záéíóúâêôãõç,;] )(Xeques?|Torres?|Reis?|Damas?|Bispos?|Cavalos?|Peão|Peões|Roque)(?!\w)")
_RANK_ARTICLE = {"o": "a", "no": "na", "do": "da", "ao": "à", "pelo": "pela", "a": "a", "na": "na", "da": "da", "à": "à", "pela": "pela"}


def fix_english_leftovers(text: str) -> str:
    text = _QUOTED_WORD.sub(r"\1", text)
    text = _EN_PAWN.sub(lambda m: f"peão{'s' if m.group(2) else ''} {m.group(1).lower()}".replace("peãos", "peões"), text)
    text = _EN_PIECE_SQUARE.sub(lambda m: _keep_case(m.group(1), _EN_PIECE_PT[m.group(1).lower()]) + " " + m.group(2), text)

    def rank(m: re.Match) -> str:
        article = m.group(1)
        prefix = _keep_case(article, _RANK_ARTICLE[article.lower()]) + " " if article else ""
        ordinal = m.group(2) + "a"
        if not article:
            ordinal = _keep_case(m.group(2), ordinal)
        return f"{prefix}{ordinal} fileira"
    return _RANK_WORD.sub(rank, text)


# "sétima posição" → "sétima fileira": o NLLB traduz "rank" como "posição". Da terceira em diante
# é sempre fileira; "primeira/segunda posição" fica, pois costuma ser o exemplo mostrado.
_RANK_POSITION = re.compile(r"(?<!\w)(terceir|quart|quint|sext|sétim|oitav)(a)\s+posição(?!\w)", re.IGNORECASE)

# Português de Portugal que o NLLB produz: "está a ganhar" → "está ganhando".
_PT_PT_GERUND = re.compile(
    r"(?<!\w)(est(?:á|ão|ou|ás|amos|ava|avam|ive|eve|iveram|ar|eja|ejam|ará|ariam?)|"
    r"fic(?:a|am|o|ou|aram|ar|ava|avam)|continu(?:a|am|o|ou|ar|ava|avam)|and(?:a|am|o|ava|avam))"
    r"\s+a\s+([a-zà-ú]+(?:ar|er|ir)|pôr)(?!\w)",
    re.IGNORECASE,
)
_SHORT_VERBS = {"ser": "sendo", "ter": "tendo", "ver": "vendo", "dar": "dando", "ler": "lendo", "ir": "indo", "pôr": "pondo"}
_NOT_VERBS = {"par", "mar", "lugar", "bar", "lar", "militar", "familiar", "particular", "similar",
              "regular", "popular", "auxiliar", "colher", "mulher", "talher", "qualquer", "elixir"}


def fix_european_portuguese(text: str) -> str:
    """'sétima posição' → 'sétima fileira' e 'está a ganhar' → 'está ganhando'."""
    text = _RANK_POSITION.sub(lambda m: f"{m.group(1)}{m.group(2)} fileira", text)

    def gerund(m: re.Match) -> str:
        word = m.group(2)
        if word.lower() in _SHORT_VERBS:
            return f"{m.group(1)} {_SHORT_VERBS[word.lower()]}"
        if word.lower() in _NOT_VERBS or len(word) < 4:
            return m.group(0)
        return f"{m.group(1)} {word[:-2]}{word[-2]}ndo"
    return _PT_PT_GERUND.sub(gerund, text)


def fix_spanish_pieces(text: str) -> str:
    text = _GLUED_MOVE.sub(lambda m: _PIECE_WORDS[m.group(1).lower()] + m.group(2), text)
    text = _ALFIL_E.sub(lambda m: f"Be{m.group(1)}", text)
    return _ALFIL_WORD.sub(lambda m: _keep_case(m.group(0).lstrip("a-"), "bispos" if m.group(1) else "bispo"), text)


def postprocess_cues(cues: list[Cue], source: str | None, glossary: dict | None = None) -> list[Cue]:
    """Aplica notação brasileira e correções de terminologia às falas traduzidas."""
    glossary = glossary or load_glossary()

    def one(text: str) -> str:
        text = fix_spanish_pieces(fix_english_leftovers(text))
        text = fix_squares_and_files(convert_notation(lower_moves(text, source, glossary), source, glossary))
        text = apply_corrections(fix_sides(fix_european_portuguese(text), glossary), glossary)
        # As correções podem criar "casa de d4" (caixa de d4 → casa de d4): arruma de novo.
        text = _SQUARE_OF.sub(lambda m: f"{m.group(1)} {m.group(2)}", text)
        return _MIDDLE_PIECE.sub(lambda m: m.group(1) if _OPENING_BEFORE.search(text[: m.start()]) else m.group(1).lower(), text)

    return [Cue(c.start, c.end, one(c.text)) for c in cues]


def _square(square: str) -> str:
    return f"{_LETTERS[square[0]]} {_NUMBERS[square[1]]}"


def _disambiguation(value: str) -> str:
    return " ".join(_LETTERS.get(ch) or _NUMBERS[ch] for ch in value)


def speakable(text: str) -> str:
    """Reescreve a notação para a voz: 'Cxf3+' → 'cavalo toma éfe três xeque'.

    Só é usado no texto enviado à voz; a legenda continua com a notação normal.
    """
    def castle(m: re.Match) -> str:
        return ("roque grande" if m.group(2) else "roque pequeno") + _SUFFIX[m.group(3)]

    def piece(m: re.Match) -> str:
        words = [_PT_PIECES[m.group(1)]]
        if m.group(2):
            words.append(_disambiguation(m.group(2)))
        if m.group(3):
            words.append("toma")
        words.append(_square(m.group(4)))
        if m.group(5):
            words.append(f"promove a {_PT_PIECES[m.group(5)]}")
        return " ".join(words) + _SUFFIX[m.group(6)]

    def pawn(m: re.Match) -> str:
        if m.group(2):
            words = [_LETTERS[m.group(1)], "toma", _square(m.group(3))]
        else:
            words = [_square(m.group(1) + m.group(4))]
        if m.group(5):
            words.append(f"promove a {_PT_PIECES[m.group(5)]}")
        return " ".join(words) + _SUFFIX[m.group(6)]

    text = _LONG_MOVE.sub(" para ", text)
    text = _FILE_LETTER.sub(lambda m: f"{m.group(1)} {_LETTERS[m.group(2).lower()]}", text)
    text = _CASTLE.sub(castle, text)
    text = _PIECE_MOVE.sub(piece, text)
    return _PAWN_MOVE.sub(pawn, text)
