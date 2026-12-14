"""
Regression tests for final hardening pass (Parts 1 & 2):
1. Live SQL-driven Marriage fees & Gift/GPA/Family Settlement clarifications (zero hardcoded fee tables).
2. Clean ANSWER_PROMPT without cheat-sheet prompt stuffing + full Stage 7 RAG recall.
3. Gemini + Stage 7 RAG routing for legal prose queries (including reverse polarity) instead of static bypasses.
4. Multi-turn session slot carryover + POST /api/chat/reset clearing state.
5. Exchange Deed (Art. 27, max value) and Release/Closure of DOTD (05_05 / 05_04 vs 02_08).
6. Registration Act RAG gaps: Sec. 17(1)(d) AP Act 4 of 1999 (11-month lease) & Sec. 72 Refusal Appeal (30 days).
7. Current Transfer Duty grounding (1.5% / 0.5%, zero Dairy 2010 2%-3% leak), woman buyer note, & Art. 46 co-parceners Release.
"""
from datetime import date
from decimal import Decimal
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.core.config import SEEDS_DIR
from backend.app.db.models import DutyRate, UserCharge, create_tables
from backend.app.db.seed import seed_all
from backend.app.engine.chatbot_orchestrator import process_chat_message
from backend.app.engine.legal_search import search_legal_knowledge
from backend.app.engine.session_context import clear_session_slots
from backend.app.main import app


@pytest.fixture(scope="module")
def session():
    test_engine = create_engine("sqlite:///:memory:")
    create_tables(test_engine)
    TestingSession = sessionmaker(bind=test_engine)
    sess = TestingSession()
    seed_all(sess, SEEDS_DIR)
    yield sess
    sess.close()


@pytest.fixture
def isolated_session():
    test_engine = create_engine("sqlite:///:memory:")
    create_tables(test_engine)
    TestingSession = sessionmaker(bind=test_engine)
    sess = TestingSession()
    seed_all(sess, SEEDS_DIR)
    yield sess
    sess.close()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


# ---------------------------------------------------------------------------
# Part 1, Item 1: Live SQL-driven Marriage fees & clarifications
# ---------------------------------------------------------------------------

def test_marriage_fees_and_family_comparison_driven_by_live_sql(isolated_session):
    row = (
        isolated_session.query(UserCharge)
        .filter(UserCharge.service_code == "MARRIAGE_REGISTRATION")
        .first()
    )
    assert row is not None
    row.charge_amount = Decimal("750")
    isolated_session.commit()

    marriage = process_chat_message(
        isolated_session,
        "new hindu marriage reg fee, holiday fee and outside office fee?",
    )
    assert marriage.intent in ("RATE_LOOKUP", "USER_CHARGES")
    assert "750" in marriage.reply
    assert "5,000" in marriage.reply

    gift_gp = (
        isolated_session.query(DutyRate)
        .filter(DutyRate.instrument_code == "03_06", DutyRate.verification_status == "VERIFIED")
        .first()
    )
    assert gift_gp is not None
    gift_gp.stamp_duty_value = Decimal("1.25")
    isolated_session.commit()

    fam = process_chat_message(
        isolated_session,
        "when i have to give this land to my mother then? how much",
    )
    assert fam.intent == "LEGAL_QUERY"
    assert "1.25%" in fam.reply


# ---------------------------------------------------------------------------
# Part 1, Item 2: ANSWER_PROMPT free of cheat-sheet facts + RAG recall
# ---------------------------------------------------------------------------

def test_answer_prompt_has_no_cheat_sheet_facts_and_rag_retrieves_them():
    from backend.app.engine.gemini_agent import ANSWER_PROMPT

    for forbidden in (
        "S2/24212/2000",
        "S1/24755/71",
        "brother's wife",
        "G.O.Ms.No. 581",
        "04_01",
    ):
        assert forbidden not in ANSWER_PROMPT

    res_56 = search_legal_knowledge(
        "Is brother's wife / sister-in-law eligible for concessional gift under G.O.Ms.No. 395 or Section 56(2)?"
    )
    assert res_56
    combined_56 = " ".join(f"{r.section_or_rule} {r.content}".lower() for r in res_56)
    assert "spouse of the person referred to in clauses (ii) to (vi)" in combined_56 and "vii" in combined_56

    res_fam = search_legal_knowledge(
        "step-mother great-grandchildren Article 49-A family definition exclusions S2/24212/2000 S1/24755/71"
    )
    assert res_fam
    combined_fam = " ".join(f"{r.section_or_rule} {r.content} {r.authority_citation}" for r in res_fam)
    assert "S2/24212/2000" in combined_fam and "S1/24755/71" in combined_fam

    res_dagpa = search_legal_knowledge("G.O.Ms.No. 581 DAGPA adjustable stamp duty 5% 4%")
    assert res_dagpa
    assert "581" in res_dagpa[0].section_or_rule or "581" in res_dagpa[0].content


# ---------------------------------------------------------------------------
# Part 1, Item 3: Gemini routes legal prose through Stage 7 RAG + _synthesize
# ---------------------------------------------------------------------------

def test_gemini_routes_legal_prose_and_reverse_polarity_through_stage7_rag(session, monkeypatch):
    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat

    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="GENERAL"))

    synth_evidences = []

    def fake_synth(client, model, msg, plan, evidence):
        synth_evidences.append((msg, evidence))
        if "mutually" in msg.lower():
            return "Both parties may execute a mutual cancellation deed under Rule 26(i)(k) with consent of both executant and claimant."
        return "Unilateral cancellation by seller alone is prohibited under Rule 26(i)(k) and RC.No.General/Can/18492/2009."

    monkeypatch.setattr(agent, "_synthesize", fake_synth)

    unilateral = run_gemini_chat(
        session,
        "Can the seller unilaterally cancel a registered sale deed without the buyer under Rule 26(i)(k)?",
    )
    assert unilateral.intent == "LEGAL_QUERY"
    assert "Rule 26(i)(k)" in str(synth_evidences[-1][1].get("legal_sources"))
    assert "Unilateral" in unilateral.reply

    mutual = run_gemini_chat(
        session,
        "Can both the seller and buyer mutually cancel a registered sale deed jointly?",
    )
    assert mutual.intent == "LEGAL_QUERY"
    sources_str = str(synth_evidences[-1][1].get("legal_sources"))
    assert "Rule 26(i)(k)" in sources_str
    assert "mutually" in mutual.reply.lower() or "both" in mutual.reply.lower()

    rectif = run_gemini_chat(
        session,
        "Party wants rectification deed changing survey number and boundaries of old sale deed — fresh stamp duty?",
    )
    assert rectif.intent == "LEGAL_QUERY"
    assert len(synth_evidences) == 3
    assert synth_evidences[-1][1].get("legal_sources")


# ---------------------------------------------------------------------------
# Part 2, Item 4: Multi-turn session slot carryover & Reset Chat
# ---------------------------------------------------------------------------

