"""Autonomous semantic IT tender classifier & title/summary refiner with SQLite cache.

Architecture ("Deterministic Backbone, Narrow LLM Judgment"):
1. Hard Fact Lock: Never modifies `source_url`, `deadline_date`, `published_date`,
   `estimated_value`, `currency`, `country`, or `external_id`.
2. Stage A (Tier-0 Deterministic Precision Gate & Title Cleaner — $0, <5ms):
   - Vetoes non-IT CPV/UNSPSC notices that only matched e-procurement footer boilerplate
     (e.g., grass-cutting, washrooms, play areas, fishing vessels, diving, janitorial, duffle bags).
   - Strips redundant TED `<Country> – <CPV label> – ` title prefixes and update-note boilerplate.
3. Stage B (`content_hash` SQLite Cache in `tender_refinements`):
   - Ensures each tender version is classified by an LLM at most once across daily runs.
4. Stage C (Multi-Provider $0 LLM Router — batches of 15 unseen notices):
   - Primary: GitHub Models (`https://models.github.ai/inference/chat/completions`,
     enabled in GitHub Actions via `permissions: models: read` + `GITHUB_TOKEN`).
   - Fallback 1: Cloudflare Workers AI (`@cf/meta/llama-3.3-70b-instruct-fp8-fast`
     via `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN`).
   - Fallback 2: Custom OpenAI-compatible endpoint (`LLM_API_URL` + `LLM_API_KEY` + `LLM_MODEL`).
   - Graceful Degradation: Falls back cleanly to Stage A deterministic refinement when offline/unconfigured.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import sqlite3
import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from sniper.connectors import TenderNotice

ALLOWED_CATEGORIES: frozenset[str] = frozenset({
    "ai-ml",
    "software-dev",
    "web-mobile-ux",
    "cloud-infra",
    "managed-it",
    "networking-telecom",
    "crm-erp",
    "data-analytics",
    "cybersecurity",
    "gis-iot",
    "hardware-infra",
    "it-consulting",
})

# CPV / UNSPSC prefixes that positively indicate IT, software, cloud, hardware, telecom, or data contracts.
IT_TAXONOMY_PREFIXES = ("72", "48", "302", "324", "325", "642", "4320", "4321", "4322", "4323", "8111", "8116", "D3", "N70", "5415")

# Strong title-level IT deliverable terms required to override a non-IT primary CPV/UNSPSC or non-IT buyer domain
# (e.g., "Fleet software for waste services" or "Tablets and Wi-Fi for hospital clinic" -> KEEP).
STRONG_TITLE_IT_RE = re.compile(
    r"\b(?:software|cloud|saas|cyber\s*security|cybersecurity|artificial\s+intelligence|machine\s+learning|"
    r"llm|generative\s+ai|data\s+platform|data\s+analytics|data\s+management|data\s+warehouse|crm|erp|sap|servicenow|"
    r"microsoft\s+365|office\s+365|dynamics\s+365|ict|it\s+managed|managed\s+it|it\s+services|it\s+support|it\s+modernization|"
    r"service\s+desk|help\s*desk|digital\s+twin|digital\s+registry|web\s*site|web\s+development|web\s+presence|mobile\s+app|"
    r"content\s+management|cms|information\s+system|database|sd-wan|wi-?fi|voip|unified\s+communications|contact\s+cent(?:re|er)|"
    r"network\s+(?:upgrade|infrastructure)|firewall|server\s+infrastructure|storage\s+servers?|laptops?|workstations?|tablets?|"
    r"identity\s+access|iam|siem|mdr|mxdr|gis|geospatial|scada|telemetry|edrms|case\s+management|ehr|electronic\s+health\s+record|"
    r"programmer\s+analyst|software\s+architect|ux\s+design|audio[- ]?visual|control\s+room|software\s+licen[cs]\w*)\b",
    re.IGNORECASE,
)

# Physical construction / cleaning / facilities / commodities in title where the deliverable itself is non-IT
# even if the buyer is an IT ministry or data centre (e.g., "Concrete pad construction for data centre" -> VETO).
PHYSICAL_DELIVERABLE_VETO_RE = re.compile(
    r"\b(?:cleaning\s+services|janitorial\s+services|grass\s+verges|washroom\s+services|play\s+area\s+refurbishment|"
    r"fishing\s+vessels|diving\s+services|flatbed\s+trailer|duffle\s+bags|road\s+gravel|dust\s+control|"
    r"vehicle\s+bodywork|ear\s+plug|furniture\s+for\s+workspaces|defibrillation\s+equipment|dressings\b|"
    r"toner\s+cartridges|waste\s+collection\s+services|water\s+main\b|tissue\s+processors|"
    r"outside\s+plant\s+construction|sanitary\s+upgrades|warden\s+building\s+reno|concrete\s+pad\s+construction|"
    r"roof\s+replacement|plumbing\s+works|catering\s+services|addEventListener|document\.addEvent)\b",
    re.IGNORECASE,
)
NON_IT_TITLE_VETO_RE = PHYSICAL_DELIVERABLE_VETO_RE

# Strips e-tendering submission footer noise before checking IT signals.
PORTAL_BOILERPLATE_RE = re.compile(
    r"(?:submit|submitted|access|register|download)\s+(?:bids?|tenders?|proposals?|documents?)\s+(?:via|through|on)\s+(?:our|the)?\s*(?:online|digital|cloud|electronic|e-?tendering)\s+(?:portal|platform|system)",
    re.IGNORECASE,
)

# Strips redundant TED "<Country> – <CPV description> – <Actual Title>" prefixes.
TED_PREFIX_RE = re.compile(
    r"^[A-Z][A-Za-z\s,()]{1,140}\s+[–—-]\s+[^–—-]{4,110}\s+[–—-]\s+(.{6,})$"
)

# Non-English characters that never appear in English or Irish proper nouns (Irish uses acute áéíóúÁÉÍÓÚ only).
NON_ENGLISH_CHARS_RE = re.compile(
    r"[äöüßÄÖÜåøæÅØÆčďěňřšťůžýČĎĚŇŘŠŤŮŽÝąćęłńśźżĄĆĘŁŃŚŹŻėįųūĖĮŲŪőűŐŰ"
    r"ăâîșțĂÂÎȘȚñÑ¿¡œŒçÇàèìòùÀÈÌÒÙêôûÊÔÛëïÿËÏŸãõÃÕ\u0370-\u03ff\u0400-\u04ff]"
)

NON_ENGLISH_WORDS_RE = re.compile(
    r"\b("
    r"aanbesteding|overeenkomst|levering|oplossing|oplossingen|beheer|onderhoud|doorontwikkeling|ondersteuning|"
    r"aankoop|implementatie|integratie|optimalisatie|gemeente|gemeenten|voor|inzake|uitwisselen|bestanden|veilig|"
    r"bedrijfs|bedrijfsvoerings|bedienings|communicatie|licenties|applicatie|toegangscontrole|plansoftware|"
    r"omgevingsplan|domein|sociaal|bezwaarbehandelsysteem|dienstverlening|parkeervergunningen|administratie|"
    r"contractbeheer|vernieuwen|zelfscan|onderzoeken|gedreven|accountantscontrole|telefonie|mobiele|optionele|"
    r"diensten|bouwen|grondzakenbeheersysteem|roosteren|collaboratieve|"
    r"beschaffung|beschaffungen|rahmenvertrag|bereitstellung|ausschreibung|ausschreibungsplattform|wartung|"
    r"wartungsvertrages|betrieb|betriebsunterstutzung|weiterentwicklung|einfuhrung|implementierung|losung|"
    r"dienstleistungen|dienstplanungstools|unterstutzung|erbringung|lizenzen|schulung|finanzsoftware|"
    r"quantensichere|verwaltungs|verschlusssache|arbeitsplatze|integrierte|integrierten|"
    r"verlangerung|konzeption|entwicklung|ubergabe|kundenportal|kundenportals|beratung|modernisierung|"
    r"netzwerk|netz|akademie|gebaudeleittechnik|lieferung|assistenzplattform|lizenzbeschaffung|marktzugang|neugestaltung|"
    r"forderabwicklung|bandbreitenanbindung|vertrieb|fachapplikationen|kryptographiebasierte|stationsplattform|"
    r"telefonvermittlung|erweiterung|fortfuhrung|sowie|einer|eines|einem|uber|fur|und|zur|zum|inklusive|"
    r"fourniture|prestations|marches|accord-cadre|logiciel|logiciels|h[eé]bergement|renouvellement|impartition|"
    r"t[eé]l[eé]phonie|cellulaire|recensement|s[eé]curit[eé]|syst[eè]mes|[eé]quipements|informatiques|informatique|"
    r"d[eé]veloppement|nouvelle|plateforme|utilisateurs|passerelle|r[eé]alisation|"
    r"conception\s+de|solutions?\s+d['\u2019]affaires|acquisition\s+de|acquisition\s+d['\u2019]|"
    r"solution\s+de|solution\s+d['\u2019]|service\s+d['\u2019]|licence\s+de|licences\s+vmware|"
    r"mise\s+en\s+place|mise\s+en\s+oeuvre|et\s+assistance|l['\u2019]outil|"
    r"dans\s+le|pour\s+le|pour\s+la|pour\s+les|des\s+licences|appels\s+[aà]\s+projets|"
    r"upphandling|upphandlingar|systemstod|stodsystem|beslutsstodsystem|verksamhetssystem|verksamhet|"
    r"avtalsforvaltning|kundrelationshantering|handlaggning|projektledningssystem|fastighetsutveckling|"
    r"boknings|bokningssystem|kassasystem|finansiell|planering|styrning|underhallssystem|ekonomisystem|"
    r"handelssystem|kommun|kommunkoncern|serverinfrastruktur|styrsystem|plattform|lonesystem|konsult|tal-till-text|"
    r"och|inom|nytt|nya|udbud|genudbud|udvikling|vedligeholdelse|datahjemtagning|forsyning|"
    r"dostawa|zakup|wdrozenie|oprogramowania|rozbudowa|posiadanego|systemu|zarzadzania|aktualizacji|"
    r"dynamicky|nakupni|nakup|dodavky|zajisteni|odbornych|vyber|porizeni|implementace|integrovany|rizeni|vybaveni|technickeho|"
    r"hankinta|kayttopalveluiden|perustietotekniikkapalveluiden|asiakkuudenhallinta|yllapidon|"
    r"contratacion|acuerdo|homologacion|proveedores|servicios|nube|suministro|plataforma|aplicacion|sistema|"
    r"affidamento|fornitura|forniture|bando|istituzione|dinamico|acquisizione|concessione|gestione|"
    r"automatizavimo|paslaugos|licencijos|projektavimas|irengimas|aptarnavimas|"
    r"rendszer|rendszereinek|feldolgozasa|sisteme|electronice|pasageri"
    r")\b",
    re.IGNORECASE,
)

DUTCH_CONJUNCTION_RE = re.compile(r"\b[A-Za-z]{3,}\s+en\s+[A-Za-z]{3,}\b")


def is_non_english_notice(title: str, summary: str = "") -> tuple[bool, str]:
    """Return (True, reason) when title or summary is written in a non-English language."""
    raw_t = (title or "").strip()
    mt = TED_PREFIX_RE.match(raw_t)
    core_t = mt.group(1).strip() if mt else raw_t
    raw_s = (summary or "").strip()
    ms = TED_PREFIX_RE.match(raw_s)
    core_s = ms.group(1).strip() if ms else raw_s
    probe = f"{core_t} {core_s[:180]}"
    ch = NON_ENGLISH_CHARS_RE.search(probe)
    if ch:
        return True, f"non_english_char:{ch.group(0)}"
    w = NON_ENGLISH_WORDS_RE.search(probe)
    if w:
        return True, f"non_english_word:{w.group(0).lower()}"
    if DUTCH_CONJUNCTION_RE.search(core_t):
        return True, "non_english_nl_en"
    return False, ""

# Strips noisy procurement portal update preambles at the start of summaries.
SUMMARY_UPDATE_NOTE_RE = re.compile(
    r"^NOTE:\s*This\s+notice\s+was\s+updated\s+on\s+[^(\n]{5,90}?for\s+the\s+following\s+reason:\s*[^(\n]{3,90}?(?:\(|:\s+)",
    re.IGNORECASE,
)

SYSTEM_PROMPT = (
    "You are an expert B2B IT, software, cloud, networking, hardware, data, cybersecurity, and AI public-procurement editor. "
    "Evaluate WHAT IS BEING DELIVERED (not who the buyer is) and return ONLY valid JSON with key 'items' mapping to a list of objects:\n"
    "  {\"id\": \"<input id>\", \"is_genuine_it\": true|false, \"clean_title\": \"<concise human title>\", "
    "\"clean_summary\": \"<1-2 factual plain-English sentences on what is being procured>\", "
    "\"categories\": [\"<1-3 slugs from: software-dev, web-mobile-ux, cloud-infra, managed-it, networking-telecom, cybersecurity, data-analytics, ai-ml, crm-erp, gis-iot, hardware-infra, it-consulting>\"], "
    "\"reason\": \"<short reason if false>\"}\n"
    "Deliverable-vs-Buyer Rules (CRITICAL):\n"
    "1. KEEP (is_genuine_it=true) whenever the DELIVERABLE is software, web/CMS/UX, cloud, managed IT, licensing, networking/telecom, "
    "cybersecurity, data/BI, AI/ML, CRM/ERP/sector SaaS, GIS/IoT/SCADA, IT hardware/AV, or IT consulting — EVEN IF the buyer is a "
    "hospital, waste authority, police force, utility, or facilities department (e.g., 'Fleet software for waste services' -> true; "
    "'Tablets and Wi-Fi for medical clinic' -> true).\n"
    "2. DROP (is_genuine_it=false) whenever the DELIVERABLE is physical construction, cleaning/janitorial, catering, vehicles, medical consumables, "
    "furniture, or clothing — EVEN IF the buyer is an IT ministry or data centre, or the footer mentions submitting bids via an online/cloud portal "
    "(e.g., 'Cleaning services for Ministry of IT' -> false; 'Concrete pad construction for data centre' -> false).\n"
    "3. Never invent budgets, dates, or buyers. Keep clean_title factual, Title Case or sentence case (fix ALL-CAPS), "
    "and strip leading country/CPV boilerplate. No marketing fluff, no em dashes, no exclamation marks."
)


@dataclass(slots=True)
class RefinerStats:
    input_count: int
    kept_count: int
    vetoed_deterministic: int
    vetoed_llm: int
    cache_hits: int
    llm_classified: int
    provider_used: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_count": self.input_count,
            "kept_count": self.kept_count,
            "vetoed_deterministic": self.vetoed_deterministic,
            "vetoed_llm": self.vetoed_llm,
            "cache_hits": self.cache_hits,
            "llm_classified": self.llm_classified,
            "provider_used": self.provider_used,
        }


def compute_raw_hash(notice: TenderNotice) -> str:
    payload = f"{notice.source}|{notice.external_id}|{notice.title}|{notice.summary[:400]}|{','.join(notice.cpv_codes or [])}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def deterministic_clean_title(title: str) -> str:
    cleaned = re.sub(r"\s+", " ", (title or "")).strip()
    m = TED_PREFIX_RE.match(cleaned)
    if m and len(m.group(1).strip()) >= 8:
        cleaned = m.group(1).strip()
    # Convert screaming ALL-CAPS titles into readable title case while keeping common acronyms.
    letters = [ch for ch in cleaned if ch.isalpha()]
    if len(letters) >= 8 and all(ch.isupper() for ch in letters):
        cleaned = cleaned.title()
        for acr in ("It", "Ict", "Ai", "Crm", "Erp", "Saas", "Api", "Aws", "Uk", "Eu", "Rfp", "Rfi", "Rft", "Sd-Wan", "Mdr"):
            cleaned = re.sub(rf"\b{acr}\b", acr.upper(), cleaned)
    return cleaned


def deterministic_clean_summary(summary: str, clean_title: str) -> str:
    cleaned = re.sub(r"\s+", " ", (summary or "")).strip()
    stripped = SUMMARY_UPDATE_NOTE_RE.sub("", cleaned).strip()
    if len(stripped) >= 12:
        cleaned = stripped
    cleaned = PORTAL_BOILERPLATE_RE.sub("", cleaned).strip()
    return cleaned or clean_title


def is_deterministic_non_it(notice: TenderNotice) -> tuple[bool, str]:
    """Return (True, reason) when a notice's deliverable is provably non-IT noise.

    Evaluates WHAT IS BEING DELIVERED, not who the buyer is:
    - 'Fleet software for waste services' -> KEEP (IT deliverable in non-IT sector)
    - 'Cleaning services for Ministry of IT' -> VETO (physical deliverable for IT buyer)
    """
    title = (notice.title or "").strip()
    if not title or len(title) < 4:
        return True, "empty_title"

    non_en, non_en_reason = is_non_english_notice(title, notice.summary or "")
    if non_en:
        return True, non_en_reason

    has_strong_it_deliverable = bool(STRONG_TITLE_IT_RE.search(title))

    # Veto explicit physical deliverables unless the title clearly names an IT deliverable
    # (e.g., "Fleet software for waste services" is kept; "Concrete pad construction for data centre" is vetoed).
    if PHYSICAL_DELIVERABLE_VETO_RE.search(title) and not has_strong_it_deliverable:
        return True, "non_it_title_veto"

    codes = [str(c).strip().upper() for c in (notice.cpv_codes or []) if str(c).strip()]
    if codes:
        has_any_it_code = any(c.startswith(IT_TAXONOMY_PREFIXES) for c in codes)
        if not has_any_it_code and not has_strong_it_deliverable:
            return True, f"non_it_taxonomy:{codes[0]}"

    return False, ""


def _init_cache_table(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tender_refinements (
            raw_hash TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            external_id TEXT NOT NULL,
            is_genuine_it INTEGER NOT NULL,
            clean_title TEXT NOT NULL,
            clean_summary TEXT NOT NULL,
            categories_json TEXT NOT NULL,
            provider TEXT NOT NULL,
            reason TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    text = (raw_text or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        obj = json.loads(text[start : end + 1])
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def _call_github_models(prompt_json: str, timeout: int = 25) -> tuple[dict[str, Any] | None, str]:
    token = (os.environ.get("GITHUB_MODELS_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
    if not token:
        return None, ""
    model = os.environ.get("GITHUB_MODELS_MODEL", "openai/gpt-4o-mini").strip()
    url = os.environ.get("GITHUB_MODELS_URL", "https://models.github.ai/inference/chat/completions").strip()
    req = urllib.request.Request(
        url,
        data=json.dumps(
            {
                "model": model,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt_json},
                ],
                "response_format": {"type": "json_object"},
                "temperature": 0.0,
            }
        ).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "SluxiaLabs-Refiner/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    data = _extract_json_object(raw)
    if not data or "choices" not in data:
        return None, ""
    content = (((data.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
    parsed = _extract_json_object(content)
    return (parsed, f"github_models:{model}") if parsed else (None, "")


def _call_cloudflare_workers_ai(prompt_json: str, timeout: int = 25) -> tuple[dict[str, Any] | None, str]:
    account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    api_token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not account_id or not api_token:
        return None, ""
    model = os.environ.get("CLOUDFLARE_AI_MODEL", "@cf/meta/llama-3.3-70b-instruct-fp8-fast").strip()
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
    req = urllib.request.Request(
        url,
        data=json.dumps(
            {
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt_json},
                ],
                "temperature": 0.0,
            }
        ).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    outer = _extract_json_object(raw)
    if not outer or not outer.get("success"):
        return None, ""
    res_obj = outer.get("result") or {}
    content = res_obj.get("response") if isinstance(res_obj.get("response"), str) else json.dumps(res_obj.get("response") or "")
    parsed = _extract_json_object(content)
    return (parsed, f"cloudflare_ai:{model}") if parsed else (None, "")


def _call_custom_openai_compatible(prompt_json: str, timeout: int = 25) -> tuple[dict[str, Any] | None, str]:
    api_url = os.environ.get("LLM_API_URL", "").strip()
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not api_url or not api_key:
        return None, ""
    model = os.environ.get("LLM_MODEL", "gemini-2.5-flash").strip()
    req = urllib.request.Request(
        api_url,
        data=json.dumps(
            {
                "model": model,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt_json},
                ],
                "response_format": {"type": "json_object"},
                "temperature": 0.0,
            }
        ).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    data = _extract_json_object(raw)
    if not data or "choices" not in data:
        return None, ""
    content = (((data.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
    parsed = _extract_json_object(content)
    return (parsed, f"custom_llm:{model}") if parsed else (None, "")


def call_llm_router(
    batch_items: list[dict[str, Any]],
    *,
    providers: tuple[Callable[[str, int], tuple[dict[str, Any] | None, str]], ...] = (
        _call_github_models,
        _call_cloudflare_workers_ai,
        _call_custom_openai_compatible,
    ),
    timeout: int = 25,
) -> tuple[dict[str, dict[str, Any]], str]:
    """Try configured $0 LLM providers in order; return ({id -> verdict_dict}, provider_name)."""
    prompt_json = json.dumps({"candidates": batch_items}, ensure_ascii=False)
    for fn in providers:
        try:
            parsed, provider_name = fn(prompt_json, timeout)
        except Exception:  # noqa: BLE001
            continue
        if not parsed or not isinstance(parsed.get("items"), list):
            continue
        out: dict[str, dict[str, Any]] = {}
        for entry in parsed["items"]:
            if isinstance(entry, dict) and entry.get("id"):
                out[str(entry["id"])] = entry
        if out:
            return out, provider_name
    return {}, "deterministic_only"


def refine_notices(
    notices: list[TenderNotice],
    *,
    db_path: Path,
    batch_size: int = 15,
    max_llm_batches: int = 25,
    llm_caller: Callable[[list[dict[str, Any]]], tuple[dict[str, dict[str, Any]], str]] | None = None,
) -> tuple[list[TenderNotice], RefinerStats]:
    """Filter out non-IT false positives and refine titles/summaries/categories with SQLite cache."""
    conn = _init_cache_table(db_path)
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    caller = llm_caller or (lambda items: call_llm_router(items))

    kept: list[TenderNotice] = []
    unseen: list[tuple[str, TenderNotice]] = []
    vetoed_det = 0
    vetoed_llm = 0
    cache_hits = 0
    llm_classified = 0
    provider_used = "deterministic_only"

    try:
        for notice in notices:
            is_bad, _ = is_deterministic_non_it(notice)
            if is_bad:
                vetoed_det += 1
                continue

            cleaned_title = deterministic_clean_title(notice.title)
            cleaned_summary = deterministic_clean_summary(notice.summary, cleaned_title)
            pre_cleaned = replace(notice, title=cleaned_title, summary=cleaned_summary)
            r_hash = compute_raw_hash(pre_cleaned)

            cached = conn.execute(
                "SELECT is_genuine_it, clean_title, clean_summary, categories_json, provider FROM tender_refinements WHERE raw_hash = ?",
                (r_hash,),
            ).fetchone()
            if cached is not None:
                cache_hits += 1
                if cached["provider"] != "deterministic_only":
                    provider_used = cached["provider"]
                if not cached["is_genuine_it"]:
                    vetoed_llm += 1
                    continue
                cats = [c for c in json.loads(cached["categories_json"] or "[]") if c in ALLOWED_CATEGORIES]
                kept.append(
                    replace(
                        pre_cleaned,
                        title=cached["clean_title"] or pre_cleaned.title,
                        summary=cached["clean_summary"] or pre_cleaned.summary,
                        categories_override=cats or None,
                    )
                )
                continue

            unseen.append((r_hash, pre_cleaned))

        # Process unseen notices in bounded batches through the LLM router.
        batches_run = 0
        llm_available = True
        for i in range(0, len(unseen), max(batch_size, 1)):
            chunk = unseen[i : i + max(batch_size, 1)]
            verdicts: dict[str, dict[str, Any]] = {}
            batch_provider = "deterministic_only"

            if llm_available and batches_run < max_llm_batches:
                payload_items = [
                    {
                        "id": r_hash,
                        "title": n.title,
                        "buyer": n.buyer_name,
                        "codes": (n.cpv_codes or [])[:4],
                        "summary": (n.summary or "")[:360],
                    }
                    for r_hash, n in chunk
                ]
                verdicts, batch_provider = caller(payload_items)
                batches_run += 1
                if batch_provider == "deterministic_only":
                    # Stop trying remaining batches in this run if no LLM provider is configured/reachable.
                    llm_available = False
                else:
                    provider_used = batch_provider

            for r_hash, n in chunk:
                v = verdicts.get(r_hash)
                if v is None:
                    # Graceful fallback: keep Stage-A deterministically cleaned notice without caching as LLM-verified.
                    kept.append(n)
                    continue

                llm_classified += 1
                is_it = bool(v.get("is_genuine_it", True))
                c_title = deterministic_clean_title(str(v.get("clean_title") or n.title))[:240] or n.title
                c_summary = deterministic_clean_summary(str(v.get("clean_summary") or n.summary), c_title)[:1200]
                raw_cats = v.get("categories") if isinstance(v.get("categories"), list) else []
                valid_cats = [str(c).strip() for c in raw_cats if str(c).strip() in ALLOWED_CATEGORIES]
                reason = str(v.get("reason") or "")[:200]

                conn.execute(
                    """
                    INSERT OR REPLACE INTO tender_refinements (
                        raw_hash, source, external_id, is_genuine_it, clean_title,
                        clean_summary, categories_json, provider, reason, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r_hash,
                        n.source,
                        n.external_id,
                        1 if is_it else 0,
                        c_title,
                        c_summary,
                        json.dumps(valid_cats),
                        batch_provider,
                        reason,
                        now_iso,
                    ),
                )

                if not is_it:
                    vetoed_llm += 1
                    continue

                kept.append(
                    replace(
                        n,
                        title=c_title,
                        summary=c_summary,
                        categories_override=valid_cats or None,
                    )
                )

        conn.commit()
    finally:
        conn.close()

    stats = RefinerStats(
        input_count=len(notices),
        kept_count=len(kept),
        vetoed_deterministic=vetoed_det,
        vetoed_llm=vetoed_llm,
        cache_hits=cache_hits,
        llm_classified=llm_classified,
        provider_used=provider_used,
    )
    return kept, stats
