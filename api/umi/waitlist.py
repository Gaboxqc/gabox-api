"""Joining the waitlist, and reading it."""

import logging

from sqlmodel import Session, select

from api.core.auth.models import utcnow
from api.umi.models import UmiWaitlistCreate, UmiWaitlistSignup

log = logging.getLogger("umi.waitlist")


def join(db: Session, payload: UmiWaitlistCreate) -> None:
    """Add an address, or refresh its language if it is already on the list.

    A bot that filled the honeypot is dropped without a trace, and the caller
    answers it exactly as it answers a person, so it learns nothing.
    """
    if payload.website:
        log.info("Dropped a waitlist signup that filled the honeypot")
        return

    email = payload.email.strip().lower()
    signup = db.exec(select(UmiWaitlistSignup).where(UmiWaitlistSignup.email == email)).first()
    if signup is None:
        signup = UmiWaitlistSignup(email=email, lang=payload.lang)
    else:
        signup.lang = payload.lang
        signup.updated_at = utcnow()
    db.add(signup)
    db.commit()
