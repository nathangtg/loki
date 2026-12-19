from __future__ import annotations

import logging
import re
import threading
from src.knowledge.vector_store import embed_query, embed_documents
from src.runtime_policy import strict_offline

LOGGER = logging.getLogger(__name__)

_compressor = None
_compressor_lock = threading.Lock()
_compressor_failed = False


def _get_compressor():
    global _compressor, _compressor_failed
    if _compressor is not None or _compressor_failed:
        return _compressor

    with _compressor_lock:
        if _compressor is not None or _compressor_failed:
            return _compressor
        try:
            from llmlingua import PromptCompressor

            _compressor = PromptCompressor(
                model_name="microsoft/llmlingua-2-xlm-roberta-large-meetingbank",
                use_llmlingua2=True,
            )
            LOGGER.info("prompt_utils: llmlingua-2 compressor loaded")
        except Exception as exc:
            LOGGER.warning("prompt_utils: llmlingua unavailable, compression disabled: %s", exc)
            _compressor_failed = True
    return _compressor


def compress_page_text(text: str, ratio: float = 0.5, min_chars: int = 400) -> str:
    if strict_offline() or len(text) < min_chars:
        return text

    compressor = _get_compressor()
    if compressor is None:
        return text

    try:
        result = compressor.compress_prompt(text, rate=ratio)
        compressed = result.get("compressed_prompt", "") if isinstance(result, dict) else str(result)
        if compressed.strip():
            LOGGER.debug(
                "prompt_utils: compressed page_text %d → %d chars", len(text), len(compressed)
            )
            return compressed
    except Exception as exc:
        LOGGER.debug("prompt_utils: compression failed, using original text: %s", exc)
    return text


_STOPWORDS = frozenset(
    {
        "the", "a", "an", "to", "in", "on", "of", "for", "and", "or", "with", "into",
        "click", "press", "tap", "select", "open", "type", "enter", "fill", "write",
        "button", "field", "input", "link", "section", "page", "app", "application",
    }
)
_TYPING_INTENT_RE = re.compile(r"\b(type|enter|fill|write|input|search|login|log\s+in)\b", re.I)
_CLICK_INTENT_RE = re.compile(r"\b(click|press|tap|select|open|choose|submit)\b", re.I)
_NON_SPECULATIVE_CLICK_RE = re.compile(r"\b(navigate|scroll|read_page|read\s+the|open\s+the\s+app)\b", re.I)
_INPUT_ROLES = frozenset({"textfield", "textarea", "combobox", "input", "searchfield"})
_ACTION_ROLES = frozenset({"button", "link", "a", "menuitem", "tab", "toolbarbutton", "popUpbutton", "checkbox", "radiobutton"})


def _tokenize_grounding(text: str) -> list[str]:
    return [
        tok
        for tok in re.findall(r"[a-z0-9+#._-]+", (text or "").lower())
        if tok and tok not in _STOPWORDS
    ]


def compute_lexical_role_scores(
    elements: list[str],
    current_step: str,
    goal: str,
) -> tuple[list[float], bool]:
    step_tokens = set(_tokenize_grounding(current_step))
    goal_tokens = set(_tokenize_grounding(goal)) - step_tokens
    wants_input = bool(_TYPING_INTENT_RE.search(current_step or ""))
    wants_click = bool(_CLICK_INTENT_RE.search(current_step or "")) and not wants_input

    scores: list[float] = []
    has_exact_hit = False

    for line in elements:
        disp = _element_display_text(line).lower()
        el_tokens = set(_tokenize_grounding(disp))
        role_m = re.search(r"<([a-z0-9_:-]+)", line.lower())
        role_tag = (role_m.group(1).split(":")[0] if role_m else "").strip()

        score = 0.0
        if step_tokens:
            overlap = len(step_tokens & el_tokens) / len(step_tokens)
            score += 0.65 * overlap
            step_phrase = " ".join(_tokenize_grounding(current_step))
            if step_phrase and step_phrase in disp:
                score += 0.25
                if overlap >= 1.0:
                    has_exact_hit = True
        if goal_tokens and el_tokens:
            score += 0.15 * (len(goal_tokens & el_tokens) / len(goal_tokens))

        if wants_input and role_tag in _INPUT_ROLES:
            score += 0.20
        elif wants_click and role_tag in _ACTION_ROLES:
            score += 0.15
        if "[static]" in line:
            score -= 0.20

        scores.append(max(0.0, score))

    return scores, has_exact_hit


