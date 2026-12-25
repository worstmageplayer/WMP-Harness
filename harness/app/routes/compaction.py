from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import database as db
from .. import activity, history, runs
from ..context_compactor import (
    analyze_conversation_threads,
    assemble_summary_markdown,
    compute_context_usage,
    generate_compaction_preview,
    normalize_fidelity_level,
)
from ..llm_client import tokenize_texts
from ..tools import get_enabled_tool_schemas
from .common import AttachmentItem, conv_or_404, patient, refuse_while_comparing

router = APIRouter()


class PromptReq(BaseModel):
    system_prompt: str | None = None
    enabled_tools: list[str] = Field(default_factory=list)


class ContextUsageReq(PromptReq):
    draft_text: str = ""
    draft_attachments: list[AttachmentItem] = Field(default_factory=list)


class CompactAnalyzeReq(ContextUsageReq):
    custom_instructions: str = ""


class CompactThreadSelection(BaseModel):
    id: str
    title: str
    gist: str = ""
    turn_indices: list[int] = Field(default_factory=list)
    level: str = "standard"
    source_tokens: int | None = None


class CompactPreviewReq(PromptReq):
    threads: list[CompactThreadSelection] = Field(default_factory=list)
    answers: dict[str, str] = Field(default_factory=dict)
    questions: list[dict[str, Any]] = Field(default_factory=list)
    custom_instructions: str = ""


class CompactSectionInput(BaseModel):
    id: str = ""
    title: str
    level: str = "standard"
    content: str = ""


class CompactApplyReq(PromptReq):
    sections: list[CompactSectionInput] = Field(default_factory=list)
    discarded: list[dict[str, Any]] = Field(default_factory=list)
    covered_message_ids: list[str] | None = None
    summary_markdown: str | None = None
    tokens_before: int | None = None


async def _usage(
    conv: dict[str, Any],
    req: PromptReq,
    draft_text: str = "",
    draft_attachments: list[AttachmentItem] | None = None,
) -> dict[str, Any]:
    return await compute_context_usage(
        conv,
        system_prompt=req.system_prompt,
        tool_schemas=get_enabled_tool_schemas(req.enabled_tools),
        draft_text=draft_text,
        draft_attachments=[a.model_dump() for a in draft_attachments or []],
    )


@router.post("/api/conversations/{conv_id}/context")
async def api_conversation_context(conv_id: str, req: ContextUsageReq | None = None):
    conv = await conv_or_404(conv_id)

    req = req or ContextUsageReq()
    return await _usage(conv, req, req.draft_text, req.draft_attachments)


@router.post("/api/conversations/{conv_id}/compact/analyze")
async def api_compact_analyze(conv_id: str, req: CompactAnalyzeReq | None = None):
    refuse_while_comparing()
    conv = await conv_or_404(conv_id)

    req = req or CompactAnalyzeReq()

    async def work() -> dict[str, Any]:
        with activity.running_compact():
            usage = await _usage(conv, req, req.draft_text, req.draft_attachments)
            analysis = await analyze_conversation_threads(
                usage,
                custom_instructions=req.custom_instructions,
                conv=conv,
            )
        return {**analysis, "context": usage}

    return await patient(work())


@router.post("/api/conversations/{conv_id}/compact/preview")
async def api_compact_preview(conv_id: str, req: CompactPreviewReq):
    refuse_while_comparing()
    conv = await conv_or_404(conv_id)

    async def work() -> dict[str, Any]:
        with activity.running_compact():
            usage = await _usage(conv, req)
            preview = await generate_compaction_preview(
                usage,
                [t.model_dump() for t in req.threads],
                answers=req.answers,
                questions=req.questions,
                custom_instructions=req.custom_instructions,
                conv=conv,
            )
        return {**preview, "context": usage}

    return await patient(work())


def _covered_ids(conv: dict[str, Any], asked: list[str] | None) -> list[str]:
    messages = conv.get("messages", [])
    if asked is not None:
        known = {m["id"] for m in messages if m.get("id")}
        return [mid for mid in asked if mid in known]
    already = set((conv.get("active_compaction") or {}).get("covered_message_ids") or [])
    return [
        m["id"]
        for m in messages
        if m.get("role") in ("user", "assistant") and m.get("id") and m["id"] not in already
    ]


def _kept_sections(sections: list[CompactSectionInput]) -> list[dict[str, Any]]:
    kept = []
    for number, section in enumerate(sections, start=1):
        level = normalize_fidelity_level(section.level, "standard")
        content = (section.content or "").strip()
        if level == "discard" or not content:
            continue
        kept.append(
            {
                "id": (section.id or f"s{number}").strip(),
                "title": (section.title or f"Section {number}").strip(),
                "level": level,
                "content": content,
            }
        )
    return kept


@router.post("/api/conversations/{conv_id}/compact/apply")
async def api_compact_apply(conv_id: str, req: CompactApplyReq | None = None):
    conv = await conv_or_404(conv_id)
    if runs.get(conv_id):
        raise HTTPException(status_code=409, detail="Wait for the reply to finish first")

    req = req or CompactApplyReq()
    sections = _kept_sections(req.sections)
    summary = assemble_summary_markdown(sections) if req.sections else (req.summary_markdown or "").strip()

    tokens_before = req.tokens_before
    if tokens_before is None:
        turns = (await _usage(conv, req)).get("active_turns") or []
        tokens_before = sum(int(t.get("tokens") or 0) for t in turns)

    memory_text = history.format_compacted_memory_system_text(summary)
    (*section_tokens, memory_tokens), exact = await tokenize_texts([*(s["content"] for s in sections), memory_text])
    for section, tokens in zip(sections, section_tokens):
        section["tokens"] = tokens

    compaction = await db.save_compaction(
        conv_id,
        summary_markdown=summary,
        sections=sections,
        discarded=req.discarded,
        covered_message_ids=_covered_ids(conv, req.covered_message_ids),
        tokens_before=int(tokens_before),
        tokens_after=int(memory_tokens) if summary else 0,
    )
    conv = await db.get_conversation(conv_id)
    return {
        "ok": True,
        "compaction": compaction,
        "conversation": conv,
        "context": await _usage(conv, req),
        "exact": exact,
    }


@router.post("/api/conversations/{conv_id}/compact/undo")
async def api_compact_undo(conv_id: str, req: ContextUsageReq | None = None):
    await conv_or_404(conv_id)

    req = req or ContextUsageReq()
    restored = await db.undo_active_compaction(conv_id)
    updated_conv = await db.get_conversation(conv_id)
    usage = await _usage(updated_conv, req, req.draft_text, req.draft_attachments)
    return {
        "ok": True,
        "active_compaction": restored,
        "conversation": updated_conv,
        "context": usage,
    }