def test_multiturn_slot_carryover_and_api_reset(client):
    sid = "torture-carryover-session"
    clear_session_slots(sid)

    r1 = client.post(
        "/api/chat",
        json={
            "message": "Calculate stamp duty for a 50L flat sale deed in Vijayawada Corporation",
            "use_gemini": False,
            "session_id": sid,
        },
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["intent"] == "CALCULATION_OK"
    assert d1["card_slip"]["instrument_code"] == "01_01"
    assert Decimal(str(d1["card_slip"]["user_charge"])) == Decimal("500")
    total1 = Decimal(str(d1["card_slip"]["total_payable"]))

    r2 = client.post(
        "/api/chat",
        json={
            "message": "what if it has 22 pages?",
            "use_gemini": False,
            "session_id": sid,
        },
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["intent"] == "CALCULATION_OK"
    assert d2["card_slip"]["instrument_code"] == "01_01"
    assert Decimal(str(d2["card_slip"]["user_charge"])) == Decimal("620")
    assert Decimal(str(d2["card_slip"]["total_payable"])) == total1 + Decimal("120")

    r3 = client.post(
        "/api/chat",
        json={
            "message": "and what if it was executed on 10 june 2008 instead?",
            "use_gemini": False,
            "session_id": sid,
        },
    )
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3.get("intent") or True
    assert d3["intent"] == "CALCULATION_OK"
    assert d3["card_slip"]["instrument_code"] == "01_01"
    assert d3["card_slip"]["execution_date"] == "2008-06-10"
    assert "22 sheets" in d3["reply"]
    # 2008 temporal UC rate carries 22 sheets cleanly (₹155 in 2008 schedule vs ₹620 in 2023+ schedule)
    assert Decimal(str(d3["card_slip"]["user_charge"])) == Decimal("155")

    reset_res = client.post("/api/chat/reset", json={"session_id": sid})
    assert reset_res.status_code == 200
    assert reset_res.json()["status"] == "reset"

    r4 = client.post(
        "/api/chat",
        json={
            "message": "what if it has 22 pages?",
            "use_gemini": False,
            "session_id": sid,
        },
    )
    assert r4.status_code == 200
    d4 = r4.json()
    assert d4.get("card_slip") is None or d4["card_slip"]["instrument_code"] != "01_01"


# ---------------------------------------------------------------------------
# Part 2, Item 5: Exchange Deed (Art. 27 max) & DOTD Release (05_05/05_04 vs 02_08)
# ---------------------------------------------------------------------------

def test_exchange_deed_uses_highest_value_and_dotd_release_avoids_02_08(session, monkeypatch):
    ex = process_chat_message(
        session,
        "Calculate stamp duty and fees for exchange deed between two plots worth 45 lakhs and 62 lakhs in Vijayawada Corporation",
    )
    assert ex.intent == "CALCULATION_OK"
    assert ex.card_slip["instrument_code"] == "06_01"
    assert Decimal(str(ex.card_slip["chargeable_value"])) == Decimal("6200000")
    assert "Article 27" in ex.reply

    dotd_terse = process_chat_message(
        session,
        "loan closed, release of deposit of title deeds",
    )
    assert dotd_terse.intent == "CALCULATION_OK"
    assert dotd_terse.card_slip["instrument_code"] == "05_05"
    assert Decimal(str(dotd_terse.card_slip["total_payable"])) == Decimal("1501")

    dotd_rel = process_chat_message(
        session,
        "My home loan is closed. What are the charges for release of deposit of title deeds (MODT discharge)?",
    )
    assert dotd_rel.intent == "CALCULATION_OK"
    assert dotd_rel.card_slip["instrument_code"] == "05_05"
    assert Decimal(str(dotd_rel.card_slip["total_payable"])) == Decimal("1501")

    reconvey = process_chat_message(
        session,
        "Bank executed reconveyance of mortgaged property after loan repayment — charges?",
    )
    assert reconvey.intent == "CALCULATION_OK"
    assert reconvey.card_slip["instrument_code"] == "05_04"
    assert Decimal(str(reconvey.card_slip["total_payable"])) == Decimal("1050")

    # Verify Gemini normalizer also routes both correctly without hitting 02_08
    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat

    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="GENERAL"))
    monkeypatch.setattr(agent, "_synthesize", lambda *args: "")

    g_ex = run_gemini_chat(
        session,
        "Exchange deed of plots worth 45 lakhs and 62 lakhs in Vijayawada",
    )
    assert g_ex.intent == "CALCULATION_OK"
    assert g_ex.card_slip["instrument_code"] == "06_01"
    assert Decimal(str(g_ex.card_slip["chargeable_value"])) == Decimal("6200000")
    assert "Article 27" in g_ex.reply

    g_dotd = run_gemini_chat(
        session,
        "Loan closed, how much for cancellation / release of DOTD?",
    )
    assert g_dotd.intent == "CALCULATION_OK"
    assert g_dotd.card_slip["instrument_code"] == "05_05"
    assert Decimal(str(g_dotd.card_slip["total_payable"])) == Decimal("1501")


# ---------------------------------------------------------------------------
# Part 2, Item 6: Registration Act RAG Gaps (Sec 17(1)(d) & Sec 72 Appeal)
# ---------------------------------------------------------------------------

def test_sec_17_1_d_ap_11_month_lease_and_sec_72_refusal_appeal(session):
    q17 = "Is an 11-month residential lease compulsorily registrable in AP under section 17(1)(d)?"
    rag17 = search_legal_knowledge(q17)
    assert rag17
    assert "17(1)(d)" in rag17[0].section_or_rule
    assert "4 of 1999" in rag17[0].content or "irrespective of" in rag17[0].content.lower()

    chat17 = process_chat_message(session, q17)
    assert chat17.intent == "LEGAL_QUERY"
    assert "compulsorily registrable" in chat17.reply.lower()
    assert "4 of 1999" in chat17.reply

    q72 = "Sub-registrar refused my document under section 71. How many days do I have to appeal to the District Registrar?"
    rag72 = search_legal_knowledge(q72)
    assert rag72
    assert "71-72-73" in rag72[0].section_or_rule
    assert "thirty days" in rag72[0].content.lower() or "30 days" in rag72[0].content.lower()

    chat72 = process_chat_message(session, q72)
    assert chat72.intent == "LEGAL_QUERY"
    assert "30 days" in chat72.reply
    assert "Section 72" in chat72.reply and "Section 73" in chat72.reply
    assert "Matching circular not found" not in chat72.reply


# ---------------------------------------------------------------------------
# Part 2, Item 7: TD Abolition (No 2%-3% Leak), Women Buyer Note, Art. 46 Release
# ---------------------------------------------------------------------------

