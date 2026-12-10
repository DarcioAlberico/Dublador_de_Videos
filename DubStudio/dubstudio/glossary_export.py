"""Glossário do DubStudio num CSV que o PGN Tradutor Pro importa.

O PGN Tradutor Pro (Glossário → Importar CSV) lê as colunas

    original, replacement, type, priority, lang

com três tipos de regra: ``automatic`` (aplicada sozinha na tradução),
``suggestion`` (oferecida no editor, aplicada a pedido) e ``cleanup``. ``lang``
é o escopo: ``pt`` vale para qualquer tradução para português; ``en>pt`` só
para traduções do inglês para o português.

O casamento lá é o mesmo daqui: palavra inteira, regra em minúsculas casa sem
diferenciar maiúsculas e a maiúscula do texto encontrado passa para a troca. Por
isso as chaves saem em minúsculas, como o DubStudio já as trata.

Grupos exportados:

- ``correcoes``: correcoes_automaticas (errado → certo, já em português) → ``automatic``, ``pt``;
- ``termos``: as formas do idioma original de cada termo (queen → dama) →
  ``suggestion``, ``en>pt``/``es>pt``... — servem para achar palavra que ficou sem traduzir;
- ``proibidas``: as formas "nunca" de cada termo (rainha → dama) → ``suggestion``, ``pt``;
  sugestão, e não automática, porque "nunca" é orientação ao Gemini e nem sempre
  vale fora do contexto (por isso não estão nas correções automáticas);
- ``importadas``: correcoes_importadas, que vieram do Substituicoes.txt do próprio
  PGN Tradutor Pro → ``automatic``, ``pt`` (desmarcado por padrão);
- ``concordancia``: verbos_plural como "pretas joga" → "pretas jogam" → ``automatic``, ``pt``.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

GLOSSARY_CSV_HEADERS = ["original", "replacement", "type", "priority", "lang"]

AUTOMATIC = "automatic"
SUGGESTION = "suggestion"

# (chave, rótulo, marcado por padrão)
GROUPS = [
    ("correcoes", "Correções automáticas (errado → certo)", True),
    ("termos", "Termos do idioma original (queen → dama)", True),
    ("proibidas", "Traduções proibidas dos termos (rainha → dama)", True),
    ("importadas", "Correções importadas do Substituicoes.txt", False),
    ("concordancia", "Concordância das brancas/pretas (pretas joga → pretas jogam)", False),
]
DEFAULT_GROUPS = {key for key, _label, default in GROUPS if default}
TERM_META_KEYS = {"pt", "nunca", "nota"}
SIDES = ("brancas", "pretas")


@dataclass(frozen=True)
class GlossaryRule:
    original: str
    replacement: str
    rule_type: str
    priority: int
    scope: str
    group: str

    def row(self) -> list[str]:
        return [self.original, self.replacement, self.rule_type, str(self.priority), self.scope]


def _lowered(fixes: dict[str, str]) -> list[tuple[str, str]]:
    """Chaves em minúsculas, como o DubStudio aplica: entre "o quadrado" e "O quadrado"
    vale a versão minúscula; uma chave só capitalizada perde a maiúscula dos dois lados
    (o PGN Tradutor Pro devolve a maiúscula do texto encontrado)."""
    result: dict[str, str] = {}
    for key, value in fixes.items():
        key, value = str(key).strip(), str(value).strip()
        if not key:
            continue
        low = key.lower()
        if key != low and key[:1].isupper() and value[:1].isupper():
            value = value[:1].lower() + value[1:]
        if low not in result or key == low:
            result[low] = value
    return list(result.items())


def _as_list(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    return [str(v) for v in value or [] if str(v).strip()]


def build_rules(glossary: dict, groups: set[str] | None = None) -> tuple[list[GlossaryRule], int]:
    """Regras na ordem de prioridade dos grupos. Devolve ``(regras, descartadas)``.

    Descartadas são as repetidas (mesma chave, tipo e escopo de um grupo anterior)
    e as inválidas (troca vazia ou igual ao original).
    """
    groups = DEFAULT_GROUPS if groups is None else groups
    rules: list[GlossaryRule] = []
    seen: set[tuple[str, str, str]] = set()
    dropped = 0

    def add(original: str, replacement: str, rule_type: str, scope: str, group: str):
        nonlocal dropped
        original, replacement = original.strip(), replacement.strip()
        key = (original.casefold(), rule_type, scope)
        if not original or not replacement or original == replacement or key in seen:
            dropped += 1
            return
        seen.add(key)
        rules.append(GlossaryRule(original, replacement, rule_type, 0, scope, group))

    if "correcoes" in groups:
        for key, value in _lowered(glossary.get("correcoes_automaticas", {})):
            add(key, value, AUTOMATIC, "pt", "correcoes")
    if "importadas" in groups:
        for key, value in _lowered(glossary.get("correcoes_importadas", {})):
            add(key, value, AUTOMATIC, "pt", "importadas")
    if "concordancia" in groups:
        for singular, plural in sorted(glossary.get("verbos_plural", {}).items()):
            for side in SIDES:
                add(f"{side} {singular.lower()}", f"{side} {plural.lower()}", AUTOMATIC, "pt", "concordancia")
    for term in glossary.get("termos", []):
        target = str(term.get("pt", "")).strip()
        if not target:
            continue
        if "termos" in groups:
            for language, forms in term.items():
                if language in TERM_META_KEYS:
                    continue
                for form in _as_list(forms):
                    if form.casefold() != target.casefold():
                        add(form, target, SUGGESTION, f"{language}>pt", "termos")
        if "proibidas" in groups:
            for form in _as_list(term.get("nunca")):
                add(form, target, SUGGESTION, "pt", "proibidas")
    return rules, dropped


def count_groups(glossary: dict) -> dict[str, int]:
    return {key: len(build_rules(glossary, {key})[0]) for key, _label, _default in GROUPS}


def write_glossary_csv(rules: list[GlossaryRule], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(GLOSSARY_CSV_HEADERS)
        writer.writerows(rule.row() for rule in rules)
    return path
