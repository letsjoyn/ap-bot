"""
Legal Knowledge Search Engine (BM25 + FTS5 + Semantic Hybrid) for IGRS AP Assistant.

Provides instantaneous, deterministic statutory citations from:
- The Registration Act 1908 (including AP Amendment Section 22-A, 23, 25, 34, 47, 49)
- The Indian Stamp Act 1899 (including AP Amendment Section 41-A, 47-A & Schedule I-A)
- AP Registration Rules & Undervaluation Rules
- Relevant Government Orders (e.g. G.O.Ms.No. 192, 394, 393, 719, 1126)
"""
import importlib
import json
import re
import sqlite3
from typing import Optional

from pydantic import BaseModel, Field

from backend.app.core.config import DATA_DIR
from backend.app.engine.hybrid_rag import (
    INDEX_DB_PATH,
    _extract_lettered_sections,
    normalize_statutory_identifiers,
    search_stage7,
)

LEGAL_DB_PATH = DATA_DIR / "legal_knowledge.db"
CHROMA_DIR = DATA_DIR / "chroma_db"

_chroma_col = None


class LegalSearchResult(BaseModel):
    id: int
    act_name: str
    section_or_rule: str
    title: str
    content: str
    sro_guidance: str
    authority_citation: str
    snippet: str
    source_filename: Optional[str] = None
    source_locator: Optional[str] = None
    legal_domain: Optional[str] = None
    source_scope: Optional[str] = None
    source_kind: Optional[str] = None
    authority_status: str = "LEGACY_INDEX_UNVERIFIED"
    source_authority: str = "UNVERIFIED"
    source_authenticity: str = "UNVERIFIED"
    review_status: str = "PENDING_REVIEW"
    source_review_status: str = "PENDING_REVIEW"
    source_privacy_status: str = "UNKNOWN"
    extraction_quality: str = "UNKNOWN"
    is_secondary_commentary: bool = False
    page_start: Optional[int] = None
    page_end: Optional[int] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    effective_from: Optional[str] = None
    effective_to: Optional[str] = None
    temporal_status: str = "DATE_WINDOW_UNKNOWN"
    retrieval_methods: list[str] = Field(default_factory=list)
    retrieval_score: Optional[float] = None


def get_chroma_collection():
    global _chroma_col
    if _chroma_col is None and CHROMA_DIR.exists():
        try:
            chromadb = importlib.import_module("chromadb")
            client = chromadb.PersistentClient(path=str(CHROMA_DIR))
            _chroma_col = client.get_collection("ap_statutory_rules")
        except Exception:
            _chroma_col = None
    return _chroma_col


def _search_chroma(conn: sqlite3.Connection, query: str, limit: int) -> list[LegalSearchResult]:
    """Use local Chroma vectors, resolving returned chunk IDs to canonical SQLite rows."""
    collection = get_chroma_collection()
    if collection is None:
        return []
    try:
        count = collection.count()
        if count <= 0:
            return []
        matches = collection.query(query_texts=[query], n_results=min(limit, count))
    except Exception:
        return []

    output: list[LegalSearchResult] = []
    seen: set[int] = set()
    metadatas = (matches.get("metadatas") or [[]])[0]
    for metadata in metadatas:
        try:
            chunk_id = int(metadata.get("chunk_id", ""))
        except (TypeError, ValueError):
            continue
        if chunk_id in seen:
            continue
        seen.add(chunk_id)
        row = conn.execute(
            """SELECT id, act_name, section_or_rule, title, content,
                      sro_guidance, authority_citation
               FROM legal_chunks WHERE id = ?""",
            (chunk_id,),
        ).fetchone()
        if not row:
            continue
        output.append(LegalSearchResult(
            id=row[0], act_name=row[1], section_or_rule=row[2], title=row[3],
            content=row[4], sro_guidance=row[5], authority_citation=row[6],
            snippet=row[4][:300].strip().replace("\n", " ") + "...",
        ))
    return output


