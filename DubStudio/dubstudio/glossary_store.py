"""Leitura e gravação do glossário de xadrez pela interface.

Grava no mesmo formato compacto que é editado à mão (um termo por linha) e de
forma atômica, para que uma dublagem em andamento nunca leia o arquivo pela metade.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from .chess_terms import GLOSSARY_PATH, IMPORTED_NAME
from .settings import write_atomic

SECTIONS = ("_como_usar", "termos", "correcoes_automaticas", "verbos_plural",
            "importadas_desativadas", "notacao", "dica_transcricao")
TOOL_PATH = Path(__file__).resolve().parent.parent / "ferramentas" / "extrair_substituicoes.py"


def load_raw(path: Path | None = None) -> dict:
    """O glossário principal como está no arquivo, sem juntar o importado."""
    path = path or GLOSSARY_PATH
    return json.loads(path.read_text(encoding="utf-8"))


def load_imported(path: Path | None = None) -> dict:
    imported = (path or GLOSSARY_PATH).with_name(IMPORTED_NAME)
    if not imported.exists():
        return {"verbos_plural": {}, "correcoes_importadas": {}}
    data = json.loads(imported.read_text(encoding="utf-8"))
    return {"verbos_plural": data.get("verbos_plural", {}), "correcoes_importadas": data.get("correcoes_importadas", {})}


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _inline(obj: dict) -> str:
    return "{" + ", ".join(f"{_dump(k)}: {_dump(v)}" for k, v in obj.items()) + "}"


def format_glossary(glossary: dict) -> str:
    """JSON no formato do arquivo original: listas e mapas com um item por linha."""
    blocks = []
    order = [k for k in SECTIONS if k in glossary] + [k for k in glossary if k not in SECTIONS]
    for key in order:
        value = glossary[key]
        if isinstance(value, list):
            items = [f"    {_inline(v) if isinstance(v, dict) else _dump(v)}" for v in value]
            body = "[\n" + ",\n".join(items) + "\n  ]" if items else "[]"
        elif isinstance(value, dict):
            items = [f"    {_dump(k)}: {_inline(v) if isinstance(v, dict) else _dump(v)}" for k, v in value.items()]
            body = "{\n" + ",\n".join(items) + "\n  }" if items else "{}"
        else:
            body = _dump(value)
        blocks.append(f"  {_dump(key)}: {body}")
    return "{\n" + ",\n".join(blocks) + "\n}\n"


def clean_glossary(glossary: dict) -> dict:
    """Remove linhas vazias e espaços sobrando antes de gravar."""
    out = dict(glossary)
    terms = []
    for term in glossary.get("termos", []):
        pt = str(term.get("pt", "")).strip()
        if not pt:
            continue
        item = {"pt": pt}
        for key in ("en", "es", "nunca"):
            words = [w.strip() for w in term.get(key, []) if str(w).strip()]
            if words:
                item[key] = words
        if str(term.get("nota", "")).strip():
            item["nota"] = str(term["nota"]).strip()
        terms.append(item)
    out["termos"] = terms
    for key in ("correcoes_automaticas", "verbos_plural", "dica_transcricao"):
        if key in glossary:
            out[key] = {str(k).strip(): str(v).strip() for k, v in glossary[key].items() if str(k).strip() and str(v).strip()}
    if "importadas_desativadas" in glossary:
        out["importadas_desativadas"] = sorted({str(k).strip() for k in glossary["importadas_desativadas"] if str(k).strip()})
    return out


def save_glossary(glossary: dict, path: Path | None = None) -> None:
    text = format_glossary(clean_glossary(glossary))
    json.loads(text)  # nunca grava um arquivo que o programa não conseguiria ler
    write_atomic(path or GLOSSARY_PATH, text)


DICT_SECTIONS = ("correcoes_automaticas", "verbos_plural", "dica_transcricao")


def merge_edits(base: dict, edited: dict, disk: dict) -> dict:
    """Junta o que a janela mudou (base → edited) com o arquivo como está agora no disco.

    Assim, salvar o editor não apaga correções acrescentadas por fora enquanto ele
    estava aberto (correção rápida, outra janela, edição do JSON à mão).
    """
    result = dict(disk)
    for key in set(base) | set(edited) | set(disk):
        before, after = base.get(key), edited.get(key)
        if before == after:
            continue
        if key in DICT_SECTIONS and isinstance(before or {}, dict) and isinstance(after or {}, dict):
            before, after = before or {}, after or {}
            section = dict(disk.get(key) or {})
            for word in before.keys() - after.keys():
                section.pop(word, None)
            for word, value in after.items():
                if before.get(word) != value:
                    section[word] = value
            result[key] = section
        elif key in edited:
            result[key] = after
        else:
            result.pop(key, None)
    return result


def merged(glossary: dict, imported: dict) -> dict:
    """Glossário como o tradutor o usa: principal + importado, principal vencendo."""
    result = dict(glossary)
    disabled = {k.lower() for k in glossary.get("importadas_desativadas", [])}
    result["correcoes_importadas"] = {
        k: v for k, v in imported.get("correcoes_importadas", {}).items() if k.lower() not in disabled
    }
    result["verbos_plural"] = {**imported.get("verbos_plural", {}), **glossary.get("verbos_plural", {})}
    return result


def add_correction(wrong: str, right: str, path: Path | None = None) -> None:
    """Acrescenta (ou atualiza) uma correção automática direto no arquivo."""
    wrong, right = wrong.strip(), right.strip()
    if not wrong or not right:
        raise ValueError("Preencha a palavra errada e a correta.")
    glossary = load_raw(path)
    glossary.setdefault("correcoes_automaticas", {})[wrong] = right
    save_glossary(glossary, path)


def run_import() -> str:
    """Roda ferramentas/extrair_substituicoes.py e devolve o resumo que ele imprime."""
    import contextlib
    import io

    spec = importlib.util.spec_from_file_location("extrair_substituicoes", TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        try:
            module.main()
        except SystemExit as exc:
            raise RuntimeError(str(exc)) from exc
    return output.getvalue().strip()