def propose_speculative_click(
    elements_str: str,
    current_step: str,
    goal: str,
    failed_targets: set[str] | None = None,
    min_score: float = 0.85,
    min_margin: float = 0.25,
) -> dict[str, str] | None:
    """Propose a 0-LLM-call click action when a unique interactive element matches with high margin."""
    step = (current_step or "").strip()
    if not step or not elements_str.strip():
        return None
    if _TYPING_INTENT_RE.search(step) or _NON_SPECULATIVE_CLICK_RE.search(step):
        return None
    if not _CLICK_INTENT_RE.search(step):
        return None

    interactable = [
        ln.strip()
        for ln in elements_str.splitlines()
        if ln.strip() and "[static]" not in ln
    ]
    if not interactable:
        return None

    scores, has_exact_hit = compute_lexical_role_scores(interactable, step, goal)
    if not has_exact_hit or not scores:
        return None

    ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    top_idx = ranked[0]
    top_score = scores[top_idx]
    second_score = scores[ranked[1]] if len(ranked) > 1 else 0.0
    if top_score < min_score or (len(ranked) > 1 and (top_score - second_score) < min_margin):
        return None

    m = re.match(r"^\[(\d+)\]", interactable[top_idx])
    if not m:
        return None
    target_tok = f"[{m.group(1)}]"
    failed = failed_targets or set()
    if target_tok in failed or m.group(1) in failed:
        return None
    return {"action": "click", "target": target_tok}


def rank_elements(
    elements: list[str],
    current_step: str,
    goal: str,
    top_k: int = 10,
    use_fast_gate: bool = True,
) -> list[str]:
    if len(elements) <= top_k:
        return elements

    query_text = f"{current_step} {goal}".strip()
    if not query_text:
        return elements[:top_k]

    lex_scores, has_exact_hit = compute_lexical_role_scores(elements, current_step, goal)
    if strict_offline() or (use_fast_gate and has_exact_hit):
        ranked_lex = sorted(range(len(elements)), key=lambda i: lex_scores[i], reverse=True)
        return [elements[i] for i in ranked_lex[:top_k]]

    try:
        import numpy as np

        query_vec = np.asarray(embed_query(query_text), dtype=np.float32)
        query_norm = float(np.linalg.norm(query_vec)) or 1.0

        el_texts = [_element_display_text(el) for el in elements]
        el_vecs = np.asarray(embed_documents(el_texts), dtype=np.float32)
        el_norms = np.linalg.norm(el_vecs, axis=1)
        el_norms = np.where(el_norms == 0, 1.0, el_norms)

        sims = (el_vecs @ query_vec) / (el_norms * query_norm)
        n = len(elements)
        dense_order = np.argsort(sims)[::-1]
        lex_order = np.argsort(np.asarray(lex_scores, dtype=np.float32))[::-1]

        rrf_scores = np.zeros(n, dtype=np.float32)
        rrf_k = 10.0
        for rank_idx, el_idx in enumerate(dense_order):
            rrf_scores[int(el_idx)] += 0.65 / (rrf_k + rank_idx + 1.0)
        for rank_idx, el_idx in enumerate(lex_order):
            if lex_scores[int(el_idx)] > 0:
                rrf_scores[int(el_idx)] += 0.35 / (rrf_k + rank_idx + 1.0)

        top_indices = np.argsort(rrf_scores)[::-1][:top_k]
        return [elements[int(idx)] for idx in top_indices]
    except Exception as exc:
        LOGGER.debug("rank_elements: embedding failed, falling back to lexical rank: %s", exc)
        ranked_lex = sorted(range(len(elements)), key=lambda i: lex_scores[i], reverse=True)
        return [elements[i] for i in ranked_lex[:top_k]]


def narrow_elements_iterative(
    elements: list[str],
    current_step: str,
    goal: str,
    top_k: int = 10,
    group_size: int = 15,
    use_fast_gate: bool = True,
) -> list[str]:
    del group_size  # Kept for signature compatibility; flat ranking uses per-element _DOC_VEC_CACHE + RRF.
    return rank_elements(elements, current_step, goal, top_k=top_k, use_fast_gate=use_fast_gate)


def _element_display_text(line: str) -> str:
    text = re.sub(r"^\[\d+\]\s*(\[static\]\s*)?", "", line)
    text = re.sub(r"^<[^>]+>\s*", "", text)
    return text.strip() or line


def compress_elements(elements: list[str]) -> list[str]:
    out = []
    for line in elements:
        m = re.match(r"^(\[\d+\](?:\s*\[static\])?)\s*<(\w+)([^>]*)>\s*(.*)$", line)
        if not m:
            out.append(line)
            continue
        prefix, tag, attrs, trailing = m.groups()

        type_m = re.search(r"type=['\"]?([\w-]+)['\"]?", attrs)
        etype = type_m.group(1) if type_m else ""

        label = trailing.strip()
        if not label or label == "(no text)":
            for attr_name in ("placeholder", "aria-label", "value", "name"):
                am = re.search(rf"{attr_name}=['\"]?([^'\">]+)['\"]?", attrs)
                if am:
                    label = am.group(1)
                    break

        tag_repr = f"{tag}:{etype}" if etype else tag
        label_repr = f' "{label[:60]}"' if label else ""
        out.append(f"{prefix} {tag_repr}{label_repr}")
    return out