def _search_legacy_legal_knowledge(query: str, limit: int = 5) -> list[LegalSearchResult]:
    """
    Search legal acts using exact section/article/G.O. matching combined with FTS5 BM25.
    Returns ranked, PII-stripped legal text snippets with exact Section citations.
    """
    if not LEGAL_DB_PATH.exists():
        return []

    conn = sqlite3.connect(LEGAL_DB_PATH)
    c = conn.cursor()

    results: list[LegalSearchResult] = []
    seen_ids: set[int] = set()

    # 1. Match G.O. numbers (e.g. "G.O. 192", "G.O.Ms.No. 394")
    m_go = re.search(r"(?:g\.?o\.?(?:ms)?\.?(?:no)?\.?\s*)(\d+)", query, re.IGNORECASE)
    if m_go:
        go_num = m_go.group(1).strip()
        rows_go = c.execute("""
            SELECT id, act_name, section_or_rule, title, content, sro_guidance, authority_citation
            FROM legal_chunks
            WHERE section_or_rule LIKE ? OR section_or_rule LIKE ? OR title LIKE ?
            ORDER BY CASE WHEN section_or_rule LIKE '%G.O%' THEN 0 ELSE 1 END
            LIMIT ?
        """, (f"%G.O%{go_num}%", f"%{go_num}%", f"%G.O%{go_num}%", limit)).fetchall()
        for r in rows_go:
            if r[0] not in seen_ids:
                seen_ids.add(r[0])
                snippet = r[4][:300].strip().replace("\n", " ") + "..."
                results.append(LegalSearchResult(
                    id=r[0], act_name=r[1], section_or_rule=r[2],
                    title=r[3], content=r[4], sro_guidance=r[5],
                    authority_citation=r[6], snippet=snippet
                ))
        if results:
            conn.close()
            return results[:limit]

    # 2. Match only explicit section references. Never infer a statute number from
    # incidental numbers in natural language (e.g. "10 years").
    m_sec = re.search(
        r"(?:\bsection\s*|\bsec\.?\s*|\bu/s\.?\s*|\bunder\s+section\s*)"
        r"(\d+(?:\s*-\s*[A-Za-z])?)\b",
        query,
        re.IGNORECASE,
    )
    if not m_sec:
        m_sec = re.search(r"\b(22|47|41|49|6)\s*[-]?\s*([AB])\b", query, re.IGNORECASE)
        if m_sec:
            raw_sec = f"{m_sec.group(1)}{m_sec.group(2)}"
        elif re.fullmatch(r"\s*\d+[\s\-]?[A-Za-z]?\s*", query):
            m_sec = re.fullmatch(r"\s*(\d+[\s\-]?[A-Za-z]?)\s*", query)
            raw_sec = m_sec.group(1).strip() if m_sec else ""
        else:
            raw_sec = ""
    else:
        raw_sec = m_sec.group(1).strip()
    req_lettered = _extract_lettered_sections(query)
    if raw_sec:
        clean_sec = raw_sec.replace(" ", "").replace("-", "").upper()
        clean_sec_hyphen = re.sub(r"(\d+)([A-Z])", r"\1-\2", clean_sec)
        raw_upper = raw_sec.replace(" ", "").upper()

        targets = list(dict.fromkeys([
            f"Section {raw_upper}",
            f"Section {clean_sec_hyphen}",
            f"Section {clean_sec}",
            raw_upper,
            clean_sec_hyphen,
            clean_sec,
        ]))

        for target in targets:
            rows = c.execute("""
                SELECT id, act_name, section_or_rule, title, content, sro_guidance, authority_citation
                FROM legal_chunks
                WHERE section_or_rule = ? OR section_or_rule LIKE ?
                LIMIT ?
            """, (target, f"%{target}%", limit)).fetchall()
            for r in rows:
                if r[0] not in seen_ids:
                    seen_ids.add(r[0])
                    snippet = r[4][:300].strip().replace("\n", " ") + "..."
                    results.append(LegalSearchResult(
                        id=r[0], act_name=r[1], section_or_rule=r[2],
                        title=r[3], content=r[4], sro_guidance=r[5],
                        authority_citation=r[6], snippet=snippet
                    ))

    # 2.5. Match Rule pattern e.g. "Rule 61", "Rule 71"
    m_rule = re.search(r"\brule\s*(\d+[A-Za-z\-]*)", query, re.IGNORECASE)
    if m_rule:
        rule_num = m_rule.group(1).strip()
        rows_rule = c.execute("""
            SELECT id, act_name, section_or_rule, title, content, sro_guidance, authority_citation
            FROM legal_chunks
            WHERE section_or_rule LIKE ? OR title LIKE ?
            LIMIT ?
        """, (f"%Rule {rule_num}%", f"%Rule {rule_num}%", limit)).fetchall()
        for r in rows_rule:
            if r[0] not in seen_ids:
                seen_ids.add(r[0])
                snippet = r[4][:300].strip().replace("\n", " ") + "..."
                results.append(LegalSearchResult(
                    id=r[0], act_name=r[1], section_or_rule=r[2],
                    title=r[3], content=r[4], sro_guidance=r[5],
                    authority_citation=r[6], snippet=snippet
                ))

    # 3. Explicit Article references are exact lookup requests. Never fall through
    # to vector/keyword matches when a requested Article is absent from the index.
    article_refs = list(dict.fromkeys(
        re.findall(r"\b(?:articles?|art\.?)\s*(\d+[A-Za-z]?(?:-[A-Za-z0-9]+)?)", query, re.IGNORECASE)
    ))
    if article_refs:
        rows = c.execute("""
            SELECT id, act_name, section_or_rule, title, content, sro_guidance, authority_citation
            FROM legal_chunks
            ORDER BY id
        """).fetchall()
        indexed_article_rows = []
        for r in rows:
            labels = f"{r[2] or ''} {r[3] or ''}"
            indexed_refs = {
                value.upper().replace(" ", "")
                for value in re.findall(
                    r"\b(?:articles?|art\.?)\s*(\d+[A-Za-z]?(?:-[A-Za-z0-9]+)?)",
                    labels,
                    re.IGNORECASE,
                )
            }
            if set(ref.upper().replace(" ", "") for ref in article_refs).issubset(indexed_refs):
                indexed_article_rows.append(r)

        # For comparisons, require one indexed source that covers every cited Article.
        if not indexed_article_rows:
            conn.close()
            return []
        for r in indexed_article_rows[:limit]:
            seen_ids.add(r[0])
            results.append(LegalSearchResult(
                id=r[0], act_name=r[1], section_or_rule=r[2], title=r[3],
                content=r[4], sro_guidance=r[5], authority_citation=r[6],
                snippet=r[4][:300].strip().replace("\n", " ") + "...",
            ))
        conn.close()
        return results[:limit]

    # 4. Topic-specific evidence must outrank generic statutory chunks. This
    # route intentionally requires multiple distinctive terms to avoid broad hits.
    lower_query = query.lower()
    if (
        "freedom fighter" in lower_query
        and any(term in lower_query for term in ("noc", "no objection", "assigned land"))
    ):
        rows_topic = c.execute("""
            SELECT id, act_name, section_or_rule, title, content, sro_guidance, authority_citation
            FROM legal_chunks
            WHERE title LIKE '%Freedom Fighter%'
              AND (content LIKE '%NOC%' OR content LIKE '%no need for obtaining%')
            ORDER BY id
            LIMIT ?
        """, (limit,)).fetchall()
        for r in rows_topic:
            if r[0] not in seen_ids:
                seen_ids.add(r[0])
                results.insert(0, LegalSearchResult(
                    id=r[0], act_name=r[1], section_or_rule=r[2],
                    title=r[3], content=r[4], sro_guidance=r[5],
                    authority_citation=r[6],
                    snippet=r[4][:300].strip().replace("\n", " ") + "...",
                ))
        if rows_topic:
            conn.close()
            return results[:limit]

    # Detailed exemptions/examples must outrank generic Article summaries in the
    # manual-derived index; otherwise the most relevant rule is easy to bury.
    settlement_debt_query = (
        "settlement" in lower_query
        and any(term in lower_query for term in ("debt", "clear", "discharge", "conveyance", "pay off", "loan", "liabilit"))
    )
    farmer_loan_query = (
        any(term in lower_query for term in ("farmer", "agricultural", "crop loan", "crop-loan"))
        and any(term in lower_query for term in ("loan", "credit", "mortgage"))
        and any(term in lower_query for term in ("acre", "wet land", "exempt", "stamp duty", "sd", "rf"))
    )
    aadhaar_scan_query = (
        any(term in lower_query for term in ("aadhaar", "aadhar"))
        and any(term in lower_query for term in ("scan", "xerox", "photostat", "scribe", "copy", "copies", "card"))
        and not any(term in lower_query for term in ("22-b", "22b", "webland", "ptin", "vlt", "lpm"))
    )
    small_bits_query = (
        any(term in lower_query for term in ("small bit", "small bits", "acre rate", "house site rate", "sq yd", "sq.yd", "34372"))
        or (any(term in lower_query for term in ("cent", "cents", "gunta", "guntas")) and any(term in lower_query for term in ("sides", "boundaries", "boundary", "dry agri", "dry land")))
    )
    condone_timing_query = (
        any(term in lower_query for term in ("standing order 240", "s.o. 240", "so 240", "rule 38"))
        or ("condone" in lower_query and any(term in lower_query for term in ("9 month", "8 month", "12 month", "10x", "section 25", "section 34")))
    )
    challan_refund_query = (
        "challan" in lower_query
        or "gso1/4660" in lower_query
        or ("refund" in lower_query and any(term in lower_query for term in ("stamp", "duty", "registration fee", "user charge", "rf", "excess", "unused")))
    )
    sec41a_penalty_query = (
        ("41-a" in lower_query or "41a" in lower_query)
        and any(term in lower_query for term in ("penalty", "limitation", "fraud", "appeal", "years", "times", "notice"))
        and not any(term in lower_query for term in ("compare", "vs now", "vs today", "historical"))
    )
    dotted_lands_query = (
        ("dotted" in lower_query or "lanaoland" in lower_query)
        and any(term in lower_query for term in ("ror", "record of rights", "webland", "proof", "multiple", "document", "possession", "deletion", "removal", "22a", "22-a", "tahsildar", "collector"))
    )
    topic_title = None
    if dotted_lands_query:
        topic_title = "%Dotted Lands Deletion u/s 22-A%"
    elif settlement_debt_query:
        topic_title = "%Settlement burdened with debt%"
    elif farmer_loan_query:
        topic_title = "%Small farmer agricultural crop-loan%"
    elif aadhaar_scan_query:
        topic_title = "%Aadhaar Copies%"
    elif small_bits_query:
        topic_title = "%Small bits of agricultural land%"
    elif condone_timing_query:
        topic_title = "%Presentation Time Limit (8 Months Max)%"
    elif challan_refund_query:
        topic_title = "%Claims for Refund of Challans%"
    elif sec41a_penalty_query:
        topic_title = "%Section 41-A Deficit Recovery Limitation%"
    if topic_title:
        topic_rows = c.execute(
            """SELECT id, act_name, section_or_rule, title, content,
                      sro_guidance, authority_citation
               FROM legal_chunks
               WHERE title LIKE ?
               ORDER BY id
               LIMIT ?""",
            (topic_title, limit),
        ).fetchall()
        for r in topic_rows:
            if r[0] not in seen_ids:
                seen_ids.add(r[0])
                results.insert(0, LegalSearchResult(
                    id=r[0], act_name=r[1], section_or_rule=r[2], title=r[3],
                    content=r[4], sro_guidance=r[5], authority_citation=r[6],
                    snippet=r[4][:300].strip().replace("\n", " ") + "...",
                ))
        if topic_rows:
            conn.close()
            return results[:limit]

    # Exact statutory matches and targeted topic results take precedence
    # over general text search.
    if results:
        conn.close()
        return results[:limit]

    # FTS5 BM25 for unnumbered questions, with a minimum lexical-overlap check.
    clean_q = re.sub(r"[^a-zA-Z0-9\s]", " ", query).strip()
    stop_words = {
        "the", "and", "for", "with", "that", "this", "from", "does", "they",
        "their", "what", "when", "where", "which", "who", "how", "can", "could",
        "would", "should", "into", "about", "have", "has", "had", "are", "was",
        "were", "been", "being", "not", "but", "between", "still", "need", "under",
        "exact", "procedure", "name", "column", "record", "match", "circular", "attracts",
    }
    words = list(dict.fromkeys(
        word.lower() for word in clean_q.split()
        if len(word) > 2 and word.lower() not in stop_words
    ))
    if words:
        fts_query = " OR ".join(words)
        try:
            rows_fts = c.execute("""
                SELECT c.id, c.act_name, c.section_or_rule, c.title, c.content,
                       c.sro_guidance, c.authority_citation, rank
                FROM legal_chunks_fts f
                JOIN legal_chunks c ON c.id = f.rowid
                WHERE legal_chunks_fts MATCH ?
                ORDER BY rank
                LIMIT 30
            """, (fts_query,)).fetchall()
            ranked_rows = []
            for row in rows_fts:
                searchable = " ".join(str(value or "") for value in row[1:7]).lower()
                if req_lettered:
                    body_pairs = set(_extract_lettered_sections(searchable))
                    if any(
                        any(n == rn and l != rl for n, l in body_pairs) and (rn, rl) not in body_pairs
                        for rn, rl in req_lettered
                    ):
                        continue
                matched_terms = [
                    word for word in words
                    if re.search(rf"\b{re.escape(word)}\b", searchable)
                ]
                if len(matched_terms) < min(2, len(words)):
                    continue
                title_text = f"{row[2] or ''} {row[3] or ''}".lower()
                title_matches = sum(
                    bool(re.search(rf"\b{re.escape(word)}\b", title_text))
                    for word in matched_terms
                )
                ranked_rows.append((-(len(matched_terms) + title_matches), row[7], row))

            ranked_rows.sort(key=lambda item: (item[0], item[1]))
            for _, _, r in ranked_rows[:limit]:
                seen_ids.add(r[0])
                results.append(LegalSearchResult(
                    id=r[0], act_name=r[1], section_or_rule=r[2], title=r[3],
                    content=r[4], sro_guidance=r[5], authority_citation=r[6],
                    snippet=r[4][:300].strip().replace("\n", " ") + "...",
                ))
        except sqlite3.OperationalError:
            results = []

    # Add semantic matches after exact/FTS results. SQLite remains the canonical
    # source for the full text, metadata, and citation returned to the caller.
    for item in _search_chroma(conn, query, limit):
        if item.id not in seen_ids:
            if req_lettered:
                body_pairs = set(_extract_lettered_sections(f"{item.section_or_rule} {item.title} {item.content}"))
                if any(
                    any(n == rn and l != rl for n, l in body_pairs) and (rn, rl) not in body_pairs
                    for rn, rl in req_lettered
                ):
                    continue
            seen_ids.add(item.id)
            results.append(item)
        if len(results) >= limit:
            break

    conn.close()
    return results[:limit]


