"""Asking for a quote on a custom companion."""

import logging

from sqlmodel import Session

from api.umi.models import UmiQuoteCreate, UmiQuoteRequest

log = logging.getLogger("umi.quotes")


def request_quote(db: Session, payload: UmiQuoteCreate) -> None:
    """Store a request. Every request is its own row: asking twice is asking twice.

    A bot that filled the honeypot is dropped, and answered like a person.
    """
    if payload.website:
        log.info("Dropped a quote request that filled the honeypot")
        return

    db.add(
        UmiQuoteRequest(
            name=payload.name.strip(),
            email=payload.email.strip().lower(),
            description=payload.description.strip(),
            languages=payload.languages.strip(),
            lang=payload.lang,
        )
    )
    db.commit()