def test_td_grounding_woman_buyer_note_and_all_coparceners_release(session, monkeypatch):
    q_td = "Did AP abolish transfer duty in March 2026?"
    rag_td = search_legal_knowledge(q_td)
    for r in rag_td:
        assert "dairy 2010" not in (r.source_filename or "").lower()
        assert "2%–3%" not in r.content and "2%-3%" not in r.content and "2% to 3%" not in r.content

    chat_td = process_chat_message(session, q_td)
    assert chat_td.intent == "LEGAL_QUERY"
    assert "1.5%" in chat_td.reply
    assert "0.5%" in chat_td.reply
    assert "2%–3%" not in chat_td.reply and "2%-3%" not in chat_td.reply

    q_woman = "Woman buying a 50L house in Vijayawada Corporation — any stamp duty discount for female buyer?"
    chat_woman = process_chat_message(session, q_woman)
    assert chat_woman.intent == "CALCULATION_OK"
    assert chat_woman.card_slip["instrument_code"] == "01_01"
    assert "Andhra Pradesh offers no gender-based stamp duty concession for women buyers" in chat_woman.reply
    note_idx = chat_woman.reply.index("Andhra Pradesh offers no gender-based stamp duty concession for women buyers")
    table_idx = chat_woman.reply.index("| Fee Head |")
    assert note_idx < table_idx

    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat

    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="GENERAL"))
    monkeypatch.setattr(agent, "_synthesize", lambda *args: "")

    g_woman = run_gemini_chat(session, q_woman)
    assert g_woman.intent == "CALCULATION_OK"
    assert g_woman.card_slip["instrument_code"] == "01_01"
    assert "Andhra Pradesh offers no gender-based stamp duty concession for women buyers" in g_woman.reply

    q_rel = (
        "A release deed is executed by all co-parceners joining without monetary consideration. "
        "Is it a valid Release Deed under Article 46 or a Conveyance per K.V. Subba Rao?"
    )
    rag_rel = search_legal_knowledge(q_rel)
    assert rag_rel
    assert "ART-46" in rag_rel[0].section_or_rule.upper()

    chat_rel = process_chat_message(session, q_rel)
    assert chat_rel.intent == "LEGAL_QUERY"
    assert "Article 46" in chat_rel.reply
    assert "Subba Rao" in chat_rel.reply
    assert "without monetary consideration" in chat_rel.reply.lower()


def test_frontend_wires_chat_session_id_and_reset_endpoint(client):
    html = client.get("/").text
    assert "/api/chat/reset" in html
    assert "igrs_chat_session_id" in html


# ---------------------------------------------------------------------------
# 45-Question Stress-Test Bug Fixes (Carryover, Delay 2-Dates, Lease/Sanitizer, 03_06 Gift)
# ---------------------------------------------------------------------------

def test_carryover_never_hijacks_standalone_tools_or_english_telugu_queries_and_singular_sheet(session):
    sid = "stress-bug1-carryover"
    clear_session_slots(sid)

    t1 = process_chat_message(
        session,
        "Calculate stamp duty for a 50L flat sale deed in Vijayawada Corporation executed on 10 june 2008",
        session_id=sid,
    )
    assert t1.intent == "CALCULATION_OK"
    assert t1.card_slip["execution_date"] == "2008-06-10"

    t2 = process_chat_message(session, "what if it has 1 sheet?", session_id=sid)
    assert t2.intent == "CALCULATION_OK"
    assert "1 sheet)" in t2.reply or "**1 sheet**" in t2.reply
    assert "1 sheets" not in t2.reply

    # Standalone new queries must NOT inherit 2008 date or 1-sheet count
    today_iso = date.today().isoformat()
    t3 = process_chat_message(
        session,
        "my wife is buying a 60 lakh flat in vijayawada corporation",
        session_id=sid,
    )
    assert t3.intent == "CALCULATION_OK"
    assert t3.card_slip["instrument_code"] == "01_01"
    assert t3.card_slip["execution_date"] == today_iso
    assert Decimal(str(t3.card_slip["user_charge"])) == Decimal("500")

    t4 = process_chat_message(
        session,
        "anna 22 lakhs plot konnanu guntur lo stamp duty entha",
        session_id=sid,
    )
    assert t4.intent == "CALCULATION_OK"
    assert t4.card_slip["instrument_code"] == "01_01"
    assert t4.card_slip["execution_date"] == today_iso
    assert Decimal(str(t4.card_slip["user_charge"])) == Decimal("500")

    t5 = process_chat_message(
        session,
        "small dry agricultural bit of 8 cents in municipality with agri land on 2 sides",
        session_id=sid,
    )
    assert t5.intent == "LEGAL_QUERY"
    assert "MV1/34372/92" in t5.reply

    t6 = process_chat_message(
        session,
        "20 lakhs plot in vijayawada 2007 vs now audit check",
        session_id=sid,
    )
    assert t6.intent == "AUDIT_COMPARE"


def test_delay_fine_parses_two_explicit_dates_across_formats(session, monkeypatch):
    q = "document executed on 1 jan 2026 and presented on 15 june 2026, registration fee is 10000. how much delay fine?"
    res = process_chat_message(session, q)
    assert res.intent == "DELAY_FINE"
    assert res.fine_data["status"] == "OK"
    assert res.fine_data["days_late"] == 45
    assert res.fine_data["fine_multiplier"] == 5
    assert Decimal(str(res.fine_data["fine_amount"])) == Decimal("50000")
    assert "2026-01-01" in res.reply and "2026-06-15" in res.reply

    q_rev = "document presented on 15-06-2026 after being executed on 01-01-2026, registration fee is 10000. delay fine?"
    res_rev = process_chat_message(session, q_rev)
    assert res_rev.intent == "DELAY_FINE"
    assert res_rev.fine_data["fine_multiplier"] == 5
    assert Decimal(str(res_rev.fine_data["fine_amount"])) == Decimal("50000")

    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat

    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="GENERAL"))
    g_res = run_gemini_chat(session, q)
    assert g_res.intent == "DELAY_FINE"
    assert g_res.fine_data["fine_multiplier"] == 5
    assert Decimal(str(g_res.fine_data["fine_amount"])) == Decimal("50000")


def test_lease_refundable_deposit_routing_and_reply_sanitizer(session, monkeypatch):
    from backend.app.engine.chatbot_orchestrator import _sanitize_user_reply

    q_lease = "lease deed for 5 years with monthly rent 25000 and refundable security deposit 150000"
    res = process_chat_message(session, q_lease)
    assert res.intent in ("NEED_CLARIFICATION", "CALCULATION_OK")
    assert "AAR is ₹3,00,000.00" in res.reply
    assert "Refundable Security Deposit" in res.reply
    assert "₹0.00" in res.reply
    assert "Evidence record only." not in res.reply

    raw_leak = (
        "Answer header.\nEvidence record only. Do not treat as approved law/rate: "
        "authority=SECONDARY_COMPILATION_UNVERIFIED; source review=PENDING_REVIEW; "
        "provision review=PENDING_REVIEW; extraction=TEXT_LAYER; temporal status=DATE_WINDOW_UNKNOWN.\nNext line."
    )
    sanitized = _sanitize_user_reply(raw_leak)
    assert "Evidence record only." not in sanitized
    assert "authority=" not in sanitized
    assert "PENDING_REVIEW" not in sanitized

    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat

    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="LEGAL_QUERY", search_query="lease security deposit"))
    monkeypatch.setattr(agent, "_synthesize", lambda *args: raw_leak)
    g_lease = run_gemini_chat(session, q_lease)
    assert "AAR is ₹3,00,000.00" in g_lease.reply
    assert "Refundable Security Deposit" in g_lease.reply
    assert "Evidence record only." not in g_lease.reply


