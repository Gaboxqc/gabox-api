"""Admin-only routes behind the dashboard's Overview page.

Every route here needs `require_admin`, which accepts the dashboard's session
or the `X-API-KEY` master key. The cron that runs the demo checks uses the key.
"""

from fastapi import APIRouter, Depends, status
from sqlmodel import select

from api.core.auth.deps import require_admin
from api.core.database import SessionDep
from api.core.deps import get_or_404
from api.portfolio.demos import projects_with_demos, recent_history, run_checks
from api.portfolio.models import (
    DemoCheckRead,
    DemoStatusRead,
    Note,
    NoteCreate,
    NoteRead,
    NoteUpdate,
)

router = APIRouter(dependencies=[Depends(require_admin)])


# --- Demo checks ---


@router.get("/demos", response_model=list[DemoStatusRead])
async def list_demo_status(db: SessionDep):
    """Every project with a live link, and its checks from the last day."""
    projects = projects_with_demos(db)
    history = recent_history(db, [p.id for p in projects])
    return [
        DemoStatusRead(
            project_id=p.id,
            url=p.deploy_url,
            history=[DemoCheckRead.model_validate(c) for c in history[p.id]],
        )
        for p in projects
    ]


@router.post(
    "/demos/check",
    response_model=list[DemoCheckRead],
    summary="Ping every live demo now and store the result",
    description=(
        "Called by an external cron every 10 minutes, with the X-API-KEY header. "
        "Each demo gets up to 30 seconds. Checks older than 7 days are deleted."
    ),
)
async def check_demos(db: SessionDep):
    return await run_checks(db)


# --- Notes to self ---


@router.get("/notes", response_model=list[NoteRead])
async def list_notes(db: SessionDep):
    # Open notes first, then newest first within each group.
    query = select(Note).order_by(Note.done, Note.created_at.desc(), Note.id.desc())
    return db.exec(query).all()


@router.post("/notes", response_model=NoteRead, status_code=status.HTTP_201_CREATED)
async def create_note(note_data: NoteCreate, db: SessionDep):
    note = Note.model_validate(note_data)
    db.add(note)
    db.commit()
    db.refresh(note)
    return note


@router.patch("/notes/{note_id}", response_model=NoteRead)
async def update_note(note_id: int, note_data: NoteUpdate, db: SessionDep):
    note = get_or_404(db, Note, note_id)
    note.sqlmodel_update(note_data.model_dump(exclude_unset=True))
    db.add(note)
    db.commit()
    db.refresh(note)
    return note


@router.delete("/notes/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_note(note_id: int, db: SessionDep):
    db.delete(get_or_404(db, Note, note_id))
    db.commit()