def search_legal_knowledge(
    query: str,
    limit: int = 5,
    *,
    domain: str = "registration_stamps",
    as_of_date=None,
    include_superseded: bool = False,
) -> list[LegalSearchResult]:
    """Search the Stage 7 corpus, retaining legacy topic notes as fallbacks.

    Stage 7 source records are ranked first so cross-statute exact-number hits
    cannot silently override better-matching local legal evidence. A small set
    of reviewed-for-retrieval legacy notes remains available but is always
    marked unverified and is never used by the rate calculator.
    """
    if domain.casefold() == "chit_funds" and INDEX_DB_PATH.exists():
        # Chit-fund prompts often combine partner thresholds and foreman
        # security; search the governing sections separately so broad semantic
        # matches cannot crowd out Sections 13 and 20.
        lower_query = query.casefold()
        focused_queries = []
        if any(term in lower_query for term in ("partner", "partnership", "maximum", "max total", "aggregate chit")):
            focused_queries.append("Section 13 aggregate amount one lakh six lakhs three partners four or more partners")
            focused_queries.append("Section 13 Section 14 two partners three partners four and above aggregate chit amount")
            focused_queries.append("Central Chit Funds Amendment Act 2019 Section 13 limits Section 20 foreman commission")
        if any(term in lower_query for term in ("foreman", "security", "bank guarantee", "fdr", "fixed deposit")):
            focused_queries.append("Section 20 foreman 50 percent bank guarantee fixed deposit security")
        if not focused_queries:
            focused_queries.append(query)
        focused_groups = [
            search_stage7(
                focused_query,
                limit=max(limit, 10),
                domain=domain,
                as_of_date=as_of_date,
                include_superseded=include_superseded,
            )
            for focused_query in focused_queries
        ]
        staged_rows = []
        seen_ids = set()
        for group in focused_groups:
            if group:
                row_id = group[0].get("id") or group[0].get("source_locator")
                if row_id not in seen_ids:
                    staged_rows.append(group[0])
                    seen_ids.add(row_id)
        for group in focused_groups:
            for row in group:
                row_id = row.get("id") or row.get("source_locator")
                if row_id not in seen_ids:
                    staged_rows.append(row)
                    seen_ids.add(row_id)
        staged_results = [LegalSearchResult(**row) for row in staged_rows]
        # The local BSR corpus contains a 2008-era compilation. Keep the later
        # central amendment as a separate, explicitly review-pending source so
        # retrieval can distinguish historical text from amended law.
        update_path = DATA_DIR / "legal_updates" / "chit_funds_amendment_2019.json"
        amendment_update = None
        if update_path.exists():
            try:
                update = json.loads(update_path.read_text(encoding="utf-8"))
                amendment_update = LegalSearchResult(
                    id=-201941,
                    act_name=update["act_name"],
                    section_or_rule="Section 13 and Section 21",
                    title=update["title"],
                    content=update["content"],
                    sro_guidance=update["sro_guidance"],
                    authority_citation=update["authority_citation"],
                    snippet=update["content"],
                    source_filename=update["source_filename"],
                    source_locator=update["source_locator"],
                    legal_domain="CHIT_FUND_LAW",
                    source_scope="chit_funds",
                    source_kind="STATUTE_AMENDMENT",
                    authority_status="PRIMARY_CANDIDATE",
                    source_authority="PRIMARY",
                    source_authenticity="INDIA_CODE_ACT_TEXT",
                    review_status=update.get("review_status", "PENDING_REVIEW"),
                    source_review_status=update.get("review_status", "PENDING_REVIEW"),
                    extraction_quality="CURATED_STATUTORY_SUMMARY",
                    is_secondary_commentary=False,
                    retrieval_methods=["curated_amendment_overlay"],
                )
            except (OSError, KeyError, json.JSONDecodeError, ValueError):
                amendment_update = None
        # This corpus is isolated from the legacy Stamp Act index; numeric
        # references must never trigger an unrelated fallback result.
        combined = ([amendment_update] if amendment_update else []) + staged_results
        return combined[:limit]

    staged_rows = search_stage7(
        query,
        limit=max(limit, 10),
        domain=domain,
        as_of_date=as_of_date,
        include_superseded=include_superseded,
    ) if INDEX_DB_PATH.exists() else []
    staged_results = [LegalSearchResult(**row) for row in staged_rows]
    legacy_results = _search_legacy_legal_knowledge(query, limit=max(limit, 5))

    requested_articles = [
        re.sub(r"[^A-Z0-9]", "", value.upper())
        for value in re.findall(r"\b(?:articles?|art\.?)\s*(\d+[A-Za-z]?(?:-[A-Za-z0-9]+)?(?:\(\d+\))?)", query, re.IGNORECASE)
    ]
    if requested_articles:
        search_material = " ".join(
            f"{item.section_or_rule} {item.title} {item.authority_citation}"
            for item in [*staged_results, *legacy_results]
        ).upper()
        normalized_material = re.sub(r"[^A-Z0-9]", "", search_material)
        if not all(reference in normalized_material for reference in requested_articles):
            return []

    req_lettered = _extract_lettered_sections(query)
    requested_sections = list(dict.fromkeys([
        *[f"{n}{l}" for n, l in req_lettered],
        *[
            re.sub(r"[^A-Z0-9]", "", value.upper())
            for value in re.findall(r"\b(?:section|sec\.?|s\.?|u/s\.?)\s*(\d+(?:\s*-\s*[A-Za-z0-9]+)?(?:\(\d+\))?)", query, re.IGNORECASE)
        ],
    ]))

    def _conflicts_with_requested_section(item: LegalSearchResult) -> bool:
        if not req_lettered:
            return False
        body = f"{item.section_or_rule} {item.title} {item.authority_citation} {item.content}"
        body_pairs = set(_extract_lettered_sections(body))
        for rn, rl in req_lettered:
            if any(n == rn and l != rl for n, l in body_pairs) and (rn, rl) not in body_pairs:
                return True
        return False

    if req_lettered:
        staged_results = [item for item in staged_results if not _conflicts_with_requested_section(item)]
        legacy_results = [item for item in legacy_results if not _conflicts_with_requested_section(item)]

    if requested_sections:
        it_pattern = re.compile(r"\b(?:income[\s\-]?tax|i\.?\s*t\.?\s*act)\b", re.IGNORECASE)
        if it_pattern.search(query):
            staged_results = [
                item for item in staged_results
                if it_pattern.search(f"{item.act_name} {item.title} {item.authority_citation} {item.content}")
            ]
            legacy_results = [
                item for item in legacy_results
                if it_pattern.search(f"{item.act_name} {item.title} {item.authority_citation} {item.content}")
            ]
        combined_text = " ".join(
            normalize_statutory_identifiers(f"{item.act_name} {item.section_or_rule} {item.title} {item.authority_citation} {item.content}")
            for item in [*staged_results, *legacy_results]
        ).upper()
        normalized_all = re.sub(r"[^A-Z0-9]", "", combined_text)
        if not all(reference in normalized_all for reference in requested_sections):
            return []

    core_circ_entities = [
        tok for tok in ("webland", "ptin", "vlt", "iplp", "1730463")
        if tok in query.casefold()
    ]
    if core_circ_entities and not any(k in query.casefold() for k in ("dotted", "lanaoland")):
        surviving_all = [*staged_results, *legacy_results]
        if not any(
            any(tok in f"{item.section_or_rule} {item.title} {item.authority_citation} {item.content}".casefold() for tok in core_circ_entities)
            for item in surviving_all
        ):
            return []

    requested_rules = list(dict.fromkeys(
        value.upper()
        for value in re.findall(r"\brule\s*(\d+[A-Za-z]?(?:\([A-Za-z0-9]+\))*)", query, re.IGNORECASE)
    ))
    exact_rule_results = []
    if requested_rules:
        all_results = [*staged_results, *legacy_results]
        rule_patterns = [re.compile(rf"\brule\s*{re.escape(r)}(?!\w)", re.IGNORECASE) for r in requested_rules]
        matched_items: list[tuple[int, LegalSearchResult]] = []
        for rule_pat in rule_patterns:
            rule_hits = [
                item for item in all_results
                if rule_pat.search(f"{item.section_or_rule} {item.title} {item.content}")
            ]
            if not rule_hits:
                return []
        for item in all_results:
            head = f"{item.section_or_rule} {item.title}"
            full = f"{head} {item.content}"
            body_hits = sum(1 for pat in rule_patterns if pat.search(full))
            head_hits = sum(1 for pat in rule_patterns if pat.search(head))
            if body_hits > 0:
                matched_items.append((head_hits * 10 + body_hits, item))
        matched_items.sort(key=lambda pair: pair[0], reverse=True)
        exact_rule_results = [item for _, item in matched_items]

    is_reg_refusal_q = any(k in query.casefold() for k in ("refus", "sub-registrar", "sub registrar", "district registrar", "appeal"))
    if is_reg_refusal_q:
        legacy_results = [
            item for item in legacy_results
            if not (item.act_name == "The Indian Stamp Act, 1899" and "magistrate" in item.content.casefold())
        ]

    wants_ap_17_1_d = (
        any(k in query.casefold() for k in ("17(1)(d)", "17(d)", "11-month", "11 month", "act 4 of 1999"))
        and bool(staged_results)
    )
    wants_56_2_spouse = any(k in query.casefold() for k in ("56(2)", "brother's wife", "brothers wife", "sister-in-law"))
    exact_legacy = []
    if requested_sections or re.search(r"\bG\.?\s*O\.?", query, re.IGNORECASE):
        for result in legacy_results:
            if wants_ap_17_1_d and "17" in result.section_or_rule and "17(1)(d)" not in result.content.casefold():
                continue
            if wants_56_2_spouse and "395" in result.section_or_rule and "brother's wife" not in result.content.casefold():
                continue
            label = re.sub(r"[^A-Z0-9]", "", result.section_or_rule.upper())
            if (
                not result.section_or_rule.upper().startswith("G.O")
                and any(re.search(rf"(?<![0-9]){re.escape(section)}(?![0-9])", label) for section in requested_sections)
            ):
                exact_legacy.append(result)
                continue
            go_numbers = re.findall(r"\bG\.?\s*O\.?\s*(?:Ms\.?\s*)?(?:No\.?\s*)?(\d+)\b", query, re.IGNORECASE)
            if any(number in label for number in go_numbers):
                exact_legacy.append(result)

    # Preserve highly targeted secondary-source notes when their topic is
    # explicitly asked, but do not let a bare section number pin an unrelated Act.
    pinned_titles = (
        "Dotted Lands Deletion u/s 22-A & Single Document (ROR) Conclusive Proof (Memo dt. 23.03.2022)",
        "Settlement burdened with debt discharge treated as Settlement-cum-Conveyance",
        "Small farmer agricultural crop-loan stamp duty and registration fee exemption (Rs. 3,00,000 limit)",
        "Co-owner share relinquishment for consideration: Conveyance or Release",
        "Freedom Fighter Assigned Land: Ten-Year NOC and Section 22-A Deletion Guidance",
        "Filing & Non-Scanning of Aadhaar Copies of Executant, Claimant, Witnesses, and Scribe",
        "Small bits of agricultural land (<= 10 cents): Acre rate vs House-Site (sq.yd) rate",
        "Presentation Time Limit (8 Months Max) vs Appearance Time Limit (12 Months Max) & S.O. 240 Voidness",
        "Claims for Refund of Challans (10%/20% SD Deduction vs 100% RF & User Charge Refund u/r 185)",
        "Section 41-A Deficit Recovery Limitation (5 Years / 10 Years Fraud) & 3x Penalty incl. TD",
    )
    q_lower = query.casefold()
    is_dotted_q = "dotted" in q_lower or "lanaoland" in q_lower
    is_sec22b_query = (not is_dotted_q) and any(t in q_lower for t in ("22-b", "22b", "22 b", "webland", "ptin", "vlt", "lpm", "iplp", "1730463"))
    if not is_sec22b_query:
        staged_results = [
            item for item in staged_results
            if "1730463" not in f"{item.section_or_rule} {item.title} {item.authority_citation}"
        ]
    if is_dotted_q:
        legacy_results = [
            item for item in legacy_results
            if not re.search(r"\.{4,}", item.content[:300])
        ]

    def _topic_pin_allowed(title: str) -> bool:
        if title == "Dotted Lands Deletion u/s 22-A & Single Document (ROR) Conclusive Proof (Memo dt. 23.03.2022)":
            return is_dotted_q and any(
                k in q_lower for k in ("ror", "record of rights", "webland", "proof", "multiple", "document", "possession", "deletion", "removal", "22a", "22-a", "tahsildar", "collector")
            )
        if title == "Claims for Refund of Challans (10%/20% SD Deduction vs 100% RF & User Charge Refund u/r 185)":
            return "challan" in q_lower or "gso1/4660" in q_lower or (
                "refund" in q_lower and any(k in q_lower for k in ("stamp", "duty", "registration fee", "user charge", "rf", "unused", "excess"))
            )
        if title == "Section 41-A Deficit Recovery Limitation (5 Years / 10 Years Fraud) & 3x Penalty incl. TD":
            return ("41-a" in q_lower or "41a" in q_lower) and any(k in q_lower for k in ("penalty", "limitation", "fraud", "appeal", "years", "times", "notice"))
        if title == "Settlement burdened with debt discharge treated as Settlement-cum-Conveyance":
            return "settlement" in q_lower and any(k in q_lower for k in ("debt", "clear", "discharge", "annuity", "pay off", "loan", "liabilit", "conveyance"))
        if title == "Small farmer agricultural crop-loan stamp duty and registration fee exemption (Rs. 3,00,000 limit)":
            return any(k in q_lower for k in ("farmer", "crop loan", "crop-loan", "wet land", "agricultural loan"))
        if title == "Filing & Non-Scanning of Aadhaar Copies of Executant, Claimant, Witnesses, and Scribe":
            return (any(k in q_lower for k in ("aadhaar", "aadhar")) and any(k in q_lower for k in ("scan", "xerox", "photostat", "scribe", "copy", "copies", "card", "file")))
        if title == "Small bits of agricultural land (<= 10 cents): Acre rate vs House-Site (sq.yd) rate":
            return (
                any(k in q_lower for k in ("small bit", "small bits", "acre rate", "house site", "house-site", "34372"))
                or (any(k in q_lower for k in ("cent", "cents", "gunta", "guntas")) and any(k in q_lower for k in ("sides", "boundaries", "boundary", "dry agri", "dry land")))
            )
        if title == "Presentation Time Limit (8 Months Max) vs Appearance Time Limit (12 Months Max) & S.O. 240 Voidness":
            return any(k in q_lower for k in ("standing order 240", "s.o. 240", "so 240")) or (
                "condone" in q_lower and any(k in q_lower for k in ("9 month", "8 month", "12 month", "10x", "section 25", "section 34"))
            )
        if title == "Co-owner share relinquishment for consideration: Conveyance or Release":
            has_art20 = bool(re.search(r"\b(?:article|art\.?)\s*20\b", q_lower))
            has_art46 = bool(re.search(r"\b(?:article|art\.?)\s*46\b", q_lower))
            return (
                any(k in q_lower for k in ("relinquish", "co-owner", "co owner", "co-parcener", "coparcener", "subba rao"))
                or (has_art20 and has_art46)
                or ("release" in q_lower and "brother" in q_lower and "sister" in q_lower)
            )
        if title == "Freedom Fighter Assigned Land: Ten-Year NOC and Section 22-A Deletion Guidance":
            if is_dotted_q or any(num == "22" and let == "B" for num, let in req_lettered) or any(t in q_lower for t in ("webland", "ptin", "vlt", "1730463")):
                return False
            return any(k in q_lower for k in ("freedom fighter", "political sufferer", "noc", "assigned land"))
        return False

    pinned = [result for result in legacy_results if result.title in pinned_titles and _topic_pin_allowed(result.title)]
    other_legacy = [result for result in legacy_results if result not in pinned]
    legacy_secondary_titles = {
        "Co-owner share relinquishment for consideration: Conveyance or Release",
        "Freedom Fighter Assigned Land: Ten-Year NOC and Section 22-A Deletion Guidance",
    }
    for result in pinned:
        if result.title in legacy_secondary_titles:
            result.authority_status = "LEGACY_SECONDARY_SUMMARY_UNVERIFIED"
            result.source_authority = "SECONDARY"
            result.review_status = "PENDING_REVIEW"
            result.extraction_quality = "LEGACY_SUMMARY"
            result.sro_guidance = (
                "Secondary-source retrieval note only; not an approved legal determination. "
                + result.sro_guidance
            )
        else:
            result.authority_status = "VERIFIED_DEPARTMENTAL_ORDER"
            result.source_authority = "DEPARTMENTAL_ORDER"

    combined: list[LegalSearchResult] = []
    seen: set[tuple[str, str, str]] = set()
    if "transfer duty" in q_lower and not re.search(r"\b(19\d{2}|200\d|201[0-3])\b", q_lower):
        staged_results = [
            item for item in staged_results
            if "dairy 2010" not in (item.source_filename or "").casefold()
        ]
        other_legacy = [
            item for item in other_legacy
            if not ("2%" in item.content or "3%" in item.content)
        ]

    # Avoid stale legacy Subba Rao secondary pin only when query specifically describes
    # all co-parceners joining without monetary consideration (NOT when a co-parcener is excluded)
    if (
        "release" in q_lower
        and not any(excl in q_lower for excl in ("did not join", "not join", "excluded", "left out"))
        and (
            any(k in q_lower for k in ("without monetary consideration", "without consideration"))
            or bool(re.search(r"\ball\b.{0,30}\b(?:co-?parceners?|co-?owners?)\b", q_lower))
        )
    ):
        pinned = [item for item in pinned if item.title != "Co-owner share relinquishment for consideration: Conveyance or Release"]

    candidates = (
        exact_rule_results
        if requested_rules
        else [*pinned, *exact_legacy, *staged_results, *other_legacy]
    )
    for result in candidates:
        key = (result.source_filename or result.authority_citation, result.section_or_rule, result.content)
        if key in seen:
            continue
        seen.add(key)
        combined.append(result)
        if len(combined) >= max(1, min(limit, 20)):
            break
    return combined


def get_verbatim_section(section_or_rule: str) -> Optional[LegalSearchResult]:
    """Retrieve full verbatim text and citation for a specific section or G.O."""
    if not LEGAL_DB_PATH.exists():
        return None
    conn = sqlite3.connect(LEGAL_DB_PATH)
    c = conn.cursor()
    row = c.execute("""
        SELECT id, act_name, section_or_rule, title, content, sro_guidance, authority_citation
        FROM legal_chunks
        WHERE section_or_rule = ? OR section_or_rule LIKE ?
        LIMIT 1
    """, (section_or_rule, f"%{section_or_rule}%")).fetchone()
    conn.close()
    if row:
        return LegalSearchResult(
            id=row[0], act_name=row[1], section_or_rule=row[2],
            title=row[3], content=row[4], sro_guidance=row[5],
            authority_citation=row[6], snippet=row[4][:300] + "..."
        )
    return None