def test_urban_relative_gift_03_06_and_gp_03_05_carryover_flow(session, monkeypatch):
    sid = "stress-bug4-gift"
    clear_session_slots(sid)

    r1 = process_chat_message(session, "gift deed of 25 lakhs to daughter in guntur", session_id=sid)
    assert r1.intent == "CALCULATION_OK"
    assert r1.card_slip["instrument_code"] == "03_06"
    assert r1.card_slip["area_type"] == "MUNICIPAL_CORP"
    assert Decimal(str(r1.card_slip["stamp_duty"])) == Decimal("50000")
    assert Decimal(str(r1.card_slip["transfer_duty"])) == Decimal("37500")
    assert Decimal(str(r1.card_slip["total_payable"])) == Decimal("98000")

    r2 = process_chat_message(session, "what if it is in a gram panchayat instead?", session_id=sid)
    assert r2.intent == "CALCULATION_OK"
    assert r2.card_slip["instrument_code"] == "03_05"
    assert r2.card_slip["area_type"] == "GRAM_PANCHAYAT"
    assert Decimal(str(r2.card_slip["transfer_duty"])) == Decimal("12500")
    assert Decimal(str(r2.card_slip["total_payable"])) == Decimal("73000")

    r3 = process_chat_message(session, "what if it has 16 pages?", session_id=sid)
    assert r3.intent == "CALCULATION_OK"
    assert r3.card_slip["instrument_code"] == "03_05"
    assert Decimal(str(r3.card_slip["user_charge"])) == Decimal("560")

    # Verify Gemini path also resolves 03_06 cleanly + saves session_id for follow-up GP switch
    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat

    sid_g = "stress-bug4-gift-gemini"
    clear_session_slots(sid_g)
    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="LEGAL_QUERY"))
    monkeypatch.setattr(agent, "_synthesize", lambda *args: "")

    g1 = run_gemini_chat(session, "gift deed of 25 lakhs to daughter in guntur", session_id=sid_g)
    assert g1.intent == "CALCULATION_OK"
    assert g1.card_slip["instrument_code"] == "03_06"
    assert Decimal(str(g1.card_slip["transfer_duty"])) == Decimal("37500")

    g2 = run_gemini_chat(session, "what if it is in a gram panchayat instead?", session_id=sid_g)
    assert g2.intent == "CALCULATION_OK"
    assert g2.card_slip["instrument_code"] == "03_05"
    assert Decimal(str(g2.card_slip["transfer_duty"])) == Decimal("12500")


def test_standalone_user_charges_vs_full_deed_rate_lookup_breakdown(session, monkeypatch):
    # Standalone user charges still use USER_CHARGES fast-path
    uc1 = process_chat_message(session, "user charges for 15 pages")
    assert uc1.intent == "USER_CHARGES"
    assert "₹550.00" in uc1.reply

    uc2 = process_chat_message(session, "CARD scanning charges")
    assert uc2.intent == "USER_CHARGES"
    assert "₹500.00" in uc2.reply

    # Combined duty + RF + user charges skips standalone fast-path and shows full 01_01 rate breakdown
    q_combo = "sale deed ki duty + RF + user charges separate ga cheppu"
    res = process_chat_message(session, q_combo)
    assert res.intent == "RATE_LOOKUP"
    assert "01_01" in res.reply
    assert "5.0000%" in res.reply
    assert "1.5000%" in res.reply
    assert "1.0000%" in res.reply
    assert "₹500.00" in res.reply and "up to 10 sheets" in res.reply

    # Verify Gemini RATE_LOOKUP also shows SD (5%), TD (1.5%), RF (1%), and CARD User Charges (₹500)
    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat

    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="LOCAL_TOOL"))
    monkeypatch.setattr(agent, "_synthesize", lambda *args: pytest.fail("rate lookup should return deterministic rate block"))

    g_res = run_gemini_chat(session, q_combo)
    assert g_res.intent == "RATE_LOOKUP"
    assert "01_01" in g_res.reply
    assert "5.0000%" in g_res.reply
    assert "1.5000%" in g_res.reply
    assert "1.0000%" in g_res.reply
    assert "₹500.00" in g_res.reply and "up to 10 sheets" in g_res.reply


def test_relative_gift_rate_lookup_filters_out_nonrelative_5pct_and_includes_rule_prose(session, monkeypatch):
    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat

    q = "When i am giving my land to wife what rule and percentages will be applicable"

    def _assert_relative_reply(res):
        assert res.intent == "RATE_LOOKUP"
        assert "03_05" in res.reply and "03_06" in res.reply
        assert "03_01" not in res.reply and "03_07" not in res.reply
        assert "5.0000%" not in res.reply
        assert "56(2)" in res.reply
        assert "Art. 29" in res.reply
        assert "2% SD" in res.reply
        assert "0.5000%" in res.reply and "1.5000%" in res.reply
        assert "₹500.00" in res.reply
        # Rule explanation appears above the markdown table
        assert res.reply.index("56(2)") < res.reply.index("|")

    # 1. Orchestrator deterministic path
    orch_res = process_chat_message(session, q)
    _assert_relative_reply(orch_res)
    orch_table = orch_res.reply[orch_res.reply.index("|"):]
    assert "Gram Panchayat" in orch_table and "Municipal Corp / Urban" in orch_table

    # 2. Area-specific relative gift filters strictly to single jurisdiction code (GP vs Urban)
    gp_res = process_chat_message(session, "gift to daughter in gram panchayat what rule and percentages apply")
    assert gp_res.intent == "RATE_LOOKUP"
    assert "03_05" in gp_res.reply and "03_01" not in gp_res.reply and "03_07" not in gp_res.reply and "03_06" not in gp_res.reply
    assert "Gram Panchayat" in gp_res.reply
    assert "56(2)" in gp_res.reply and gp_res.reply.index("56(2)") < gp_res.reply.index("|")

    # 3. Gemini path even when planner pre-populates all 4 gift codes or guesses MUNICIPAL_CORP
    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    monkeypatch.setattr(agent, "_synthesize", lambda *args: pytest.fail("rate lookup with rule+percentages should stay deterministic"))

    for mock_plan in (
        ChatPlan(intent="RATE_LOOKUP", instrument_codes=["03_01", "03_05", "03_06", "03_07"], jurisdiction="MUNICIPAL_CORP"),
        ChatPlan(intent="GENERAL"),
    ):
        monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args, p=mock_plan: p)
        g_res = run_gemini_chat(session, q)
        _assert_relative_reply(g_res)
        assert "03_05 — Art. 29 (Gram Panchayat)" in g_res.reply
        assert "03_06 — Art. 29 (Municipal Corp / Urban)" in g_res.reply

    # 4. Area-specific Gemini path restricts strictly to GP (03_05) or Urban (03_06)
    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="RATE_LOOKUP", instrument_codes=["03_01", "03_05", "03_06", "03_07"]))
    g_gp = run_gemini_chat(session, "gift to son in gram panchayat percentages")
    assert g_gp.intent == "RATE_LOOKUP"
    assert "03_05 — Art. 29 (Gram Panchayat)" in g_gp.reply
    assert "03_06" not in g_gp.reply and "03_01" not in g_gp.reply and "03_07" not in g_gp.reply

    g_urb = run_gemini_chat(session, "gift to husband in guntur percentages")
    assert g_urb.intent == "RATE_LOOKUP"
    assert "03_06 — Art. 29 (Municipal Corp / Urban)" in g_urb.reply
    assert "03_05" not in g_urb.reply and "03_01" not in g_urb.reply and "03_07" not in g_urb.reply


