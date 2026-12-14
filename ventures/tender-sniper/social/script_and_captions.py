"""Generate OpSec-safe voiceover scripts and 4-platform captions for Open IT Tenders."""

from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Any

# Forbidden internal/stack terms per Agents.md OpSec rule
OPSEC_FORBIDDEN_RE = re.compile(
    r"\b(astro|github pages|github\.io|sqlite|python|node\.?js|cloudflare|d1|wrangler|"
    r"mcp|webhook|webhooks|ocds|unifiedtenderv1|uk_fts|uk_cf|eu_ted|au_austender|"
    r"ca_canadabuys|scraper|scrapers|github actions|claude code|cursor|codex|antigravity|"
    r"go/no-go|go-no-go)\b",
    re.IGNORECASE,
)


def _format_budget(tender: dict[str, Any]) -> str:
    payload = tender.get("payload") or tender
    budget = payload.get("budget") or {}
    amount = budget.get("amount") or tender.get("budget_eur")
    currency = budget.get("currency") or ("EUR" if tender.get("budget_eur") else "")
    if not amount:
        return "Undisclosed budget"
    try:
        val = float(amount)
        if val >= 1_000_000:
            return f"{currency} {val / 1_000_000:.1f}M".strip()
        if val >= 1_000:
            return f"{currency} {round(val / 1_000):,}k".strip()
        return f"{currency} {round(val):,}".strip()
    except Exception:
        return "Undisclosed budget"


def _format_deadline(tender: dict[str, Any]) -> str:
    dl = (tender.get("deadline_at") or (tender.get("payload") or {}).get("deadline_at") or "").strip()
    if not dl:
        return "Open deadline"
    return dl[:10]


def _clean_summary(text: str, max_chars: int = 220) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars].rsplit(" ", 1)[0].rstrip(",;:-")
    return f"{cut}..."


def validate_social_copy(bundle: dict[str, Any]) -> dict[str, Any]:
    """Validate OpSec compliance and platform length constraints."""
    script = str(bundle.get("voiceover_script") or "").strip()
    captions = dict(bundle.get("captions") or {})
    for field_name, val in [("voiceover_script", script), *[(f"captions.{k}", str(v)) for k, v in captions.items()]]:
        match = OPSEC_FORBIDDEN_RE.search(val)
        if match:
            raise ValueError(f"OpSec violation in {field_name}: forbidden term '{match.group(0)}'")

    x_cap = str(captions.get("x") or "").strip()
    if len(x_cap) > 280:
        # Trim cleanly at word boundary while preserving URL if present
        captions["x"] = _clean_summary(x_cap, 277)

    return {
        "voiceover_script": script,
        "captions": {
            "linkedin": str(captions.get("linkedin") or "").strip(),
            "instagram": str(captions.get("instagram") or "").strip(),
            "facebook": str(captions.get("facebook") or "").strip(),
            "x": str(captions.get("x") or "").strip(),
        },
    }


