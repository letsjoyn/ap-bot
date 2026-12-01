"""Idempotently curate source_staging.db with full Dotted Lands Memo (23.03.2022), G.O.Ms.No. 395, and G.O.Ms.No. 1129 supersession tags."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_DATA_DIR = APP_ROOT.parent / "data"
sys.path.insert(0, str(APP_ROOT))

from backend.app.core.config import DATA_DIR  # noqa: E402
from backend.app.engine.hybrid_rag import SOURCE_DB_PATH  # noqa: E402


def _stable_id(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _extract_dotted_lands_text() -> str:
    dairy_path = WORKSPACE_DATA_DIR / "Dairy 2024.txt"
    text = dairy_path.read_text(encoding="utf-8", errors="ignore")
    start = text.find("GOVERNMENT OF ANDHRA PRADESH\nREVENUE (LANDS.I) DEPARTMENT\n\nMemo No. REVO1-LANAOLAND(PM)/8/2020-LANDS")
    if start < 0:
        raise RuntimeError("Could not locate Govt. Memo dt. 23.03.2022 in Dairy 2024.txt")
    end = text.find("Circular Memo No.G1/762/2020", start)
    excerpt = text[start:end if end > start else start + 8000].strip()
    return re.sub(
        r"Memo No\.\s*REVO1-LANAOLAND\(PM\)/8/2020-LANDS-\|",
        "Memo No. REV01-LANAOLAND(PM)/8/2020-LANDS-I",
        excerpt,
    )


def _extract_go395_text() -> str:
    dairy_path = WORKSPACE_DATA_DIR / "Dairy 2024.txt"
    text = dairy_path.read_text(encoding="utf-8", errors="ignore")
    snippets: list[str] = []
    for needle, label, span in (
        ("Through Notification issued in G.O.Ms.No. 395", "Article 29 (Gift) & Sec. 56(2) IT Act Relatives", 960),
        ("Rate of Stamp duty under Art 40 has been revised vide Notification issued\nin G.O.Ms.No.395", "Article 40 (Partition)", 350),
        ("Rate of Stamp duty to Art 49- A (a) and 49-A (b) has been revised", "Article 49-A (Settlement)", 260),
    ):
        idx = text.find(needle)
        if idx >= 0:
            snippets.append(f"[{label}]\n{text[idx:idx + span].strip()}")
    if not snippets:
        raise RuntimeError("Could not locate G.O.Ms.No. 395 excerpts in Dairy 2024.txt")
    return (
        "G.O.Ms.No. 395, Rev (Regn-I), dt. 26.11.2014 (supersedes G.O.Ms.No. 1129 dt. 13.06.2005): "
        "Art. 40 Partition, Art. 49-A Settlement, Art. 46 Release, Art. 29 Gift (relatives u/s 56(2) IT Act, 1961):\n\n"
        + "\n\n".join(snippets)
    )


def _extract_span(path: Path, anchor: str, before: int, after: int, label: str) -> str:
    text = path.read_text(encoding="utf-8", errors="ignore")
    idx = text.find(anchor)
    if idx < 0:
        idx = text.lower().find(anchor.lower())
    if idx < 0:
        raise RuntimeError(f"Could not locate anchor for {label}: {anchor!r}")
    return text[max(0, idx - before): idx + after].strip()


def _upsert_curated(
    conn: sqlite3.Connection,
    *,
    key: str,
    source_doc_id: str,
    prov_type: str,
    domain: str,
    locator_key: str,
    section_label: str | None,
    rule_label: str | None,
    article_label: str | None,
    heading: str,
    citation: str,
    content: str,
    eff_from: str | None,
    eff_to: str | None,
    authority_status: str,
    extraction_quality: str,
    is_secondary: int,
    meta: dict,
) -> None:
    prov_id = _stable_id("CURATED", key)
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    conn.execute(
        """INSERT INTO legal_provisions (
            id, source_document_id, parent_provision_id, provision_type, legal_domain,
            locator_key, part_label, chapter_label, section_label, rule_label,
            article_label, schedule_label, item_label, heading, citation, content,
            content_sha256, language, page_start, page_end, line_start, line_end,
            effective_from, effective_to, authority_status, extraction_quality,
            review_status, is_secondary_commentary, metadata_json
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET
            source_document_id=excluded.source_document_id,
            locator_key=excluded.locator_key,
            section_label=excluded.section_label,
            rule_label=excluded.rule_label,
            article_label=excluded.article_label,
            heading=excluded.heading,
            citation=excluded.citation,
            content=excluded.content,
            content_sha256=excluded.content_sha256,
            effective_from=excluded.effective_from,
            effective_to=excluded.effective_to,
            authority_status=excluded.authority_status,
            extraction_quality=excluded.extraction_quality,
            metadata_json=excluded.metadata_json""",
        (
            prov_id, source_doc_id, None, prov_type, domain,
            locator_key, None, None, section_label, rule_label,
            article_label, None, None, heading, citation, content,
            content_hash, "en", None, None, None, None,
            eff_from, eff_to, authority_status, extraction_quality,
            "PENDING_REVIEW", is_secondary, json.dumps(meta, ensure_ascii=False),
        ),
    )


def curate_source_staging(source_db: Path = SOURCE_DB_PATH) -> dict[str, int]:
    conn = sqlite3.connect(source_db)
    conn.row_factory = sqlite3.Row
    try:
        dairy_doc = conn.execute(
            "SELECT id FROM source_documents WHERE original_filename LIKE '%Dairy 2024%' LIMIT 1"
        ).fetchone()
        if dairy_doc is None:
            raise RuntimeError("Dairy 2024 source_document not found in source_staging.db")
        dairy_doc_id = dairy_doc["id"]

        dotted_content = _extract_dotted_lands_text()
        dotted_hash = hashlib.sha256(dotted_content.encode("utf-8")).hexdigest()
        dotted_prov_id = _stable_id("CURATED", "DAIRY-2024:MEMO:REV01-LANAOLAND-23-03-2022")
        dotted_meta = json.dumps({
            "curated_full_circular": True,
            "memo_number": "REV01-LANAOLAND(PM)/8/2020-LANDS-I",
            "dated": "2022-03-23",
            "paras_covered": ["1", "2", "Rule 7", "Sec 4(3)", "Sec 2(a)", "6 (no multiple documents)", "7 (ROR alone conclusive proof u/s 6 ROR Act)", "8"],
            "source_lines": "13183-13324",
            "not_for_calculation": True,
        }, ensure_ascii=False)
        conn.execute(
            """INSERT INTO legal_provisions (
                id, source_document_id, parent_provision_id, provision_type, legal_domain,
                locator_key, part_label, chapter_label, section_label, rule_label,
                article_label, schedule_label, item_label, heading, citation, content,
                content_sha256, language, page_start, page_end, line_start, line_end,
                effective_from, effective_to, authority_status, extraction_quality,
                review_status, is_secondary_commentary, metadata_json
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                heading=excluded.heading,
                citation=excluded.citation,
                content=excluded.content,
                content_sha256=excluded.content_sha256,
                effective_from=excluded.effective_from,
                effective_to=excluded.effective_to,
                authority_status=excluded.authority_status,
                metadata_json=excluded.metadata_json""",
            (
                dotted_prov_id,
                dairy_doc_id,
                None,
                "GOVERNMENT_MEMO_CIRCULAR",
                "REGISTRATION_ACT_AND_RULES",
                "Memo No. REV01-LANAOLAND(PM)/8/2020-LANDS-I (dt. 23.03.2022)",
                None,
                None,
                "Section 22-A(1)(e), Dotted Lands Act Sec. 4(3) & Sec. 2(a), ROR Act Sec. 6",
                "Rule 7",
                None,
                None,
                None,
                "Dotted Lands Deletion u/s 22-A & Single Document (ROR) Conclusive Proof — Govt. Memo No. REV01-LANAOLAND(PM)/8/2020-LANDS-I, dt. 23.03.2022",
                "Dairy 2024.txt (Govt. Memo No. REV01-LANAOLAND(PM)/8/2020-LANDS-I, dt. 23.03.2022, Paras 1–8; OCR compilation)",
                dotted_content,
                dotted_hash,
                "en",
                163,
                165,
                13183,
                13324,
                "2022-03-23",
                None,
                "SECONDARY_DIARY_CURATED_CIRCULAR",
                "CONTINUOUS_MULTI_PAGE_CIRCULAR",
                "PENDING_REVIEW",
                1,
                dotted_meta,
            ),
        )

        go395_content = _extract_go395_text()
        go395_hash = hashlib.sha256(go395_content.encode("utf-8")).hexdigest()
        go395_prov_id = _stable_id("CURATED", "DAIRY-2024:GO-395-26-11-2014")
        go395_meta = json.dumps({
            "curated_order_summary": True,
            "order_number": "G.O.Ms.No. 395, Rev (Regn-I), dt. 26.11.2014",
            "supersedes": "G.O.Ms.No. 1129, Rev (Regn-I), dt. 13.06.2005",
            "supersedes_effective_from": "2014-11-26",
            "articles": ["Article 29 (Gift)", "Article 40 (Partition)", "Article 46 (Release)", "Article 49-A (Settlement)"],
        }, ensure_ascii=False)
        conn.execute(
            """INSERT INTO legal_provisions (
                id, source_document_id, parent_provision_id, provision_type, legal_domain,
                locator_key, part_label, chapter_label, section_label, rule_label,
                article_label, schedule_label, item_label, heading, citation, content,
                content_sha256, language, page_start, page_end, line_start, line_end,
                effective_from, effective_to, authority_status, extraction_quality,
                review_status, is_secondary_commentary, metadata_json
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                heading=excluded.heading,
                citation=excluded.citation,
                content=excluded.content,
                content_sha256=excluded.content_sha256,
                effective_from=excluded.effective_from,
                effective_to=excluded.effective_to,
                authority_status=excluded.authority_status,
                metadata_json=excluded.metadata_json""",
            (
                go395_prov_id,
                dairy_doc_id,
                None,
                "GOVERNMENT_ORDER",
                "INDIAN_STAMP_ACT_AND_RULES",
                "G.O.Ms.No. 395, Rev (Regn-I), dt. 26.11.2014 (Partition / Settlement / Gift / Release)",
                None,
                None,
                None,
                None,
                "Article 40, Article 49-A, Article 46, Article 29",
                "Schedule I-A",
                None,
                "G.O.Ms.No. 395, Rev (Regn-I), dt. 26.11.2014 — Current Partition (Art. 40), Settlement (Art. 49-A), Release (Art. 46) & Gift (Art. 29) Rates (Supersedes G.O.Ms.No. 1129 dt. 13.06.2005)",
                "Dairy 2024.txt (notes citing G.O.Ms.No. 395, Rev (Regn-I) Dept., dt. 26.11.2014 w.e.f. 26.11.2014)",
                go395_content,
                go395_hash,
                "en",
                91,
                104,
                7350,
                8937,
                "2014-11-26",
                None,
                "SECONDARY_DIARY_CURATED_GO",
                "EXPLICIT_GO_NOTES",
                "PENDING_REVIEW",
                1,
                go395_meta,
            ),
        )

        # Tag all G.O.Ms.No. 1129 rows cleanly: set effective_to='2014-11-25' on historical G.O. 1129 reference/diary entries,
        # and mark superseded_by in metadata_json across every provision referencing G.O.Ms.No. 1129.
        rows_1129 = conn.execute(
            "SELECT id, source_document_id, heading, citation, content, effective_from, effective_to, metadata_json "
            "FROM legal_provisions WHERE content LIKE '%1129%' OR heading LIKE '%1129%' OR citation LIKE '%1129%'"
        ).fetchall()
        tagged_count = 0
        dated_count = 0
        for r in rows_1129:
            meta: dict = {}
            if r["metadata_json"]:
                try:
                    meta = json.loads(r["metadata_json"])
                except Exception:
                    meta = {}
            heading = str(r["heading"] or "")
            citation = str(r["citation"] or "")
            content = str(r["content"] or "")
            if not re.search(r"(?:g\.?o\.?\s*(?:m\.?s\.?)?|1129)", f"{heading} {content}", re.IGNORECASE):
                continue
            # Exclude false positive line number reference ('source lines 11294-11296' for GO 301)
            if "1129" not in content and "1129" not in heading:
                continue

            is_pure_1129_ref = (
                "Reference to G.O.Ms.No.1129" in heading
                or ("Dairy 2010 historical" in heading and "1129" in content)
                or (heading.startswith("B.S.R. compilation notes") and "1129" in content and "395" not in content)
            )
            eff_from = r["effective_from"]
            eff_to = r["effective_to"]
            if is_pure_1129_ref:
                eff_from = eff_from or "2005-07-01"
                eff_to = "2014-11-25"
                meta["superseded"] = True
                meta["superseded_by"] = "G.O.Ms.No. 395, Rev (Regn-I), dt. 26.11.2014"
                meta["superseded_effective_from"] = "2014-11-26"
                meta["superseded_scope"] = "Partition (Art. 40) / Release (Art. 46) / Settlement (Art. 49)"
                dated_count += 1
            else:
                meta["historical_orders_superseded"] = [
                    "G.O.Ms.No. 1129, Rev (Regn-I), dt. 13.06.2005 (Partition/Release/Settlement) superseded w.e.f. 26.11.2014 by G.O.Ms.No. 395, Rev (Regn-I), dt. 26.11.2014"
                ]

            conn.execute(
                "UPDATE legal_provisions SET effective_from=?, effective_to=?, metadata_json=? WHERE id=?",
                (eff_from, eff_to, json.dumps(meta, ensure_ascii=False), r["id"]),
            )
            tagged_count += 1

        # Curate missing full verbatim excerpts from local source files so Stage 7 RAG covers
        # Sec 17(1)(d) AP Act 4/1999, Sec 71-73 Refusal & Appeal, Rule 26(i)(k), GO 581,
        # GO 1481 / CCRA.3/6216/08A, Rectification Sec 2(14), Art 46 Release vs K.V. Subba Rao.
        raw_dir = DATA_DIR / "raw"
        reg_path = raw_dir / "source_extraction" / "BSR_-_Registration_Act_1908.extracted.txt"
        stamp_path = raw_dir / "source_extraction" / "BSR_-_Indian_Stamp_Act_1899_1_.extracted.txt"
        d10_pages_path = raw_dir / "page_extraction_audit" / "Dairy_2010.pages.txt"
        dairy_path = WORKSPACE_DATA_DIR / "Dairy 2024.txt"

        def _doc_id(pattern: str) -> str:
            row = conn.execute(
                "SELECT id FROM source_documents WHERE original_filename LIKE ? LIMIT 1",
                (pattern,),
            ).fetchone()
            return row["id"] if row else dairy_doc_id

        reg_doc_id = _doc_id("%Registration Act%")
        stamp_doc_id = _doc_id("%Stamp Act%")
        d10_doc_id = _doc_id("%Dairy 2010%")

        curated_extra = 0
        if reg_path.exists():
            sec17_body = _extract_span(
                reg_path,
                "17. Documents of which Registration is compulsory",
                0, 2100, "Section 17(1)(d)",
            )
            _upsert_curated(
                conn,
                key="REG-ACT:SEC-17-1-D-AP-ACT-4-1999",
                source_doc_id=reg_doc_id,
                prov_type="STATUTE_SECTION",
                domain="REGISTRATION_ACT_AND_RULES",
                locator_key="REGISTRATION-ACT:SECTION:17(1)(d):AP-ACT-4-1999",
                section_label="Section 17(1)(d)",
                rule_label=None,
                article_label=None,
                heading="Section 17(1)(d) — Compulsory Registration of Leases of Immovable Property (AP State Amendment Act 4 of 1999 w.e.f. 01-04-1999)",
                citation="Registration Act, 1908, Section 17(1)(d) (as amended by A.P. Act 4 of 1999 w.e.f. 01.04.1999) — BSR Registration Act compilation",
                content=(
                    "Andhra Pradesh State Amendment (A.P. Act 4 of 1999 w.e.f. 01.04.1999) under Section 17(1)(d): "
                    "All leases of immovable property (regardless of period, including leases under one year / 11-month residential leases) "
                    "and agreements of sale of immovable property under clause (g) are compulsorily registrable in Andhra Pradesh.\n\n"
                    + sec17_body
                ),
                eff_from="1999-04-01",
                eff_to=None,
                authority_status="PRIMARY_COMPILATION_CURATED",
                extraction_quality="VERBATIM_SECTION_SLICE",
                is_secondary=0,
                meta={"ap_amendment": "A.P. Act 4 of 1999", "section": "17(1)(d)"},
            )
            curated_extra += 1

            sec71_73_body = _extract_span(
                reg_path,
                "72. Appeal to Registrar from orders of Sub-Registrar",
                650, 1950, "Section 71-73 Refusal Appeal",
            )
            _upsert_curated(
                conn,
                key="REG-ACT:SEC-71-72-73-REFUSAL-APPEAL",
                source_doc_id=reg_doc_id,
                prov_type="STATUTE_SECTION",
                domain="REGISTRATION_ACT_AND_RULES",
                locator_key="REGISTRATION-ACT:SECTION:71-72-73:REFUSAL-APPEAL",
                section_label="Section 71, Section 72, Section 73",
                rule_label=None,
                article_label=None,
                heading="Registration Act Sections 71, 72 & 73 — Refusal to Register by Sub-Registrar & 30-Day Appeal / Application to District Registrar",
                citation="Registration Act, 1908, Sections 71, 72 & 73 — BSR Registration Act compilation",
                content=(
                    "When a Sub-Registrar refuses registration and records reasons under Section 71:\n"
                    "- Section 72 (grounds other than denial of execution): Appeal lies to the Registrar within thirty (30) days from the date of the refusal order.\n"
                    "- Section 73 (ground of denial of execution): Application lies to the Registrar within thirty (30) days after the making of the refusal order.\n\n"
                    + sec71_73_body
                ),
                eff_from="1908-01-01",
                eff_to=None,
                authority_status="PRIMARY_COMPILATION_CURATED",
                extraction_quality="VERBATIM_SECTION_SLICE",
                is_secondary=0,
                meta={"sections": ["71", "72", "73"], "appeal_days": 30},
            )
            curated_extra += 1

            rule26_body = _extract_span(
                reg_path,
                "The registering officer shall ensure at the time of presentation",
                80, 1450, "Rule 26(i)(k) Cancellation",
            )
            can18492 = (
                _extract_span(d10_pages_path, "GenerallCan/18492/2009", 60, 620, "18492/2009")
                if d10_pages_path.exists() else ""
            )
            _upsert_curated(
                conn,
                key="REG-RULES:RULE-26-I-K-CANCELLATION",
                source_doc_id=reg_doc_id,
                prov_type="STATUTORY_RULE",
                domain="REGISTRATION_ACT_AND_RULES",
                locator_key="REGISTRATION-RULES:RULE-26(i)(k):CANCELLATION",
                section_label="Section 69 / Rule 26(i)(k)",
                rule_label="Rule 26(i)(k)",
                article_label=None,
                heading="Registration Rule 26(i)(k) & C&IG Memo RC.No.General/Can/18492/2009 — Unilateral vs Mutual Cancellation of Sale / AGPA / Conveyance",
                citation="AP Registration Rules, Rule 26(i)(k) (G1/10866/2006 dt. 14.03.2008) & C&IG Cir.Memo No. RC.No.General/Can/18492/2009 dt. 30.12.2009",
                content=(
                    "Rule 26(i)(k) governs cancellation deeds of previously registered conveyances on sale, Agreement of Sale-cum-GPA (AGPA), DAGPA, Partition, Release, and Mortgage. "
                    "Cancellation deeds MUST be executed by ALL executant and claimant parties with mutual consent (or by competent Civil/High Court or Government order). "
                    "Unilateral cancellation by one party alone without mutual consent or court order cannot be accepted for registration.\n\n"
                    + rule26_body
                    + ("\n\n" + can18492 if can18492 else "")
                ),
                eff_from="2008-03-14",
                eff_to=None,
                authority_status="PRIMARY_COMPILATION_CURATED",
                extraction_quality="VERBATIM_RULE_SLICE",
                is_secondary=0,
                meta={"rule": "Rule 26(i)(k)", "covers": ["mutual consent", "unilateral cancellation"]},
            )
            curated_extra += 1

        if dairy_path.exists():
            go581_body = _extract_span(
                dairy_path,
                "G.0.Ms No.581, Revnue (Regn |) Dept",
                60, 820, "GO 581",
            )
            _upsert_curated(
                conn,
                key="DAIRY-2024:GO-581-30-11-2013",
                source_doc_id=dairy_doc_id,
                prov_type="GOVERNMENT_ORDER",
                domain="INDIAN_STAMP_ACT_AND_RULES",
                locator_key="G.O.Ms.No. 581, Rev (Regn-I), dt. 30.11.2013 (Art. 6-B Adjustability)",
                section_label="Schedule I-A Article 6-B / Article 47-A",
                rule_label=None,
                article_label="Article 6(B)",
                heading="G.O.Ms.No. 581, Revenue (Regn-I) Dept., dt. 30.11.2013 (w.e.f. 02.12.2013) — Rates & Adjustability for Agreements / DAGPA / AGPA",
                citation="Dairy 2024.txt, page 83 — G.O.Ms.No. 581, Revenue (Regn-I) Dept., dt. 30.11.2013 (w.e.f. 02.12.2013)",
                content=(
                    "G.O.Ms.No. 581, Revenue (Regn-I) Dept., dt. 30.11.2013 (w.e.f. 02.12.2013) — Stamp Duty rates and adjustability under Article 6(B):\n"
                    "- Sale Agreement with possession (01_02): 4% Stamp Duty (Adjustable)\n"
                    "- Sale Agreement without possession (01_03): 0.5% Stamp Duty (Not adjustable)\n"
                    "- Agreement of Sale-cum-GPA / AGPA (01_11): 5% Stamp Duty (4% only is Adjustable; 1% GPA portion not adjustable)\n"
                    "- Development / Construction Agreement without GPA (01_09): 0.5% Stamp Duty (Not adjustable)\n"
                    "- Development Agreement-cum-GPA / DAGPA (01_10) & Construction Agreement-cum-GPA: 1% Stamp Duty (Not adjustable against subsequent sale deeds)\n\n"
                    + go581_body
                ),
                eff_from="2013-12-02",
                eff_to=None,
                authority_status="SECONDARY_DIARY_CURATED_GO",
                extraction_quality="VERBATIM_TABLE_SLICE",
                is_secondary=1,
                meta={"order_number": "G.O.Ms.No. 581 dt. 30.11.2013", "effective_from": "2013-12-02"},
            )
            curated_extra += 1

        if stamp_path.exists():
            rect_body = _extract_span(
                stamp_path,
                "RECTIFICATION DEED AND RATIFICATION DEED",
                0, 420, "Rectification Deed",
            )
            _upsert_curated(
                conn,
                key="STAMP-ACT:RECTIFICATION-CLERICAL-VS-MATERIAL",
                source_doc_id=stamp_doc_id,
                prov_type="LEGAL_COMMENTARY",
                domain="INDIAN_STAMP_ACT_AND_RULES",
                locator_key="INDIAN-STAMP-ACT:SEC-2(14):RECTIFICATION-DEED",
                section_label="Section 2(14) & Section 4, Indian Stamp Act",
                rule_label=None,
                article_label="Article 47-A / Section 2(14)",
                heading="Rectification Deed vs. Fresh Conveyance (Clerical Door/Typo Errors vs. Material Change in Extent, Boundaries, or Parties)",
                citation="BSR Indian Stamp Act 1899 (Sec. 2(14) Note on Rectification/Ratification) & Registration Schedule (G.O.Ms.No. 463 / Dairy 2024 p. 113 ₹1,000 RF)",
                content=(
                    "A Rectification Deed correcting only a genuine clerical error (such as house/door number or typographical mistake with unchanged property identity, extent, boundaries, and parties) "
                    "does not create, transfer, limit, or extinguish any new right or liability and attracts no fresh ad valorem Stamp Duty u/s 2(14) (only fixed registration fee Rs. 1,000/- per schedule).\n"
                    "Conversely, if the rectification alters property identity, extent, survey number, or adds new land/rights, ad valorem Stamp Duty on the differential/transferred property applies.\n\n"
                    + rect_body
                ),
                eff_from="1899-07-01",
                eff_to=None,
                authority_status="SECONDARY_COMPILATION_CURATED",
                extraction_quality="VERBATIM_NOTE_SLICE",
                is_secondary=1,
                meta={"topic": "rectification"},
            )
            curated_extra += 1

            subba_body = _extract_span(
                stamp_path,
                "Separate\ndocument executed by some of the co-owners",
                30, 360, "K.V. Subba Rao Art 46",
            )
            _upsert_curated(
                conn,
                key="STAMP-ACT:ART-46-RELEASE-VS-SUBBA-RAO",
                source_doc_id=stamp_doc_id,
                prov_type="LEGAL_COMMENTARY",
                domain="INDIAN_STAMP_ACT_AND_RULES",
                locator_key="INDIAN-STAMP-ACT:ART-46:RELEASE-VS-CONVEYANCE",
                section_label="Section 2(10), Article 20, Article 46",
                rule_label=None,
                article_label="Article 46 / Article 20",
                heading="Release Deed (Article 46) Among All Co-Parceners Without Consideration vs. K.V. Subba Rao (Relinquishment for Consideration Under Article 20)",
                citation="BSR Indian Stamp Act 1899 — Section 2(10), Article 20 & Article 46 (K.V. Subba Rao v. Dist. Registrar, Guntur, AIR 1986 AP 42 (FB))",
                content=(
                    "Where ALL co-parceners / co-owners join in executing a release deed WITHOUT monetary consideration, the instrument is properly classified as a Release Deed under Article 46.\n"
                    "The Full Bench ruling in K.V. Subba Rao v. District Registrar of Assurances, Guntur (AIR 1986 AP 42 (FB)) classifying relinquishment as Conveyance under Article 20 "
                    "applies ONLY where a separate document is executed by some co-owners relinquishing their shares in favour of remaining co-owners FOR CONSIDERATION (or excluding co-owners).\n\n"
                    + subba_body
                ),
                eff_from="1986-01-01",
                eff_to=None,
                authority_status="PRIMARY_CASE_SUMMARY_CURATED",
                extraction_quality="VERBATIM_NOTE_SLICE",
                is_secondary=1,
                meta={"case": "AIR 1986 AP 42 (FB)", "articles": ["20", "46"]},
            )
            curated_extra += 1

        if d10_pages_path.exists():
            agpa_2008_body = _extract_span(
                d10_pages_path,
                "STAMP DUTY PAID ON AGREEMENTS ADJUSTABLE ON SALE DEEDS",
                0, 1700, "GO 1481 & CCRA.3/6216/08A",
            )
            _upsert_curated(
                conn,
                key="DAIRY-2010:GO-1481-CCRA-6216-08A",
                source_doc_id=d10_doc_id,
                prov_type="CIRCULAR_MEMO",
                domain="INDIAN_STAMP_ACT_AND_RULES",
                locator_key="C&IG-MEMO:CCRA.3/6216/08A:GO-1481-2007",
                section_label="Article 47-A Explanation I, Article 6(B)",
                rule_label=None,
                article_label="Article 6(B) / 47-A",
                heading="C&IG Memo No. CCRA.3/6216/08A dt. 19.02.2009 & G.O.Ms.No. 1481 dt. 30.11.2007 — Non-Adjustability of 1% Concessional AGPA Stamp Duty",
                citation="Dairy 2010, pp. 80–81 — G.O.Ms.No. 1481, Rev (Regn-I), dt. 30.11.2007 & C&IG Cir. Memo No. CCRA.3/6216/08A, dt. 19.02.2009",
                content=(
                    "Under G.O.Ms.No. 1481 dt. 30.11.2007 (w.e.f. 03.12.2007) and C&IG Circular Memo No. CCRA.3/6216/08A dt. 19.02.2009, the concessional 1% Stamp Duty availed on 2008 AGPA documents "
                    "is NOT adjustable against subsequent sale deeds (unlike full non-concessional duty paid prior to 01.08.2005 or general 01_11 under G.O. 581 where 4% is adjustable).\n\n"
                    + agpa_2008_body
                ),
                eff_from="2007-12-03",
                eff_to=None,
                authority_status="SECONDARY_DIARY_CURATED_CIRCULAR",
                extraction_quality="VERBATIM_CIRCULAR_SLICE",
                is_secondary=1,
                meta={"memo": "CCRA.3/6216/08A", "go": "G.O.Ms.No. 1481", "applies_to_agpas_under": "2007-12-03 onwards"},
            )
            curated_extra += 1

        # Tag obsolete pre-2014 Dairy 2010 Transfer Duty (2%-3% / OFHYD) tables as superseded
        rows_td_2010 = conn.execute(
            "SELECT id, content, effective_from, effective_to, metadata_json FROM legal_provisions "
            "WHERE content LIKE '%OFHYD%' OR (lower(content) LIKE '%rate of%transfer duty%' AND content LIKE '%2%%')"
        ).fetchall()
        td_tagged = 0
        for row_td in rows_td_2010:
            meta_td = json.loads(row_td["metadata_json"]) if row_td["metadata_json"] else {}
            meta_td["superseded"] = True
            meta_td["superseded_by"] = "Post-2014 AP Transfer Duty Schedule (1.5% Standard / 0.5% GP Relative Gift; G.O.Ms.No. 463)"
            conn.execute(
                "UPDATE legal_provisions SET effective_from=COALESCE(effective_from, '2005-01-01'), effective_to='2014-11-25', metadata_json=? WHERE id=?",
                (json.dumps(meta_td, ensure_ascii=False), row_td["id"]),
            )
            td_tagged += 1

        conn.commit()
        return {
            "dotted_curated": 1,
            "go395_curated": 1,
            "curated_extra": curated_extra,
            "go1129_tagged": tagged_count,
            "go1129_effective_to_set": dated_count,
            "stale_td_2010_tagged": td_tagged,
        }
    finally:
        conn.close()


if __name__ == "__main__":
    print(json.dumps(curate_source_staging(), indent=2))