def test_five_routing_edge_cases_will_mortgage_nonrel_gift_broad_pct_and_uc_guard(session, monkeypatch):
    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat

    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    supported = agent._supported_codes(session)

    # 1. Will registration resolves to Book 3 (20_01) while auxiliary "will" stays ignored
    assert agent._infer_instrument_codes("When i am giving my land to wife what rule will be applicable", supported) == ["03_05", "03_06"]
    assert agent._infer_instrument_codes("How much stamp duty and registration fee for registering a Will in AP?", supported) == ["20_01"]
    assert agent._infer_instrument_codes("What is the registration fee for a codicil?", supported) == ["20_03"]

    q_will = "How much stamp duty and registration fee for registering a Will in AP?"
    w_orch = process_chat_message(session, q_will)
    assert w_orch.intent == "CALCULATION_OK"
    assert w_orch.card_slip["instrument_code"] == "20_01"
    assert Decimal(str(w_orch.card_slip["stamp_duty"])) == Decimal("0")
    assert Decimal(str(w_orch.card_slip["registration_fee"])) == Decimal("1000")
    assert Decimal(str(w_orch.card_slip["user_charge"])) == Decimal("100")
    assert Decimal(str(w_orch.card_slip["total_payable"])) == Decimal("1100")

    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="LEGAL_QUERY"))
    monkeypatch.setattr(agent, "_synthesize", lambda *args: "Book 3 Will charges summary.")
    w_gem = run_gemini_chat(session, q_will)
    assert w_gem.intent == "CALCULATION_OK"
    assert w_gem.card_slip["instrument_code"] == "20_01"
    assert Decimal(str(w_gem.card_slip["total_payable"])) == Decimal("1100")

    # 2. Mortgage with vs without possession comparison returns both 02_01 and 02_02 side-by-side
    q_mort = "What are the percentages for mortgage without possession vs mortgage with possession?"
    m_orch = process_chat_message(session, q_mort)
    assert m_orch.intent == "RATE_LOOKUP"
    assert "02_01" in m_orch.reply and "02_02" in m_orch.reply
    assert "2.0000%" in m_orch.reply and "0.5000%" in m_orch.reply

    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="RATE_LOOKUP"))
    monkeypatch.setattr(agent, "_synthesize", lambda *args: pytest.fail("mortgage comparison stays deterministic"))
    m_gem = run_gemini_chat(session, q_mort)
    assert m_gem.intent == "RATE_LOOKUP"
    assert "02_01" in m_gem.reply and "02_02" in m_gem.reply
    assert "Mortgage with Possession" in m_gem.reply and "Mortgage without Possession" in m_gem.reply

    # 3. Non-relative gift (friend / non-relative) filters strictly to 5% codes (03_01/03_07) and excludes 03_05/03_06
    q_nonrel = "If I gift a house to my friend (non-relative), what percentages apply?"
    nr_orch = process_chat_message(session, q_nonrel)
    assert nr_orch.intent == "RATE_LOOKUP"
    assert "03_07" in nr_orch.reply and "5.0000%" in nr_orch.reply
    assert "03_05" not in nr_orch.reply and "03_06" not in nr_orch.reply

    nr_gem = run_gemini_chat(session, q_nonrel)
    assert nr_gem.intent == "RATE_LOOKUP"
    assert ("03_01" in nr_gem.reply or "03_07" in nr_gem.reply) and "5.0000%" in nr_gem.reply
    assert "03_05" not in nr_gem.reply and "03_06" not in nr_gem.reply

    # 4a. Multi-deed overview returns populated active schedule table including Lease & Will
    for q_sched in ("Tell 10 deeds percentages", "list major deed rates"):
        s_orch = process_chat_message(session, q_sched)
        assert s_orch.intent == "DEED_SCHEDULE"
        assert "01_01" in s_orch.reply and "LEASE" in s_orch.reply and "20_01" in s_orch.reply

        monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="RATE_LOOKUP"))
        s_gem = run_gemini_chat(session, q_sched)
        assert s_gem.intent == "DEED_SCHEDULE"
        assert "01_01" in s_gem.reply and "LEASE" in s_gem.reply and "20_01" in s_gem.reply

    # 4b. Conceptual query merely containing "percentages" routes to RAG/LLM advisory, never RATE_NOT_FOUND or DEED_SCHEDULE
    q_concept = "So central government yells the percentages of taxes to people of the AP"
    c_orch = process_chat_message(session, q_concept)
    assert c_orch.intent in ("LEGAL_QUERY", "LEGAL_NOT_FOUND")
    assert c_orch.intent != "DEED_SCHEDULE"

    synth_calls = []
    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="RATE_LOOKUP"))
    monkeypatch.setattr(agent, "_synthesize", lambda *args: synth_calls.append(args) or "Statutory advisory grounded in RAG.")
    c_gem = run_gemini_chat(session, q_concept)
    assert c_gem.intent != "RATE_NOT_FOUND"
    assert c_gem.intent == "LEGAL_QUERY"
    assert synth_calls

    # 5. Combined duty + RF + user charges bypasses standalone UC fast-path (both "duty" and plural "fees + user charges")
    for q_comb in (
        "sale deed ki duty + RF + user charges separate ga cheppu",
        "sale deed stamp duties, registration fees and user charges",
    ):
        cb_orch = process_chat_message(session, q_comb)
        assert cb_orch.intent == "RATE_LOOKUP"
        assert "01_01" in cb_orch.reply and "5.0000%" in cb_orch.reply and "₹500.00" in cb_orch.reply


