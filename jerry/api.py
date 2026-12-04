"""Jerry HTTP API (FastAPI). Binds to loopback only; exposed to the iPhone via tailscale serve."""

import hmac
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Iterator

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

from . import __version__
from . import email_worker
from . import repository as repo
from .config import ConfigError, Settings
from .db import connect, init_db
from .enrichment import WarrantyLookup
from .extraction import ExtractionError, InputTooLarge
from .inbox import (
    InboxConflict,
    InboxNotFound,
    InboxValidation,
    answer_question,
    dismiss_question,
)
from .llm import LLMClient, LLMError, OllamaClient
from .pipeline import Pipeline
from .search import SearchFilters, ask, search_records


class SubmitRequest(BaseModel):
    text: str = Field(min_length=1, max_length=200_000)
    submitted_at: datetime | None = Field(
        default=None,
        description="When the user submitted this. Anchors relative dates such as 'yesterday'. "
        "Defaults to now; a value without a UTC offset is read in the configured timezone.",
    )
    source_type: str = Field(default="text", pattern="^(text|upload|chat)$")


class SubmitResponse(BaseModel):
    status: str
    note: str | None = None
    record_id: int | None = None
    warnings: list[str] = []
    record: dict[str, Any] | None = None
    answer: str | None = None


class AnswerRequest(BaseModel):
    value: str = Field(min_length=1, max_length=500)


class EventSyncedRequest(BaseModel):
    calendar_event_id: str = Field(min_length=1, max_length=200)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


