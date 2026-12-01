"""
Seed data for Section 22-A Prohibited Properties Register.
Covers all 5 statutory clauses of Section 22-A of Registration Act 1908 (AP Amendment):
- 22-A(1)(a): Government Assigned Lands / Poramboke / Water bodies
- 22-A(1)(b): Endowments & Hindu Religious Devasthanam Properties
- 22-A(1)(c): AP State Waqf Board Properties
- 22-A(1)(d): Urban Land Ceiling (ULC) & Agricultural Surplus Lands
- 22-A(1)(e): Court Attachment / Lokayukta / Anti-Corruption Bureau (ACB) notified
"""
from typing import List
from sqlalchemy.orm import Session
from backend.app.db.models import ProhibitedProperty

PROHIBITED_SEED_DATA: List[dict] = []


def seed_prohibited_properties(session: Session) -> int:
    """Offline dummy Section 22-A parcel seeding is disabled for pilot safety."""
    return 0