def test_15_demo_prompts_and_compound_advisory_fixes(session, monkeypatch):
    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat

    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="GENERAL", sheet_count=1))
    monkeypatch.setattr(agent, "_synthesize", lambda *args: "Executive summary.")

    # 1. Family site registration without rupee amount routes to 03_02/03_05/03_06 + process (never 01_01 sale)
    for runner, sid in ((process_chat_message, "demo15_o"), (run_gemini_chat, "demo15_g")):
        clear_session_slots(sid)
        r1 = runner(
            session,
            "I want to register my site for my 2 kids, one daughter and one son, what are the charges and the process?",
            session_id=sid,
        )
        assert r1.intent == "LEGAL_QUERY"
        assert "03_02" in r1.reply and "03_05" in r1.reply and "03_06" in r1.reply
        assert "01_01" not in r1.reply
        assert "Step-by-Step AP Registration Process" in r1.reply

        # 2 & 3. Anantapur gift 28L -> 03_06 (₹1,08,500) + carryover GP -> 03_05 (₹80,500, 10 sheets NOT 1 sheet)
        r2 = runner(
            session,
            "My site is located in Anantapur, total value is 28 lakhs and I want to give 60 percent to son and 40 percent to daughter, what are the stamp charges as per AP govt?",
            session_id=sid,
        )
        assert r2.intent == "CALCULATION_OK"
        assert r2.card_slip["instrument_code"] == "03_06"
        assert Decimal(str(r2.card_slip["total_payable"])) == Decimal("108500")
        assert "03_02" in r2.reply  # Counter tip for Family Settlement savings

        r3 = runner(session, "gram panchayat", session_id=sid)
        assert r3.intent == "CALCULATION_OK"
        assert r3.card_slip["instrument_code"] == "03_05"
        assert Decimal(str(r3.card_slip["total_payable"])) == Decimal("80500")
        assert "10 sheets" in r3.reply and "1 sheet" not in r3.reply

        # 4. Tenglish prefix consideration ("22 lakh consideration") vs MV 25L picks 25L (₹1,88,000) on both engines
        r4 = runner(
            session,
            "22 lakh consideration but MV 25 lakh undi guntur urban lo, sale deed total charges entha?",
            session_id=sid,
        )
        assert r4.intent == "CALCULATION_OK"
        assert Decimal(str(r4.card_slip["chargeable_value"])) == Decimal("2500000")
        assert Decimal(str(r4.card_slip["total_payable"])) == Decimal("188000")

        # 7. Dual DOTD loan creation + release returns both 02_08 (₹30,100) and 05_05 (₹1,501)
        r7 = runner(
            session,
            "What are the stamp duty and registration fee for a bank home loan Deposit of Title Deeds of 50 lakhs, and what are the charges for DOTD release?",
            session_id=sid,
        )
        assert r7.intent == "CALCULATION_OK"
        assert "30,100" in r7.reply and "1,501" in r7.reply

        # 8. Hyphenated 5-year commercial lease parses 60 months & exempts refundable deposit
        r8 = runner(
            session,
            "Calculate stamp duty and registration fee for a 5-year commercial shop lease in Tirupati with monthly rent of ₹40,000 and a purely refundable security deposit of ₹2,00,000",
            session_id=sid,
        )
        assert r8.intent == "CALCULATION_OK"
        assert Decimal(str(r8.card_slip["total_payable"])) == Decimal("5380")

        # 9. Pre-2014 GP lookup without flat/plot gives exact GP Plot (₹2,09,155) & Flat (₹1,65,155) alternatives
        r9 = runner(
            session,
            "What were the sale deed charges in a gram panchayat on 10 June 2008 for 22 lakhs and 22 pages?",
            session_id=sid,
        )
        assert r9.intent == "NEED_CLARIFICATION"
        assert "2,09,155" in r9.reply and "1,65,155" in r9.reply

        # 10. Delay fine with sale deed value ("20 lakhs") derives 1% RF (₹20,000) -> 5x penalty ₹1,00,000 (not ₹1 Crore!)
        r10 = runner(
            session,
            "A sale deed of 20 lakhs was executed 6 months ago and is presented for registration today. What is the delay penalty and who has condonation power?",
            session_id=sid,
        )
        assert r10.intent == "DELAY_FINE"
        assert Decimal(str(r10.fine_data["proper_rf"])) == Decimal("20000")
        assert Decimal(str(r10.fine_data["fine_amount"])) == Decimal("100000")

        # 11-14. Compound dual prompts answer BOTH halves with a numbered summary
        r11 = runner(
            session,
            "Convert 8 cents into square yards and square feet, and tell me whether an 8-cent agricultural land sale is valued at acre rate or house-site sq. yard rate in AP.",
            session_id=sid,
        )
        assert r11.intent == "LEGAL_QUERY"
        assert "387.20" in r11.reply and "MV1/34372/92" in r11.reply

        r12 = runner(
            session,
            "Is there any stamp duty discount for women buyers in AP, and how do I check if a survey number is under Section 22-A prohibited list?",
            session_id=sid,
        )
        assert r12.intent == "LEGAL_QUERY"
        assert "No gender-based Stamp Duty concession" in r12.reply and "registration.ap.gov.in" in r12.reply

        r13 = runner(
            session,
            "Is an 11-month residential lease compulsorily registrable in AP, and can a seller unilaterally cancel a registered sale deed?",
            session_id=sid,
        )
        assert r13.intent == "LEGAL_QUERY"
        assert "17(1)(d)" in r13.reply and "26(i)(k)" in r13.reply

        r14 = runner(
            session,
            "Should Aadhaar numbers be scanned into the permanent registration record, and what is the deduction if an unused e-challan is refunded?",
            session_id=sid,
        )
        assert r14.intent == "LEGAL_QUERY"
        assert "G1/8686/2015" in r14.reply and "Rule 185" in r14.reply and "10%" in r14.reply


def test_universal_summary_first_and_gemini_503_model_fallback(session, monkeypatch):
    """Every prompt starts on Line 1 with a conversational summary above tables/headings, and Gemini retries 503s."""
    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat

    # 1. Universal Line-1 summary-first across all core deterministic intents
    prompts = [
        "hello",
        "sale deed 25 lakhs guntur urban",
        "Sale deed percentages in Guntur",
        "What are the percentages for mortgage without possession vs mortgage with possession?",
        "document executed on 1 jan 2026 and presented on 15 june 2026, registration fee is 10000. how much delay fine?",
        "commercial lease for 5 years at 40k monthly rent",
        "lease deed estimate",
        "partition deed charges",
        "convert 5 cents to sq yards",
        "difference between rule 61 and rule 71 enquiry",
        "check survey 99999 in mangalagiri",
        "user charges for 15 pages",
        "stamp duty in hyderabad telangana",
        "Tell 10 deeds percentages",
    ]
    for prompt in prompts:
        res = process_chat_message(session, prompt)
        first_line = res.reply.lstrip().splitlines()[0]
        assert not first_line.startswith("### "), f"{prompt!r} started with heading: {first_line!r}"
        assert not first_line.startswith("|"), f"{prompt!r} started with table: {first_line!r}"
        if prompt == "hello":
            assert first_line.startswith("Hi! Welcome to **AP Registration & Stamps Advisory**")
        else:
            assert any(
                first_line.startswith(prefix)
                for prefix in ("**Direct Answer", "**Direct Verdict", "**Note:", "> **Note:", "Exchange")
            ), f"{prompt!r} lacked summary on Line 1: {first_line!r}"
        if "\n|" in res.reply:
            assert res.reply.index("Direct Answer") < res.reply.index("\n|"), f"{prompt!r} table preceded summary"

    # 1b. Platform overview questions explain how the system works instead of returning generic Hi greeting
    for overview_q in ("what is this website about", "how does this website work", "how it works"):
        ov = process_chat_message(session, overview_q)
        assert "Zero-LLM-Math Duty Engine" in ov.reply and "Hybrid Legal RAG" in ov.reply
        g_ov = run_gemini_chat(session, overview_q)
        assert "Zero-LLM-Math Duty Engine" in g_ov.reply and "Hybrid Legal RAG" in g_ov.reply

    # 2. Gemini RATE_LOOKUP also puts SQL-grounded Direct Answer above Applicable rates table
    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="HISTORICAL_COMPARISON"))
    monkeypatch.setattr(agent, "_synthesize", lambda *args: pytest.fail("rate-only must stay deterministic"))
    r_rate = run_gemini_chat(session, "Sale deed rates in Visakhapatnam Corporation on 10-03-2009 vs today: SD, TD, RF?")
    assert r_rate.intent == "RATE_LOOKUP"
    assert r_rate.reply.lstrip().startswith("**Direct Answer:**")
    assert r_rate.reply.index("**Direct Answer:**") < r_rate.reply.index("### Applicable rates")

    # 3. Simulated google.genai 503 UNAVAILABLE triggers fallback to gemini-3.1-flash-lite
    FakeServerError = type("ServerError", (Exception,), {"__module__": "google.genai.errors"})
    seen_plan_models: list[str] = []
    seen_synth_models: list[str] = []

    def flaky_plan(client, message, model_name, codes):
        seen_plan_models.append(model_name)
        if model_name == "gemini-3.5-flash-lite":
            raise FakeServerError("503 UNAVAILABLE. This model is currently experiencing high demand.")
        return ChatPlan(intent="LEGAL_QUERY", search_query="cancellation registered sale deed Rule 26")

    def flaky_synth(client, model_name, message, plan, evidence):
        seen_synth_models.append(model_name)
        return "### Summary Heading\n\n**Direct Answer:** A registered sale deed cannot be cancelled unilaterally under AP Rule 26(i)(k).\n\n- Both executant and claimant must join."

    monkeypatch.setattr(agent, "_plan_with_gemini", flaky_plan)
    monkeypatch.setattr(agent, "_synthesize", flaky_synth)
    res_503 = run_gemini_chat(
        session,
        "Can a seller unilaterally cancel a registered sale deed under Rule 26(i)(k)?",
        model_name="gemini-3.5-flash-lite",
    )
    assert seen_plan_models == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
    assert seen_synth_models == ["gemini-3.1-flash-lite"]
    assert res_503.reply.lstrip().startswith("**Direct Answer:**")

    # 4. Non-Google local RuntimeError does NOT retry other models and keeps readable human summary fallback
    seen_non_google: list[str] = []

    def bad_synth(client, model_name, message, plan, evidence):
        seen_non_google.append(model_name)
        raise RuntimeError("empty")

    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="CALCULATION", instrument_codes=["01_01"], jurisdiction="MUNICIPAL_CORP", amount_rupees="2500000"))
    monkeypatch.setattr(agent, "_synthesize", bad_synth)
    res_rt = run_gemini_chat(session, "Sale deed 25 lakhs Guntur Urban", model_name="gemini-3.5-flash-lite")
    assert seen_non_google == ["gemini-3.5-flash-lite"]
    assert res_rt.intent == "CALCULATION_OK"
    assert res_rt.reply.lstrip().startswith("**Direct Answer:** For **Sale of Immovable Property** (`01_01`)")

    # 5. Multi-turn carryover via run_gemini_chat MUST also start on Line 1 with Direct Answer above headings
    sid_gemini_carry = "summary_first_carry_1"
    turn_gift = run_gemini_chat(
        session,
        "My site is located in Anantapur, total value is 28 lakhs and I want to give 60 percent to son and 40 percent to daughter, what are the stamp charges as per AP govt?",
        session_id=sid_gemini_carry,
    )
    assert turn_gift.intent == "CALCULATION_OK"
    assert turn_gift.reply.lstrip().splitlines()[0].startswith(("**Direct Answer", "**Note:", "Counter"))
    turn_gp = run_gemini_chat(session, "gram panchayat", session_id=sid_gemini_carry)
    assert turn_gp.intent == "CALCULATION_OK"
    assert turn_gp.reply.lstrip().startswith("**Direct Answer:**")
    assert turn_gp.reply.index("**Direct Answer:**") < turn_gp.reply.index("### Updated Calculation:")