def create_app(
    settings: Settings | None = None,
    llm: LLMClient | None = None,
    lookup: WarrantyLookup | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    if not settings.api_token and not settings.disable_auth:
        raise ConfigError(
            "JERRY_API_TOKEN is required (set JERRY_DISABLE_AUTH=1 only for local development)"
        )
    llm = llm or OllamaClient(settings)
    pipeline = Pipeline(settings, llm, lookup)
    init_db(settings.db_path)

    app = FastAPI(title="Jerry Mac Service", version=__version__)

    def require_auth(authorization: Annotated[str | None, Header()] = None) -> None:
        if settings.disable_auth:
            return
        expected = f"Bearer {settings.api_token}"
        if authorization is None or not hmac.compare_digest(authorization, expected):
            raise HTTPException(status_code=401, detail="invalid or missing bearer token")

    def get_conn() -> Iterator[sqlite3.Connection]:
        conn = connect(settings.db_path)
        try:
            yield conn
        finally:
            conn.close()

    Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
    auth = [Depends(require_auth)]

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "jerry", "version": __version__}

    @app.post("/v1/submit", response_model=SubmitResponse, dependencies=auth)
    def submit(body: SubmitRequest, conn: Conn) -> SubmitResponse:
        try:
            result = pipeline.ingest_text(conn, body.text, body.submitted_at, body.source_type)
        except LLMError as exc:
            raise HTTPException(status_code=503, detail=f"local model unavailable: {exc}") from exc
        except InputTooLarge as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except ExtractionError as exc:
            raise HTTPException(
                status_code=422,
                detail="I couldn't read a purchase out of that. Try the store, what you bought "
                "and the price, and send it again.",
            ) from exc
        bundle = repo.get_bundle(conn, result.record_id) if result.record_id else None
        answer = None
        if result.status == "question":
            try:
                answer = ask(
                    conn, llm, body.text, now=datetime.now(timezone.utc), tz=settings.tz
                )["answer"]
            except LLMError:
                answer = None
        return SubmitResponse(
            status=result.status,
            note=result.note,
            record_id=result.record_id,
            warnings=result.warnings,
            record=bundle,
            answer=answer,
        )

    @app.get("/v1/activity", dependencies=auth)
    def activity(
        conn: Conn,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        """Every submission, newest first, with the facts Jerry stored for it. Read-only.

        Holds no submitted text: stored submissions carry extracted facts only, and `preview`
        appears only for greetings and questions.
        """
        rows, total, latest_id = repo.list_submissions(conn, limit, offset)
        for row in rows:
            row["record"] = repo.get_bundle(conn, row["record_id"]) if row["record_id"] else None
        return {"total": total, "latest_id": latest_id, "offset": offset, "items": rows}

    @app.get("/v1/email/status", dependencies=auth)
    def email_status(conn: Conn) -> dict[str, Any]:
        """State of the IMAP worker as it last reported it. Counts only; no mailbox content."""
        data = email_worker.read_status(conn)
        if data is None:
            return {
                "state": "not_running",
                "configured": email_worker.is_configured(settings),
                "mailbox": None, "host": None, "folder": settings.imap_folder,
                "poll_interval_s": settings.imap_poll_interval_s,
                "updated_at": None, "last_poll_at": None, "last_ok_at": None,
                "last_error": None, "last_error_at": None, "last_stats": None,
                "totals": None, "stale": True,
            }
        updated = datetime.fromisoformat(data["updated_at"]) if data.get("updated_at") else None
        limit = 3 * int(data.get("poll_interval_s") or 300) + 60
        data["stale"] = updated is None or (datetime.now(timezone.utc) - updated).total_seconds() > limit
        if data["stale"]:
            data["state"] = "not_running"
        return data

    @app.get("/v1/records/{record_id}", dependencies=auth)
    def get_record(record_id: int, conn: Conn) -> dict[str, Any]:
        bundle = repo.get_bundle(conn, record_id)
        if bundle is None:
            raise HTTPException(status_code=404, detail="record not found")
        return bundle

    @app.get("/v1/inbox", dependencies=auth)
    def list_inbox(
        conn: Conn, status: Annotated[str, Query(pattern="^(open|answered|dismissed)$")] = "open"
    ) -> dict[str, Any]:
        return {"questions": repo.pending_open_questions(conn, status)}

    @app.post("/v1/inbox/{question_id}/answer", dependencies=auth)
    def answer(question_id: int, body: AnswerRequest, conn: Conn) -> dict[str, Any]:
        try:
            return answer_question(conn, question_id, body.value, settings.tz)
        except InboxNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except InboxConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except InboxValidation as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/v1/inbox/{question_id}/dismiss", dependencies=auth)
    def dismiss(question_id: int, conn: Conn) -> dict[str, str]:
        try:
            dismiss_question(conn, question_id)
        except InboxNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except InboxConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"status": "dismissed"}

    @app.get("/v1/search", dependencies=auth)
    def search(
        conn: Conn,
        q: Annotated[str, Query(max_length=200)] = "",
        limit: Annotated[int, Query(ge=1, le=50)] = 10,
        category: str | None = None,
        date_from: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
        date_to: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")] = None,
    ) -> dict[str, Any]:
        results = search_records(conn, q, limit, SearchFilters(category, date_from, date_to))
        return {"query": q, "results": results}

    @app.get("/v1/events", dependencies=auth)
    def list_events(
        conn: Conn, state: Annotated[str, Query(pattern="^(pending_write|synced|declined)$")] = "pending_write"
    ) -> dict[str, Any]:
        return {"events": repo.list_events(conn, state)}

    @app.post("/v1/events/{event_id}/synced", dependencies=auth)
    def event_synced(event_id: int, body: EventSyncedRequest, conn: Conn) -> dict[str, str]:
        if not repo.settle_event(conn, event_id, "synced", body.calendar_event_id):
            raise HTTPException(status_code=409, detail="event not found or already settled")
        return {"status": "synced"}

    @app.post("/v1/events/{event_id}/declined", dependencies=auth)
    def event_declined(event_id: int, conn: Conn) -> dict[str, str]:
        if not repo.settle_event(conn, event_id, "declined", None):
            raise HTTPException(status_code=409, detail="event not found or already settled")
        return {"status": "declined"}

    @app.get("/v1/sync", dependencies=auth)
    def sync(
        conn: Conn,
        days: Annotated[int, Query(ge=1, le=3650)] = 180,
        limit: Annotated[int, Query(ge=1, le=500)] = 200,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        """Full bundles of records from the last `days` days, newest first, for the phone cache."""
        since = (datetime.now(timezone.utc).astimezone(settings.tz).date() - timedelta(days=days))
        ids, total = repo.window_record_ids(conn, since.isoformat(), limit, offset)
        bundles = [b for b in (repo.get_bundle(conn, i) for i in ids) if b is not None]
        return {"since": since.isoformat(), "total": total, "offset": offset, "records": bundles}

    @app.post("/v1/ask", dependencies=auth)
    def ask_question(body: AskRequest, conn: Conn) -> dict[str, Any]:
        return ask(conn, llm, body.question, now=datetime.now(timezone.utc), tz=settings.tz)

    return app