def _deterministic_fallback(tender: dict[str, Any]) -> dict[str, Any]:
    payload = tender.get("payload") or tender
    slug = tender.get("slug") or payload.get("slug") or ""
    url = f"https://openittenders.com/tender/{slug}/" if slug else "https://openittenders.com/"
    title = (tender.get("title") or payload.get("title") or "Public Sector IT Opportunity").strip()
    buyer = (tender.get("buyer_name") or (payload.get("buyer") or {}).get("name") or "Public Buyer").strip()
    region = (tender.get("region") or payload.get("region") or "Public Sector").strip()
    budget_str = _format_budget(tender)
    deadline_str = _format_deadline(tender)
    summary = _clean_summary(payload.get("summary") or "", 180)

    voiceover = (
        f"Stop scrolling if your agency builds software or cloud systems. "
        f"{buyer} in {region} just opened a {budget_str} tender: {title}, due {deadline_str}. "
        f"{summary} "
        f"Start your free 3-day trial at Open IT Tenders to get matched public-sector briefs delivered daily."
    )
    voiceover = re.sub(r"\s+", " ", voiceover).strip()

    linkedin = (
        f"{budget_str} {region} Public-Sector IT Opportunity: {title}\n\n"
        f"Buyer: {buyer}\n"
        f"Estimated Value: {budget_str}\n"
        f"Deadline: {deadline_str}\n\n"
        f"{summary}\n\n"
        f"View the full brief & start a 3-day free trial for daily matched tenders: {url}\n\n"
        f"#PublicSectorIT #GovTech #ITTenders #SoftwareAgencies"
    )

    instagram = (
        f"{budget_str} {region} IT tender just dropped: {title} (due {deadline_str}).\n\n"
        f"Buyer: {buyer}. {summary}\n\n"
        f"Get daily matched tender alerts — start your 3-day free trial at openittenders.com (link in bio).\n\n"
        f"#OpenITTenders #GovTech #PublicSectorIT #SoftwareAgency #TechTenders"
    )

    facebook = (
        f"{budget_str} {region} IT Tender: {title}\n"
        f"Buyer: {buyer} | Deadline: {deadline_str}\n\n"
        f"{summary}\n\n"
        f"Read the structured brief and sign up for daily matched alerts (3-day free trial): {url}"
    )

    x_base = f"{budget_str} {region} IT tender: {title[:80]} — {buyer[:40]} (due {deadline_str}). Get daily matched alerts: {url}"
    x = x_base if len(x_base) <= 280 else f"{x_base[:245].rsplit(' ', 1)[0]}... {url}"[:280]

    return validate_social_copy(
        {
            "voiceover_script": voiceover,
            "captions": {
                "linkedin": linkedin,
                "instagram": instagram,
                "facebook": facebook,
                "x": x,
            },
        }
    )


def _call_llm_for_social(tender: dict[str, Any]) -> dict[str, Any] | None:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    api_url = os.environ.get("LLM_API_URL", "").strip() or "https://models.inference.ai.azure.com/chat/completions"
    api_key = os.environ.get("LLM_API_KEY", "").strip() or token
    if not api_key:
        return None

    payload = tender.get("payload") or tender
    slug = tender.get("slug") or payload.get("slug") or ""
    url = f"https://openittenders.com/tender/{slug}/" if slug else "https://openittenders.com/"
    facts = {
        "title": tender.get("title") or payload.get("title"),
        "buyer": tender.get("buyer_name") or (payload.get("buyer") or {}).get("name"),
        "region": tender.get("region") or payload.get("region"),
        "budget": _format_budget(tender),
        "deadline": _format_deadline(tender),
        "summary": _clean_summary(payload.get("summary") or "", 320),
        "url": url,
    }

    prompt = (
        "You are the social media copywriter for Open IT Tenders (openittenders.com).\n"
        "Campaign goal: grab attention in the first 3 seconds and drive software/cloud/AI agencies to sign up for the 3-day free trial.\n"
        "Write a 30-40 second spoken voiceover script (65-90 words, crisp, no emojis, no markdown, strong 3-second hook + signup CTA) "
        "and 4 platform captions (linkedin, instagram, facebook, x) for this tender.\n"
        "STRICT RULES:\n"
        "- NEVER mention tech stack, backend, APIs, scrapers, databases, AI agents, or internal tools.\n"
        "- NEVER give prescriptive Go/No-Go advice; present objective facts so agencies decide.\n"
        "- X caption MUST be <= 280 characters and include the URL.\n"
        "- LinkedIn & Facebook captions must include the URL and a clear signup CTA.\n"
        "Return ONLY valid JSON: {\"voiceover_script\": \"...\", \"captions\": {\"linkedin\": \"...\", \"instagram\": \"...\", \"facebook\": \"...\", \"x\": \"...\"}}.\n\n"
        f"Tender facts:\n{json.dumps(facts)}"
    )

    body = json.dumps(
        {
            "model": os.environ.get("SOCIAL_LLM_MODEL", "gpt-4o-mini"),
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.4,
            "response_format": {"type": "json_object"},
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        api_url,
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        return validate_social_copy(parsed)
    except Exception:
        return None


def generate_social_copy(tender: dict[str, Any]) -> dict[str, Any]:
    """Generate validated voiceover script + 4-platform captions (LLM with deterministic fallback)."""
    llm_result = _call_llm_for_social(tender)
    if llm_result:
        return llm_result
    return _deterministic_fallback(tender)