def test_jurisdiction_clarification_out_of_state_priority_and_ap_city_followup(session, monkeypatch):
    """Verify jurisdiction questions don't override slots, out-of-state stops before carryover, and 1-word AP cities recalculate."""
    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat

    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    monkeypatch.setattr(agent, "_synthesize", lambda *args: "")

    for idx, runner in enumerate((process_chat_message, run_gemini_chat)):
        sid = f"carry_3bugs_{idx}"
        if runner is run_gemini_chat:
            monkeypatch.setattr(
                agent,
                "_plan_with_gemini",
                lambda *args: ChatPlan(
                    intent="CALCULATION",
                    instrument_codes=["03_06"],
                    jurisdiction="MUNICIPAL_CORP",
                    amount_rupees="2800000",
                ),
            )

        # Turn 1: Anantapur ₹28L relative gift -> 03_06 (₹1,08,500.00)
        t1 = runner(
            session,
            "My site is located in Anantapur, total value is 28 lakhs and I want to give 60 percent to son and 40 percent to daughter, what are the stamp charges as per AP govt?",
            session_id=sid,
        )
        assert t1.intent == "CALCULATION_OK"
        assert t1.card_slip is not None
        assert Decimal(str(t1.card_slip["total_payable"])) == Decimal("108500")

        # Bug 1: Asking "is it municipality or gram panchayat" clarifies rules for Anantapur without emitting a slip or switching to GP
        for q_clarify in ("is it municipality or gram panchayat", "municipality or panchayat?", "which jurisdiction applies"):
            t2 = runner(session, q_clarify, session_id=sid)
            assert t2.intent == "NEED_CLARIFICATION", q_clarify
            assert t2.card_slip is None
            assert "Anantapur" in t2.reply
            assert "1.5%" in t2.reply and "0.5%" in t2.reply

        # Switch explicitly to gram panchayat (03_05 -> ₹80,500), then ensure out-of-state still preserves AP memory
        t_gp = runner(session, "gram panchayat", session_id=sid)
        assert t_gp.intent == "CALCULATION_OK"
        assert t_gp.card_slip["instrument_code"] == "03_05"
        assert Decimal(str(t_gp.card_slip["total_payable"])) == Decimal("80500")

        # Bug 2: "my site is hyderabd" (typo + "site" token) hits OUT_OF_SCOPE before carryover, no Check-Slip emitted
        for out_q in ("my site is hyderabd", "warangal", "bengaluru", "chennai"):
            t3 = runner(session, out_q, session_id=sid)
            assert t3.intent == "OUT_OF_SCOPE", out_q
            assert t3.card_slip is None

        # Bug 3: One-word AP city spelling variants ("vishakapatnam", "vijayawada", "guntur", "tirupathi") recalculate 03_06 cleanly
        for city_q in ("vishakapatnam", "visakhapatnam", "vijayawada", "guntur", "tirupathi", "anantapuramu"):
            t4 = runner(session, city_q, session_id=sid)
            assert t4.intent == "CALCULATION_OK", city_q
            assert t4.card_slip is not None
            assert t4.card_slip["instrument_code"] == "03_06"
            assert t4.card_slip["area_type"] == "MUNICIPAL_CORP"
            assert Decimal(str(t4.card_slip["total_payable"])) == Decimal("108500")


