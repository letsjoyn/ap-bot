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
        ("Through Notification issued in G.O.Ms.No. 395", "Article 29 (Gift)", 450),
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

        conn.commit()
        return {
            "dotted_curated": 1,
            "go395_curated": 1,
            "go1129_tagged": tagged_count,
            "go1129_effective_to_set": dated_count,
        }
    finally:
        conn.close()


if __name__ == "__main__":
    print(json.dumps(curate_source_staging(), indent=2))