def test_cousin_exclusion_gpa_dual_and_sale_agmt_vs_agpa(session, monkeypatch):
    """Verify cousin exclusion from Sec. 56(2) 2% gift, Family vs Sale-Power GPA dual lookup, and 01_02 vs 01_11 RF comparison."""
    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat

    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="GENERAL"))
    monkeypatch.setattr(agent, "_synthesize", lambda *args: pytest.fail("deterministic path should not call LLM synthesis"))

    q_cousin = "naa cousin brother ki house gift chesthe 2 percent sd vastada leka 5 percent aa"
    q_gpa_dual = "nanna ki gpa ivvadaniki vs friend ki sale power tho gpa ivvadaniki sd and rf entha"
    q_agmt_agpa = "1.5 crore property ki sale agreement with possession vs agpa rendu ki rf difference entha"

    for runner in (process_chat_message, run_gemini_chat):
        # 1. Cousin gift excludes brother match from Sec. 56(2) -> classifies as non-relative 5% SD (03_07/03_01)
        c_res = runner(session, q_cousin)
        assert c_res.intent == "RATE_LOOKUP"
        assert ("03_07" in c_res.reply or "03_01" in c_res.reply) and "5.0000%" in c_res.reply
        assert "03_05" not in c_res.reply and "03_06" not in c_res.reply
        assert "56(2)" in c_res.reply and "G.O.Ms.No. 395" in c_res.reply
        assert "NOT 2%" in c_res.reply or "not qualify" in c_res.reply.lower()

        # Verify own brother still resolves as qualifying Sec. 56(2) relative (2% SD)
        own_bro = runner(session, "own brother ki house gift percentages entha")
        assert own_bro.intent == "RATE_LOOKUP"
        assert "03_05" in own_bro.reply and "03_06" in own_bro.reply and "03_07" not in own_bro.reply

        # Verify cousin gift with amount calculates 03_07 (5% SD) cleanly without defaulting to 03_06 (2%)
        c_amt = runner(session, "gift deed of 25 lakhs to cousin sister in guntur")
        assert c_amt.intent == "CALCULATION_OK"
        assert c_amt.card_slip["instrument_code"] == "03_07"
        assert c_amt.card_slip["stamp_duty_rate"] == "5.0000%"

        # 2. Family GPA (09_05) vs Power-to-Sell GPA (09_04) side-by-side
        g_res = runner(session, q_gpa_dual)
        assert g_res.intent == "RATE_LOOKUP"
        assert "09_05" in g_res.reply and "09_04" in g_res.reply
        assert "1,000" in g_res.reply and ("1%" in g_res.reply or "1.0000%" in g_res.reply)
        assert "20,000" in g_res.reply

        # 3. 1.5 Cr Sale Agreement with Possession (01_02) vs AGPA (01_11) RF comparison
        a_res = runner(session, q_agmt_agpa)
        assert a_res.intent == "CALCULATION_OK"
        assert a_res.card_slip is not None
        assert "01_02" in a_res.reply and "01_11" in a_res.reply
        assert "20,000.00" in a_res.reply and "2,000.00" in a_res.reply
        assert "18,000.00" in a_res.reply
        assert "6,00,000.00" in a_res.reply and "7,50,000.00" in a_res.reply

        # Zero-amount comparison also shows both 01_02 and 01_11 side-by-side
        a_rates = runner(session, "sale agreement with possession vs agpa stamp duty and registration fee difference")
        assert a_rates.intent == "RATE_LOOKUP"
        assert "01_02" in a_rates.reply and "01_11" in a_rates.reply


def test_partial_slot_clarification_anantpur_typo_and_empty_will_carryover_guards(session, monkeypatch):
    """Verify anantpur alias, partial slot saving before jurisdiction clarification, and zero/20_01 carryover guards."""
    import backend.app.engine.gemini_agent as agent
    from backend.app.engine.gemini_agent import ChatPlan, run_gemini_chat
    from backend.app.engine.session_context import get_session_slots, save_session_slots

    monkeypatch.setattr(agent, "get_gemini_client", lambda: object())
    monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="GENERAL"))
    monkeypatch.setattr(agent, "_synthesize", lambda *args: "")

    for idx, runner in enumerate((process_chat_message, run_gemini_chat)):
        # 1a. Misspelled "anantpur" resolves directly to Anantapur Municipal Corp (03_06 -> ₹1,08,500)
        sid_typo = f"anantpur_typo_{idx}"
        clear_session_slots(sid_typo)
        r_typo = runner(
            session,
            "i have a site in anantpur worth 28 lakhs and i am giving 60 percent to my son and 40 percent to my daughter, what are the stamp charges?",
            session_id=sid_typo,
        )
        assert r_typo.intent == "CALCULATION_OK"
        assert r_typo.card_slip["instrument_code"] == "03_06"
        assert Decimal(str(r_typo.card_slip["total_payable"])) == Decimal("108500")
        assert get_session_slots(sid_typo)["city_name"] == "Anantapur"

        # 1b. Missing jurisdiction (unmapped town / omitted area) saves partial slots BEFORE clarification
        for p_idx, pend_q in enumerate((
            "i have a site in bhimavaram worth 28 lakhs and i am giving 60 percent to my son and 40 percent to my daughter, what are the stamp charges?",
            "a 28 lakh gift deed to my daughter",
        )):
            sid_pend = f"pend_clar_{idx}_{p_idx}"
            clear_session_slots(sid_pend)
            if runner is run_gemini_chat and p_idx == 0:
                monkeypatch.setattr(
                    agent,
                    "_plan_with_gemini",
                    lambda *args: ChatPlan(intent="CALCULATION", instrument_codes=["03_06"], amount_rupees="2800000"),
                )
            else:
                monkeypatch.setattr(agent, "_plan_with_gemini", lambda *args: ChatPlan(intent="GENERAL"))

            t_clar = runner(session, pend_q, session_id=sid_pend)
            assert t_clar.intent == "NEED_CLARIFICATION"
            assert t_clar.card_slip is None
            saved = get_session_slots(sid_pend)
            assert saved is not None
            assert saved["instrument_code"] == "03_06"
            assert Decimal(str(saved["market_value"])) == Decimal("2800000")
            assert saved["pending_clarification"] == "jurisdiction"
            assert "daughter" in saved["beneficiaries"]

            t_muni = runner(session, "municipality", session_id=sid_pend)
            assert t_muni.intent == "CALCULATION_OK"
            assert t_muni.card_slip["instrument_code"] == "03_06"
            assert Decimal(str(t_muni.card_slip["total_payable"])) == Decimal("108500")

            t_gp = runner(session, "gram panchayat", session_id=sid_pend)
            assert t_gp.intent == "CALCULATION_OK"
            assert t_gp.card_slip["instrument_code"] == "03_05"
            assert Decimal(str(t_gp.card_slip["total_payable"])) == Decimal("80500")

        # 2. Never run carryover on empty session, ₹0.00 state, or prior 20_01 Will turn
        monkeypatch.setattr(
            agent,
            "_plan_with_gemini",
            lambda *args: ChatPlan(intent="CALCULATION", instrument_codes=["20_01"]),
        )
        for jur_q in ("municipality", "gram panchayat", "corporation"):
            sid_empty = f"empty_guard_{idx}_{jur_q}"
            clear_session_slots(sid_empty)
            res_empty = runner(session, jur_q, session_id=sid_empty)
            assert res_empty.intent != "CALCULATION_OK"
            assert res_empty.card_slip is None
            assert "20_01" not in res_empty.reply and "Will (Book 3)" not in res_empty.reply

            # Even right after a Will query in the same session, standalone jurisdiction never triggers 20_01 carryover
            sid_after_will = f"after_will_{idx}_{jur_q}"
            clear_session_slots(sid_after_will)
            w_turn = runner(session, "how much stamp duty and registration fee to register a will in ap?", session_id=sid_after_will)
            assert w_turn.intent == "CALCULATION_OK"
            res_post_will = runner(session, jur_q, session_id=sid_after_will)
            assert res_post_will.intent != "CALCULATION_OK"
            assert res_post_will.card_slip is None
            assert "20_01" not in res_post_will.reply and "Will (Book 3)" not in res_post_will.reply

            # Explicit stale 20_01 / ₹0.00 slots are also rejected cleanly
            sid_zero = f"zero_guard_{idx}_{jur_q}"
            save_session_slots(sid_zero, {
                "instrument_code": "01_01",
                "deed_alias": "01_01",
                "area_type": "ALL",
                "execution_date": date.today().isoformat(),
                "consideration_value": "0",
                "market_value": "0",
                "has_active_calculation": True,
            })
            res_zero = runner(session, jur_q, session_id=sid_zero)
            assert res_zero.intent != "CALCULATION_OK"
            assert res_zero.card_slip is None









