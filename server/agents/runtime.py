"""Agent runtime: the cast, tasks, the writers' room and handoffs.

    run_task(project_id, agent_id, task, chapter, instruction) -> Run

Every task runs through jobs.submit (or inline when SYNC is set, for tests).
Work that triggers more work (handoffs, pipeline steps) is queued as
"follow-ups" and started only after the current run's DB session has closed,
so nested runs never fight over a write lock.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable

from sqlalchemy import text
from sqlmodel import Session, col, select

from .. import events, jobs, llm
from ..db import engine, session_scope
from ..models import (
    Agent,
    Chapter,
    ChapterVersion,
    CodexEntry,
    ContinuityExemption,
    EntityState,
    Message,
    Project,
    Run,
    Thread,
    UniverseMembership,
)
from ..models.base import now
from ..services import access, review_policy, span_origins
from ..services import book as svc
from ..services import story_evidence as story
from ..services.continuity import continuity_findings
from ..services.revisions import claim
from . import context as ctx
from . import judge, outline, rerank
from . import memory as mem

TASKS = ("plan", "draft", "revise", "edit", "check", "voice", "chat")
PIPELINE = ("plan", "draft", "edit", "check")
MAX_HOPS = 4
SYNC = False  # tests flip this to run jobs inline

DEFAULT_CAST = [
    ("architect", "Architect", "Plans the book: synopsis, beats, structure and stakes per chapter."),
    ("scribe", "Scribe", "Drafts chapter prose from the beats, in the author's voice."),
    ("editor", "Editor", "Line and structural edits. Tightens prose without flattening voice."),
    ("guardian", "Guardian", "Guards continuity: facts, timeline, who knows what, where everyone is."),
    ("curator", "Curator", "Keeps the voice consistent with the author's Voice DNA."),
    ("researcher", "Researcher", "Looks up real-world facts the story leans on and reports what is uncertain."),
]

HANDOFF_RE = re.compile(r"^\s*HANDOFF\s+@(.+?)\s*:\s*(.+?)\s*$", re.M)
TASK_WORDS = [("revise", "revise"), ("draft", "draft"), ("write", "draft"), ("edit", "edit"), ("tighten", "edit"),
              ("continuity", "check"), ("check", "check"), ("outline", "plan"), ("beats", "plan"), ("plan", "plan"),
              ("voice", "voice"), ("style", "voice")]


# ---- cast -------------------------------------------------------------------------

_CAST_LOCK = threading.Lock()  # serialises first-use seeding within the server process


def _cast_rows(session: Session, project_id: str) -> list[Agent]:
    return list(session.exec(select(Agent).where(Agent.project_id == project_id).order_by(col(Agent.created_at))).all())


def ensure_cast(session: Session, project_id: str) -> list[Agent]:
    """The book's agents, seeding the default cast on first use. Idempotent under concurrency:
    two requests racing on a new book seed it once, because the seed runs under a lock and
    re-checks for agents another request has just written."""
    agents = _cast_rows(session, project_id)
    if agents:
        return agents
    with _CAST_LOCK:
        agents = _cast_rows(session, project_id)  # re-check: another request may have seeded it
        if agents:
            return agents
        for role, name, brief in DEFAULT_CAST:
            session.add(Agent(project_id=project_id, role=role, name=name, brief=brief,
                              temperature=0.8 if role == "scribe" else 0.5,
                              use_voice_dna=role in ("scribe", "editor", "curator")))
        session.commit()
    return _cast_rows(session, project_id)


def pick_agent(session: Session, project_id: str, task: str, chapter: int | None = None) -> Agent | None:
    role = ctx.TASK_ROLE.get(task, "scribe")
    agents = [a for a in ensure_cast(session, project_id) if a.enabled]
    if chapter is not None and role == "scribe":
        ch = get_chapter(session, project_id, chapter)
        if ch and ch.assigned_agent_id:
            a = next((x for x in agents if x.id == ch.assigned_agent_id), None)
            if a:
                return a
    return next((a for a in agents if a.role == role), None)


DEFAULT_CANDIDATES = 2  # best-of-N per beat; the studio can set 1 (no rerank) to 4


def candidate_count(s: Session, project_id: str) -> int:
    p = s.get(Project, project_id)
    raw = (p.bible or {}).get("draft_candidates") if p else None
    try:
        n = int(raw) if raw is not None else DEFAULT_CANDIDATES
    except (TypeError, ValueError):
        n = DEFAULT_CANDIDATES
    return max(1, min(4, n))


def entity_states(s: Session, project_id: str, chapter: int | None) -> list[tuple[str, str]]:
    """Latest author-set state per Codex entity, up to the chapter: [(name, state)]."""
    stmt = (select(EntityState, CodexEntry)
            .join(CodexEntry, col(CodexEntry.id) == EntityState.codex_entry_id)
            .where(EntityState.project_id == project_id))
    if chapter is not None:
        stmt = stmt.where(EntityState.chapter <= chapter)
    latest: dict[str, tuple[str, str]] = {}
    for st, entry in s.exec(stmt.order_by(col(EntityState.chapter), col(EntityState.created_at))).all():
        latest[entry.id] = (entry.name, st.state)
    return list(latest.values())


def recall_facts(s: Session, project_id: str, agent: Agent, query: str, chapter: int | None) -> list[str]:
    return [m.content for m in mem.recall(s, project_id, query, agent_id=agent.id, chapter=chapter,
                                          k=8, touch=False)]


def get_chapter(session: Session, project_id: str, n: int) -> Chapter | None:
    return session.exec(select(Chapter).where(Chapter.project_id == project_id, Chapter.number == n)).first()


# ---- threads & messages -------------------------------------------------------------

def chapter_thread(session: Session, project_id: str, chapter: int) -> Thread:
    t = session.exec(select(Thread).where(Thread.project_id == project_id, Thread.chapter == chapter,
                                          Thread.kind == "room")).first()
    if not t:
        t = Thread(project_id=project_id, chapter=chapter, kind="room", title=f"Chapter {chapter}")
        session.add(t)
        session.commit()
        session.refresh(t)
    return t


def post(session: Session, project_id: str, thread_id: str, sender: str, body: str, *, intent: str = "note",
         recipients: list | None = None, actions: list | None = None, run_id: str | None = None) -> Message:
    m = Message(thread_id=thread_id, sender=sender, body=body, intent=intent, recipients=recipients or [],
                actions=actions or [], run_id=run_id)
    session.add(m)
    t = session.get(Thread, thread_id)
    if t:
        t.updated_at = now()
        session.add(t)
    session.commit()
    session.refresh(m)
    events.publish(project_id, "message.created", {"id": m.id, "thread_id": thread_id, "intent": intent})
    return m


def resolve_mention(agents: list[Agent], after_at: str) -> Agent | None:
    """Longest agent name the text right after '@' starts with; else first-word/role match."""
    low = after_at.lower()
    best = None
    for a in agents:
        n = a.name.lower()
        if low.startswith(n) and (len(low) == len(n) or not low[len(n)].isalnum()) \
                and (best is None or len(n) > len(best.name)):
            best = a
    if best:
        return best
    word = re.match(r"[\w-]+", after_at)
    if not word:
        return None
    w = word.group(0).lower()
    return next((a for a in agents if a.name.split()[0].lower() == w), None) or \
        next((a for a in agents if a.role == w), None)


def parse_mentions(agents: list[Agent], body: str) -> list[Agent]:
    out: list[Agent] = []
    for m in re.finditer(r"(?:^|(?<=\s))@", body):
        a = resolve_mention(agents, body[m.end():])
        if a and a not in out:
            out.append(a)
    return out


def transcript(session: Session, thread_id: str, limit: int = 12) -> str:
    thread = session.get(Thread, thread_id)
    if thread and access.policy(session, thread.project_id):
        # A legacy transcript has no verified audience. Scoped context loads reviewed rows by ID.
        return ""
    msgs = list(session.exec(select(Message).where(Message.thread_id == thread_id, Message.intent != "unverified")
                             .order_by(col(Message.created_at).desc()).limit(limit)).all())[::-1]
    names = {}
    lines = []
    for m in msgs:
        if m.sender.startswith("agent:"):
            aid = m.sender[6:]
            if aid not in names:
                a = session.get(Agent, aid)
                names[aid] = a.name if a else "Agent"
            who = names[aid]
        else:
            who = "Author" if m.sender == "author" else "System"
        lines.append(f"{who}: {m.body[:600]}")
    return "\n".join(lines)


def infer_task(request: str, chapter: int | None) -> str:
    if chapter is None:
        return "chat"
    low = request.lower()
    for word, task in TASK_WORDS:
        if re.search(rf"\b{word}", low):
            return task
    return "chat"


# ---- running ---------------------------------------------------------------------------

def _submit(project_id: str, task: str, fn: Callable[[str], dict], *, agent_id: str | None, chapter: int | None,
            input: dict) -> Run:
    if not SYNC:
        return jobs.submit(project_id, task, fn, agent_id=agent_id, chapter=chapter, input=input)
    with Session(engine()) as s:
        run = Run(project_id=project_id, agent_id=agent_id, task=task, chapter=chapter, input=input)
        s.add(run)
        s.commit()
        s.refresh(run)
        s.expunge(run)
    jobs._execute(run.id, project_id, fn)
    return run


def _task_fn(project_id: str, agent_id: str, task: str, chapter: int | None, payload: dict) -> Callable[[str], dict]:
    def fn(run_id: str) -> dict:
        followups: list[Callable[[], None]] = []
        with session_scope() as s:
            out = _execute(s, run_id, project_id, agent_id, task, chapter, payload, followups)
        for f in followups:
            f()
        return out

    return fn


def run_task(project_id: str, agent_id: str, task: str, chapter: int | None = None, instruction: str = "", *,
             thread_id: str | None = None, hops: int = 0, pipeline: list | None = None,
             pipeline_index: int = 0, pipeline_total: int = 0, proposal_only: bool = False,
             target_base: tuple[str, int] | None = None, general_research: bool = False) -> Run:
    if task not in TASKS:
        raise ValueError(f"Unknown task {task}")
    payload = {"instruction": instruction, "thread_id": thread_id, "hops": hops, "pipeline": list(pipeline or []),
               "pipeline_index": pipeline_index, "pipeline_total": pipeline_total, "proposal_only": proposal_only}
    if general_research:
        payload["general_research"] = True
    if target_base:
        payload.update(chapter_id=target_base[0], revision=target_base[1])
    elif chapter is not None and task in {"plan", "draft", "edit", "revise"}:
        with Session(engine()) as session:
            target = session.exec(select(Chapter).where(Chapter.project_id == project_id,
                                                        Chapter.number == chapter)).first()
            if target:
                payload.update(chapter_id=target.id, revision=target.revision)
    return _submit(project_id, task, _task_fn(project_id, agent_id, task, chapter, payload),
                   agent_id=agent_id, chapter=chapter, input=payload)


def _rebuild(run: Run) -> Callable[[str], dict]:
    """Rebuild a task run's function from its row: used by retry and by the boot resume."""
    if run.agent_id is None:  # _rebuildable() only admits runs with an agent
        raise ValueError("Run has no agent")
    return _task_fn(run.project_id, run.agent_id, run.task, run.chapter, dict(run.input or {}))


def _rebuildable(run: Run) -> bool:
    inp = run.input or {}
    return bool(run.agent_id) and run.task in TASKS and "instruction" in inp and "hops" in inp


for _task in TASKS:
    jobs.register(_task, _rebuild, _rebuildable)


STREAM_EVERY_S = 0.12  # at most ~8 deltas a second per message
partial: dict[str, str] = {}  # run_id -> text streamed so far (kept when a run is stopped)


def _complete(s: Session, run_id: str, agent: Agent, system: str, user: str,
              stream_to: Message | None = None) -> str:
    """One model call for a run. With stream_to, the reply streams into that
    message as message.delta events while it's being written."""
    jobs.check(run_id)  # stopped between steps
    if stream_to is None:
        text, route, model = llm.complete(s, system, user, agent=agent)
        jobs.check(run_id)
    else:
        last = [0.0]
        persisted = [0.0]
        prefix = UNVERIFIED if stream_to.intent == "unverified" else ""

        def on_text(so_far: str) -> None:
            so_far = prefix + so_far
            partial[run_id] = so_far
            if jobs.is_cancelled(run_id):
                raise jobs.Cancelled(run_id)
            t = time.monotonic()
            if t - persisted[0] >= 2:
                # Persist visible prose only. An interrupted stream must never execute a handoff.
                stream_to.body = _visible(so_far) + "\n\n(partial reply)"
                s.commit()
                persisted[0] = t
            if t - last[0] >= STREAM_EVERY_S:
                last[0] = t
                events.publish(agent.project_id, "message.delta",
                               {"id": stream_to.id, "thread_id": stream_to.thread_id, "body": _visible(so_far)})

            # Some CLIs emit a single final chunk. Stop even if there is no next delta.
            jobs.check(run_id)

        text, route, model = llm.complete_streaming(s, system, user, agent=agent, on_text=on_text)
        jobs.check(run_id)
    run = s.get(Run, run_id)
    if run:
        run.provider = (route.provider if route else "") or run.provider or "auto"
        run.model = model or (route.model if route else "") or ""
        usage = llm.last_usage()  # real counts when the provider reports them
        run.tokens_in += usage.get("input") or (ctx.est_tokens(system) + ctx.est_tokens(user))
        run.tokens_out += usage.get("output") or ctx.est_tokens(text)
        s.add(run)
        s.commit()
    events.publish(agent.project_id, "run.updated", {"id": run_id, "status": "running"})
    return text or ""


def _replan(s: Session, run_id: str, agent: Agent, items: list[dict], done: int, target: int,
            segments: list[str]) -> tuple[list[dict], list[str]]:
    """One cheap model call after a beat: may split, merge or rewrite the beats still ahead."""
    last = ctx.last_words("\n\n".join(segments), 600)
    reply = _complete(s, run_id, agent, outline.REPLAN_SYSTEM,
                      outline.replan_prompt(items, done, target, last))
    return outline.replan_remaining(items, done, reply, target)


def _saved(s: Session, run_id: str, key: str):
    """One part of the run's checkpoint (None when absent)."""
    run = s.get(Run, run_id)
    return (run.checkpoint or {}).get(key) if run is not None else None


def _checkpoint(s: Session, run_id: str, key: str, value) -> None:
    run = s.get(Run, run_id)
    if run is not None:
        run.checkpoint = {**(run.checkpoint or {}), key: value}
        s.add(run)
        s.commit()


def _commit_draft(s: Session, run_id: str, ch: Chapter, prose: str, agent: Agent, model: str, pool: list,
                  rerank_log: list, facts: list[str], *, expected: str | None = None,
                  revision: int | None = None, number: int | None = None) -> tuple[str, bool]:
    """The draft version, its alternates, the chapter text, the canon facts and the checkpoint
    that marks the draft finished: one transaction, so a restart never writes any of them twice.

    The text being replaced is kept first as a snapshot. With `expected` (the text the run started
    from), the chapter is only overwritten while it still holds that text; if the author edited it
    during the run, the draft is kept as a proposal instead, no facts are logged, and the author's
    text is untouched. Returns (draft version id, applied)."""
    before = ch.text if expected is None else expected
    keep_before = bool(ch.doc) or (bool((before or "").strip()) and not _already_kept(s, ch.id, before, prose))
    # Built first so it sorts before the draft in the history; only added if the write applies.
    before_v = ChapterVersion(chapter_id=ch.id, kind="snapshot", text=before or "", doc=ch.doc,
                              origins=ch.origins,
                              word_count=len((before or "").split()), produced_by="author",
                              note=AGENT_SNAPSHOT_NOTE) if keep_before else None
    draft_v = ChapterVersion(chapter_id=ch.id, kind="draft", text=prose,
                             origins=span_origins.single(prose, "ai-generated", agent.id), word_count=len(prose.split()),
                             produced_by=f"agent:{agent.id}", model=model)
    s.add(draft_v)
    for i, cands in enumerate(pool if rerank_log else []):  # losing candidates are kept as alternates
        best = rerank_log[i]["best"] - 1
        for k, text_k in enumerate(cands):
            if k != best and text_k.strip():
                s.add(ChapterVersion(chapter_id=ch.id, kind="candidate", text=text_k,
                                     origins=span_origins.single(text_k, "ai-generated", agent.id), word_count=len(text_k.split()),
                                     produced_by=f"agent:{agent.id}", model=model,
                                     note=f"beat {i + 1} alternate {k + 1} of draft {draft_v.id}",
                                     draft_id=draft_v.id))
    jobs.check(run_id)
    mode = review_policy.current(s, agent, "draft")
    fact_mode = review_policy.current(s, agent, "draft_facts")
    if mode == "feedback":
        raise ValueError("Draft permission changed.")
    applied = mode == "auto" and claim(s, ch, number=number or ch.number, revision=ch.revision if revision is None else revision,
                    expected_text=expected)
    if applied:
        ch.origins = draft_v.origins
        ch.text, ch.word_count, ch.status, ch.doc = prose, len(prose.split()), "drafted", {}
        if before_v is not None:  # the replaced text is kept; on a conflict it was never replaced
            s.add(before_v)
        if fact_mode == "auto":
            story.scan(s, ch)
        for f in facts if fact_mode == "auto" else []:
            story.capture(s, ch.project_id, f, "draft", f"chapter:{ch.number}", ch.number,
                          [story.extracted(ch, f)])
    else:
        draft_v.note = CONFLICT_NOTE if mode == "auto" else "Awaiting author approval"
    run = s.get(Run, run_id)
    if run is not None:
        ck = dict(run.checkpoint or {})
        draft_ck = dict(ck.get("draft") or {})
        draft_ck["finished"] = {"version_id": draft_v.id, "facts": facts if applied else [],
                                "fact_mode": fact_mode, "applied": applied}
        run.checkpoint = {**ck, "draft": draft_ck}
        s.add(run)
    s.commit()
    if applied:
        s.refresh(ch)
    events.publish(ch.project_id, "chapter.updated", {"number": ch.number})
    return draft_v.id, applied


def _version(s: Session, ch: Chapter, kind: str, text: str, agent: Agent, model: str, note: str = "",
             draft_id: str | None = None, run: Run | None = None) -> ChapterVersion:
    v = ChapterVersion(chapter_id=ch.id, kind=kind, text=text, word_count=len(text.split()),
                       origins=span_origins.changed(ch, text, "ai-assisted", agent.id),
                       produced_by=f"agent:{agent.id}", model=model, note=note, draft_id=draft_id)
    s.add(v)
    if run:
        run.checkpoint = {**(run.checkpoint or {}), "edit": {"version_id": v.id}}
    s.commit()
    s.refresh(v)
    return v


AGENT_SNAPSHOT_NOTE = "Before agent change"
CONFLICT_NOTE = "Proposed, not applied: the chapter changed while this ran"


def _already_kept(s: Session, chapter_id: str, before: str, new_text: str) -> bool:
    """True when the newest version that is not the agent's own new output already holds `before`.
    The agent records its output as a version before it writes, so that output is skipped here."""
    rows = s.exec(select(ChapterVersion).where(ChapterVersion.chapter_id == chapter_id)
                  .order_by(col(ChapterVersion.created_at).desc()).limit(20)).all()
    for v in rows:
        if v.text != new_text:
            return v.text == before
    return False


def _set_text(s: Session, ch: Chapter, text: str, status: str | None = None, *,
              expected: str | None = None, revision: int | None = None, number: int | None = None,
              run: Run | None = None) -> bool:
    """Overwrite the chapter text with an agent's output. Returns False when nothing was written.

    The text being replaced is always kept first, as a "snapshot" version (unless the latest
    version already holds it), so an agent pass never destroys prose.

    With `expected` (the text the run started from), the write is one conditional UPDATE that
    only applies while the chapter still holds `expected`. If the author edited the chapter
    during the run, nothing is written and False is returned; the caller proposes instead."""
    before = ch.text if expected is None else expected
    if not claim(s, ch, number=number or ch.number, revision=ch.revision if revision is None else revision,
                 expected_text=expected):
        s.rollback()
        s.refresh(ch)
        return False
    if ch.doc or ((before or "").strip() and not _already_kept(s, ch.id, before, text)):
        svc.snapshot(s, ch, kind="snapshot", note=AGENT_SNAPSHOT_NOTE, text=before)
    ch.origins = span_origins.changed(ch, text, "ai-assisted", "agent")
    ch.text, ch.word_count, ch.doc = text, len(text.split()), {}
    if status:
        ch.status = status
    if run:
        checkpoint = run.checkpoint or {}
        run.checkpoint = {**checkpoint, "edit": {**checkpoint["edit"], "applied": True}}
    s.commit()
    s.refresh(ch)
    events.publish(ch.project_id, "chapter.updated", {"number": ch.number})
    return True


def _mark_conflict(s: Session, version_id: str) -> None:
    v = s.get(ChapterVersion, version_id)
    if v is not None:
        v.note = (CONFLICT_NOTE + ("; " + v.note if v.note else "")).strip()
        s.add(v)
        s.commit()


def _clean_prose(text: str) -> str:
    try:
        from core.prose_sanitize import sanitize_manuscript
        body, _ = sanitize_manuscript(text)
        return body.strip()
    except Exception:
        return re.sub(r"\[(\w+)\].*?\[/\1\]", "", text, flags=re.S).strip()


def _bullets(text: str) -> list[str]:
    return [ln.strip()[1:].strip() for ln in text.splitlines() if ln.strip().startswith(("-", "*"))
            and ln.strip()[1:].strip()]


def _visible(text: str) -> str:
    """What the author sees mid-stream: handoff directives are routing, not prose.

    Hides whole HANDOFF lines, half-written ones ("HANDOFF @Ed"), and a trailing
    fragment that could still become one ("HAND")."""
    lines = text.split("\n")
    kept = [ln for ln in lines if not ln.lstrip().upper().startswith("HANDOFF")]
    if kept and kept[-1] is lines[-1]:
        tail = kept[-1].lstrip().upper()
        if tail and "HANDOFF".startswith(tail):
            kept.pop()
    return "\n".join(kept).rstrip()


def _execute(s: Session, run_id: str, project_id: str, agent_id: str, task: str, chapter: int | None,
             payload: dict, followups: list) -> dict:
    agent = s.get(Agent, agent_id)
    if not agent or agent.project_id != project_id or not agent.enabled:
        raise ValueError("Agent not found")
    instruction = payload.get("instruction") or ""
    hops = int(payload.get("hops") or 0)
    thread_id = payload.get("thread_id")
    if not thread_id and chapter is not None:
        thread_id = chapter_thread(s, project_id, chapter).id
    ch = get_chapter(s, project_id, chapter) if chapter is not None else None
    if task not in ("chat",) and chapter is not None and not ch:
        raise ValueError(f"Chapter {chapter} not found")
    # The text the author had when this run started. A write only lands while it still holds this.
    if ch and payload.get("chapter_id", ch.id) != ch.id:
        raise ValueError("The chapter moved. Start a new run on the intended chapter.")
    base_revision = payload.get("revision", ch.revision if ch else 0)
    base_text = ch.text if ch is not None else None
    me = f"agent:{agent.id}"
    out: dict = {}
    if payload.get("pipeline_total"):
        # Which step of the chain this run is: shown on the run, and kept if the run restarts.
        _checkpoint(s, run_id, "pipeline", {"step": task, "index": int(payload.get("pipeline_index") or 0),
                                            "total": int(payload.get("pipeline_total") or 0)})

    def say(body: str, **kw) -> Message | None:
        if not thread_id:
            return None
        return post(s, project_id, thread_id, me, body, run_id=run_id, **kw)

    pack: ctx.ContextPack | None
    if task in ("draft", "edit", "revise") and review_policy.current(s, agent, task) == "feedback":
        pack = ctx.build(s, project_id, agent, task, chapter, instruction,
                         task_spec="Feedback only. Give editorial observations without rewriting the chapter.")
        feedback = _complete(s, run_id, agent, pack.system, pack.user)
        say(feedback, intent="result")
        return {"feedback": feedback, "applied": False, "context": pack.meta()}

    if task == "chat":
        # Retries and handoffs can enter here without going through author_message.
        # Never infer an author's opt-in from a model-written instruction.
        general = agent.role == "researcher" and payload.get("general_research") is True and not hops
        if agent.role == "researcher" and not general and _linked(s, project_id):
            notice = "Please ask @Researcher directly in the writers' room to check the evidence."
            say(notice, intent="note")
            return {"reply": notice, "handoffs": 0}
        spec = ("This is unverified general discussion. Do not assert book canon, invent citations, "
                "or assume the question's premise. Separate suggestions from facts. State uncertainty "
                "and refer canon questions to evidence review. Do not hand off."
                if general else _chat_spec(s, project_id, agent))
        pack = ctx.build(s, project_id, agent, task, chapter, instruction,
                         transcript=transcript(s, thread_id) if thread_id else "",
                         task_spec=spec)
        draft = say("", intent="unverified" if general else "note")
        try:
            text = _complete(s, run_id, agent, pack.system, pack.user, stream_to=draft)
        except Exception:
            # Keep what was written, marked as stopped, then let the job record the cancel.
            so_far = _visible(partial.pop(run_id, ""))
            if draft is not None:
                s.rollback()
                d = s.get(Message, draft.id)
                if d is not None:
                    d.body = (so_far + "\n\n" if so_far else "") + "(stopped)"
                    s.add(d)
                    s.commit()
                    events.publish(project_id, "message.updated", {"id": d.id, "thread_id": thread_id})
            raise
        partial.pop(run_id, None)
        handoffs = [] if general else HANDOFF_RE.findall(text)
        reply = HANDOFF_RE.sub("", text).strip()
        if general and reply:
            reply = UNVERIFIED + reply
        if draft is not None:
            draft = s.get(Message, draft.id)  # None only if the placeholder was deleted meanwhile
        if draft is not None:
            if reply:
                draft.body = reply
                s.add(draft)
            else:
                s.delete(draft)
            s.commit()
            events.publish(project_id, "message.updated", {"id": draft.id, "thread_id": thread_id})
        agents = [a for a in ensure_cast(s, project_id) if a.enabled]
        for name, request in handoffs:
            target = resolve_mention(agents, name)
            if not target or target.id == agent.id:
                continue
            _handoff(s, project_id, thread_id, agent, target, request, chapter, hops, run_id, followups)
        out = {"reply": reply, "handoffs": len(handoffs)}

    elif task == "plan":
        words_target = ch.target_words if ch else 3000
        spec = ("Plan this chapter. Reply in exactly this format and nothing else:\n"
                "SYNOPSIS: <two or three sentences>\nBEATS:\n- <beat> | ~<words> words\n- <beat> | ~<words> words\n"
                f"(5 to 9 beats. Give each beat a word budget; the budgets should add up to about {words_target} words.)")
        pack = ctx.build(s, project_id, agent, task, chapter, instruction, task_spec=spec)
        text = _complete(s, run_id, agent, pack.system, pack.user)
        syn = re.search(r"SYNOPSIS:\s*(.+?)(?:\n\s*BEATS:|\Z)", text, re.S)
        beats_part = text.split("BEATS:", 1)[1] if "BEATS:" in text else text
        beats = outline.budgeted_beats(outline.parse_beats(_bullets(beats_part)), words_target)
        if ch:
            jobs.check(run_id)
            if not claim(s, ch, revision=base_revision, number=chapter or ch.number, expected_text=base_text):
                raise ValueError("Chapter changed during planning. The outline was left untouched.")
            if syn:
                ch.synopsis = syn.group(1).strip()
            if beats:
                ch.beats = beats  # [{"text", "words"}]: the word budgets travel with the beats
            ch.updated_at = now()
            s.add(ch)
            s.commit()
            events.publish(project_id, "chapter.updated", {"number": ch.number})
        say(f"Planned chapter {chapter}: {len(beats)} beats, about {sum(b['words'] or 0 for b in beats)} words."
            + (f"\n\n{ch.synopsis}" if ch and ch.synopsis else ""), intent="result")
        out = {"synopsis": ch.synopsis if ch else "", "beats": beats}

    elif task == "draft":
        if ch is None:  # draft runs are always chapter-bound
            raise ValueError(f"Chapter {chapter} not found")
        items = outline.budgeted_beats(ch.beats, ch.target_words) if ch else []
        # Progress saved by an earlier attempt of this run (a restart, or the run this one retries).
        ds = _saved(s, run_id, "draft") or {}
        pack = None
        if "raw" in ds:
            items = []
        elif ds.get("items"):
            items = ds["items"]
        i = int(ds.get("next", 0))
        segments, raws = list(ds.get("segments", [])), list(ds.get("raws", []))
        pool, rerank_log = list(ds.get("pool", [])), list(ds.get("rerank_log", []))
        replans = list(ds.get("replans", []))
        finished = ds.get("finished")
        # The text this draft started from, kept in the checkpoint so a resumed run still notices
        # an author edit made while it was down.
        draft_base = ds.get("base", base_text)
        if items and finished is None:
            # Outline-controlled: per beat, N candidates (studio setting, default 2), reranked
            # against memory and entity states, then a cheap check on the chosen segments.
            pack = ctx.build(s, project_id, agent, task, chapter, instruction)
            n_cand = candidate_count(s, project_id)
            states = entity_states(s, project_id, chapter)
            while i < len(items):
                item = items[i]
                so_far = "\n\n".join(segments)
                user = pack.user + ("\n\n## Draft so far (its end)\n..." + ctx.last_words(so_far, 600) if so_far else "") \
                    + "\n\n## Your task\n" + outline.beat_spec(i, len(items), item)
                cand_raw = [_complete(s, run_id, agent, pack.system, user) for _ in range(n_cand)]
                cands = [_clean_prose(r) for r in cand_raw]
                best, scored = 0, None
                if n_cand > 1:
                    facts = recall_facts(s, project_id, agent, item["text"], chapter)
                    best, scored = rerank.rerank(
                        item["text"], item["words"] or outline.MIN_BUDGET, cands, facts=facts, states=states,
                        judge=lambda system, user_msg: _complete(s, run_id, agent, system, user_msg))
                    rerank_log.append({"beat": i + 1, "best": best + 1,
                                       "scores": [{"candidate": x.index + 1, "total": x.total,
                                                   "coverage": x.coverage, "judge_vote": x.judge_vote,
                                                   "violations": x.violations} for x in scored]})
                raws.append(cand_raw[best])
                segments.append(cands[best])
                pool.append(cands)
                i += 1
                if i < len(items):
                    items, changes = _replan(s, run_id, agent, items, i, ch.target_words, segments)
                    if changes:
                        replans.append({"after_beat": i, "changes": changes})
                        say(f"Re-planned after beat {i}: " + "; ".join(changes) + ". "
                            f"{len(items) - i} beats remain, budgets fitted to the {ch.target_words}-word target.",
                            intent="note")
                # Saved after every beat: a restart resumes at beat i + 1 from these segments.
                _checkpoint(s, run_id, "draft", {"items": items, "next": i, "segments": segments, "raws": raws,
                                                 "pool": pool, "rerank_log": rerank_log, "replans": replans,
                                                 "base": draft_base})
        if items:
            raw = "\n".join(raws)
            prose = "\n\n".join(x for x in segments if x)
            out["beat_report"] = outline.check_beats(items, segments)
            if replans:
                out["replans"] = replans
            if rerank_log:
                out["rerank"] = rerank_log
        elif "raw" in ds:
            raw = ds["raw"]
            prose = _clean_prose(raw)
        elif finished:
            prior = s.get(ChapterVersion, finished["version_id"])
            raw, prose = "", prior.text if prior else ""
        else:
            spec = "Write the full chapter prose now, then the [SCRIBE_STATE_UPDATE] block."
            pack = ctx.build(s, project_id, agent, task, chapter, instruction, task_spec=spec)
            raw = _complete(s, run_id, agent, pack.system, pack.user)
            prose = _clean_prose(raw)
            _checkpoint(s, run_id, "draft", {"raw": raw, "base": draft_base})
        if finished is None:
            if not prose.strip():
                raise ValueError("Incomplete draft. The chapter was left unchanged.")
            collect = review_policy.current(s, agent, "draft_facts") != "feedback"
            facts = mem.facts_from_scribe(raw) if collect else []
            if not facts and collect:
                facts = _bullets(_complete(s, run_id, agent,
                                           "You extract canon facts from fiction. Reply only with a bulleted list.",
                                           "List up to 5 new, specific story facts established in this chapter, "
                                           f"one per line starting with '- '.\n\n{prose[:12000]}"))[:5]
            run = s.get(Run, run_id)
            version_id, applied = _commit_draft(s, run_id, ch, prose, agent, run.model if run else "", pool,
                                                rerank_log, facts, expected=draft_base, revision=base_revision, number=chapter)
        else:  # an earlier attempt already committed the draft
            version_id, applied = finished.get("version_id"), finished.get("applied", True)
            facts = list(finished.get("facts") or [])
        if applied:
            finish = (_saved(s, run_id, "draft") or {}).get("finished", {})
            fact_mode = finish.get("fact_mode", "feedback")
            say(f"Drafted chapter {chapter}: {len(prose.split())} words.", intent="result")
            if facts and fact_mode == "propose":
                say("Proposed story facts:\n" + "\n".join(f"- {f}" for f in facts), intent="proposal",
                    actions=[{"label": "Save facts", "action": "save_facts", "facts": facts,
                              "chapter_id": ch.id, "expected_revision": base_revision + 1},
                             {"label": "Dismiss", "action": "dismiss"}])
            if fact_mode != "auto":
                facts = []
        else:
            facts = []
            say(f"Draft for chapter {chapter} saved as a proposal ({len(prose.split())} words).", intent="proposal",
                actions=[{"label": "Accept", "action": "accept", "expected_revision": base_revision,
                          "version_id": version_id},
                         {"label": "Reject", "action": "reject", "version_id": version_id}])
        out.update({"words": len(prose.split()), "facts": facts, "version_id": version_id, "applied": applied})

    elif task in ("edit", "revise"):
        if ch is None or chapter is None:  # revisions are always chapter-bound
            raise ValueError(f"Chapter {chapter} not found")
        spec = ("Edit this chapter. Return the FULL edited chapter inside [REVISED_CHAPTER] ... [/REVISED_CHAPTER], "
                "then the [EDITOR_STATE_UPDATE] block.") if task == "edit" else \
            ("Revise this chapter to address the note. Return the FULL revised chapter inside "
             "[REVISED_CHAPTER] ... [/REVISED_CHAPTER], then the [EDITOR_STATE_UPDATE] block.")
        saved_edit = _saved(s, run_id, "edit") or {}
        if saved_edit:
            prior_edit = s.get(ChapterVersion, saved_edit["version_id"])
            if not prior_edit or prior_edit.chapter_id != ch.id:
                raise ValueError("The saved edit no longer belongs to this chapter.")
            if saved_edit.get("applied"):
                return {"version_id": prior_edit.id, "applied": True}
            v, revised, summary = prior_edit, prior_edit.text, prior_edit.note
            pack, run = None, s.get(Run, run_id)
        else:
            pack = ctx.build(s, project_id, agent, task, chapter, instruction, task_spec=spec)
            raw = _complete(s, run_id, agent, pack.system, pack.user)
            m = re.search(r"\[REVISED_CHAPTER\](.*?)\[/REVISED_CHAPTER\]", raw, re.S)
            if not m or raw.count("[REVISED_CHAPTER]") != 1 or raw.count("[/REVISED_CHAPTER]") != 1:
                raise ValueError("Incomplete edit. The chapter was left unchanged.")
            revised = _clean_prose(m.group(1))
            if not revised:
                raise ValueError("Empty edit. The chapter was left unchanged.")
            if review_policy.current(s, agent, task) == "feedback":
                return {"applied": False, "skipped": "Permission changed"}
            upd = mem.parse_block_fields(raw, "EDITOR_STATE_UPDATE")
            summary = "; ".join(upd.get("Improvements_Made", [])[:4])
            run = s.get(Run, run_id)
            v = _version(s, ch, "revision" if task == "revise" else "edit", revised, agent, run.model if run else "",
                         note=summary, run=run)
        jobs.check(run_id)
        mode = review_policy.current(s, agent, task)
        if mode == "feedback":
            return {"applied": False, "skipped": "Permission changed"}
        if payload.get("proposal_only"):
            mode = "propose"
        applied = mode == "auto" and _set_text(
            s, ch, revised, status="revising", expected=base_text, revision=base_revision, number=chapter, run=run)
        if applied:
            say(f"Applied my {task} to chapter {chapter}." + (f" {summary}" if summary else ""), intent="result")
            out = {"version_id": v.id, "applied": True}
        else:
            # ask mode, or autopilot on a chapter the author changed meanwhile: propose, never overwrite
            conflict = mode == "auto"
            if conflict:
                _mark_conflict(s, v.id)
            verdict = judge.pairwise(lambda sy, us: _complete(s, run_id, agent, sy, us), ch.text, revised, v.id)
            judge.record_proposal(s, project_id, chapter, v.id, agent.id, verdict)
            lead = ("The chapter changed while I worked, so I did not overwrite it. " if conflict else "")
            say(f"{lead}Proposed {task} for chapter {chapter} ({len(revised.split())} words)."
                + (f"\n\n{summary}" if summary else ""), intent="proposal",
                actions=[{"label": "Accept", "action": "accept", "expected_revision": base_revision,
                          "version_id": v.id},
                         {"label": "Reject", "action": "reject", "version_id": v.id}])
            out = {"version_id": v.id, "applied": False}

    elif task == "check":
        # Persist deterministic evidence before any fallible model work. No state updates,
        # episode memory, handoffs or later pipeline steps can be triggered by a review.
        findings = continuity_findings(s, project_id, chapter) or []
        run = s.get(Run, run_id)
        if run:
            run.output = review_policy.report(findings, "INCOMPLETE", [], "pending")
            s.commit()
        issues: list[str] = []
        status, coverage = "INCOMPLETE", "missing_text"
        pack = None
        if ch and base_text and base_text.strip():
            listed = "\n".join(f"- {f['message']}" for f in findings[:20])
            spec = ("Review only. Return one [CONTINUITY_REPORT] with Status, Critical_Issues and Warnings. "
                    "Use [None] for empty lists. Do not update story state.\nKnown issues:\n" + listed)
            try:
                pack = ctx.build(s, project_id, agent, task, chapter, instruction, task_spec=spec)
                raw = _complete(s, run_id, agent, pack.system, pack.user)
                status, issues = review_policy.verdict(raw, chapter)
                coverage = "malformed" if status == "INCOMPLETE" else "complete"
            except jobs.Cancelled:
                raise
            except Exception:
                s.rollback()
                coverage = "failed"
        jobs.check(run_id)
        if ch:
            s.refresh(ch)
            if ch.revision != base_revision or ch.number != chapter:
                status, issues, coverage = "INCOMPLETE", [], "stale"
        out = review_policy.report(findings, status, issues, coverage)
        out["context"] = pack.meta() if pack else {}
        if out["issues"]:
            body = f"Continuity objection on chapter {chapter}:\n" + "\n".join(f"- {x}" for x in out["issues"][:8])
            if coverage != "complete":
                body += f"\nModel review incomplete ({coverage})."
            review_target = {"chapter_id": ch.id, "expected_revision": base_revision} if ch else {}
            say(body, intent="objection", actions=[
                {"label": "Fix in text", "action": "fix", **review_target},
                {"label": "This is intentional", "action": "intentional", **review_target,
                 "keys": [f["key"] for f in findings if f.get("key")]},
            ] if ch and coverage != "stale" else [])
        elif status == "PASS":
            say(f"Continuity check on chapter {chapter}: clean.", intent="result")
        else:
            say(f"Continuity check incomplete ({coverage}). Review chapter {chapter} again.", intent="result")
        return out

    elif task == "voice":
        spec = "Assess this chapter's voice against the style guide and end with the [STYLE_STATE_UPDATE] block."
        pack = ctx.build(s, project_id, agent, task, chapter, instruction, task_spec=spec)
        raw = _complete(s, run_id, agent, pack.system, pack.user)
        upd = mem.parse_block_fields(raw, "STYLE_STATE_UPDATE")
        drift = upd.get("Drift_Detected", [])
        score = (upd.get("Consistency_Score") or [""])[0]
        say(f"Voice check on chapter {chapter}" + (f": consistency {score}" if score else "") +
            (f". {len(drift)} drift notes." if drift else "."), intent="result")
        return {"consistency": score, "drift": drift, "context": pack.meta()}
    else:
        pack = None

    meta = pack.meta() if pack else {}
    out["context"] = meta
    run = s.get(Run, run_id)
    if run:
        run.output = {**(run.output or {}), "context": meta}
        s.add(run)
        s.commit()

    summary = out.get("reply") or ""
    mem.remember(s, project_id, "episode",
                 f"{agent.name} ran {task}" + (f" on chapter {chapter}" if chapter is not None else "")
                 + (f": {summary[:160]}" if summary else "") + (f" (note: {instruction[:120]})" if instruction else ""),
                 agent_id=agent.id, chapter=chapter, source=f"run:{run_id}", importance=0.3)

    remaining = list(payload.get("pipeline") or [])
    if remaining and ((task == "draft" and not out.get("applied")) or
                      (task in ("edit", "revise") and mode == "auto" and not out.get("applied"))):
        say("Pipeline paused. Review the conflicting version before continuing.", intent="note")
        return out
    if remaining and chapter is not None:
        nxt_task = remaining[0]
        nxt = pick_agent(s, project_id, nxt_task, chapter)
        if nxt:
            say(f"{task.capitalize()} is done. Over to {nxt.name} to {nxt_task}.", intent="handoff",
                recipients=[nxt.id])
            pid, nid, tid, rest = project_id, nxt.id, thread_id, remaining[1:]
            idx, total = int(payload.get("pipeline_index") or 0) + 1, int(payload.get("pipeline_total") or 0)
            followups.append(lambda: run_task(pid, nid, nxt_task, chapter, "", thread_id=tid, pipeline=rest,
                                              pipeline_index=idx, pipeline_total=total))
    return out


def _chat_spec(s: Session, project_id: str, agent: Agent) -> str:
    team = ", ".join(f"@{a.name} ({a.role})" for a in ensure_cast(s, project_id) if a.enabled and a.id != agent.id)
    return (f"You are {agent.name}, replying in the writers' room. Answer the latest message briefly "
            "(under 150 words), in plain prose, from your role. If a teammate should act, add a separate line "
            "exactly like `HANDOFF @<Name>: <request>`. Only hand off when it is genuinely needed. "
            f"Your teammates: {team}.")


def _handoff(s: Session, project_id: str, thread_id: str | None, src: Agent, target: Agent, request: str,
             chapter: int | None, hops: int, run_id: str, followups: list) -> None:
    if not thread_id:
        return
    next_hop = hops + 1
    task = infer_task(request, chapter)
    if next_hop > MAX_HOPS:
        post(s, project_id, thread_id, f"agent:{src.id}", request, intent="handoff", recipients=[target.id],
             run_id=run_id)
        post(s, project_id, thread_id, "system",
             f"Handoff chain stopped after {MAX_HOPS} hops. Reply to continue.", intent="note")
        return
    mode = review_policy.current(s, target, "handoff")
    if mode == "feedback":
        post(s, project_id, thread_id, f"agent:{src.id}", request, intent="note", run_id=run_id)
        return
    if mode == "auto":
        post(s, project_id, thread_id, f"agent:{src.id}", request, intent="handoff", recipients=[target.id],
             run_id=run_id)
        tgt_id = target.id
        followups.append(lambda: run_task(project_id, tgt_id, task, chapter, request, thread_id=thread_id,
                                          hops=next_hop))
    else:
        post(s, project_id, thread_id, f"agent:{src.id}", request, intent="handoff", recipients=[target.id],
             run_id=run_id, actions=[{"label": "Approve", "action": "run", "hops": next_hop, "task": task},
                                     {"label": "Skip", "action": "dismiss"}])


# ---- author entry points -------------------------------------------------------------------

UNVERIFIED = "Unverified general discussion\n\n"


def _linked(s: Session, project_id: str) -> bool:
    return s.exec(select(UniverseMembership).where(UniverseMembership.project_id == project_id)).first() is not None


def _research_request(mentioned: list[Agent], body: str) -> tuple[str, bool]:
    """Default linked researcher requests to review, regardless of punctuation or other mentions."""
    labels = {name for a in mentioned for name in (a.name, a.name.split()[0], a.role)}
    pattern = "|".join(re.escape(label) for label in sorted(labels, key=len, reverse=True))
    query = re.sub(rf"(?:^|(?<=\s))@(?:{pattern})(?!\w)", "", body, flags=re.I).strip(" ,:\t\n")
    if len(mentioned) == 1 and query.casefold().startswith("general:") and query[8:].strip():
        return "", True
    if query.casefold().startswith("canon:"):
        query = query[6:].strip()
    return query or body, False


def author_message(session: Session, project_id: str, thread: Thread, body: str) -> tuple[Message, list[Run], str]:
    agents = [a for a in ensure_cast(session, project_id) if a.enabled]
    mentioned = parse_mentions(agents, body)
    if mentioned:
        access.legacy_only(session, project_id)
    question, general = "", False
    if any(a.role == "researcher" for a in mentioned) and _linked(session, project_id):
        question, general = _research_request(mentioned, body)
    msg = post(session, project_id, thread.id, "author", body, intent="question" if mentioned else "note",
               recipients=[a.id for a in mentioned])
    if question:
        return msg, [], question
    options = {"general_research": True} if general else {}
    runs = [run_task(project_id, a.id, "chat", thread.chapter, body, thread_id=thread.id, hops=0,
                     **options) for a in mentioned]
    return msg, runs, ""


def _claim_actions(session: Session, message_id: str, *, commit: bool = True) -> bool:
    """Atomically take the quick replies off a message. True only for the request that found them
    still there: the conditional UPDATE is one statement, so two requests that both read the
    message cannot both win. Accept commits together with the chapter write."""
    n = session.execute(text("UPDATE message SET actions = :empty WHERE id = :id AND CAST(actions AS TEXT) <> '[]'"),
                        {"empty": "[]", "id": message_id}).rowcount  # type: ignore[attr-defined]  # CursorResult at runtime
    if commit:
        session.commit()
    return n == 1


def _restore_actions(session: Session, message_id: str, actions: list) -> None:
    import json

    session.execute(text("UPDATE message SET actions = :a WHERE id = :id"),
                    {"a": json.dumps(actions), "id": message_id})
    session.commit()


def execute_action(session: Session, project_id: str, msg: Message, action: str) -> dict:
    """Run a quick-reply action on a message. Returns {"ok", "runs": [...], "note"}.

    The quick replies are claimed atomically before anything runs, so a double click or two
    requests racing on the same card cannot both execute it: the second one raises ValueError
    (the route answers 409). If the action then fails, the replies are put back."""
    spec = next((a for a in msg.actions or [] if a.get("action") == action), None)
    if spec is None or action == "remember":
        return _execute_action(session, project_id, msg, action, spec)
    original = list(msg.actions or [])
    # The accept card and the chapter must either both commit or both survive a crash.
    if action in ("accept", "intentional", "save_facts"):
        if not _claim_actions(session, msg.id, commit=False):
            raise ValueError("This has already been handled.")
        return _execute_action(session, project_id, msg, action, spec)
    if not _claim_actions(session, msg.id):
        raise ValueError("This has already been handled.")
    try:
        return _execute_action(session, project_id, msg, action, spec)
    except Exception:
        session.rollback()
        _restore_actions(session, msg.id, original)
        raise


def _execute_action(session: Session, project_id: str, msg: Message, action: str, spec: dict | None) -> dict:
    thread = session.get(Thread, msg.thread_id)
    chapter = thread.chapter if thread else None
    runs: list[Run] = []
    note = ""
    if action == "remember":
        m = mem.remember(session, project_id, "preference", msg.body, chapter=chapter, source=f"message:{msg.id}",
                         importance=0.8)
        return {"ok": True, "runs": [], "memory_id": m.id, "note": "Remembered."}
    if spec is None:
        raise ValueError(f"Action '{action}' is not available on this message")
    ch = get_chapter(session, project_id, chapter) if chapter is not None else None
    if action in ("fix", "intentional", "save_facts") and (
        not ch or ch.id != spec.get("chapter_id") or not claim(
            session, ch, revision=spec["expected_revision"], number=ch.number, snapshot=True
        )
    ):
        raise ValueError("The chapter changed. Request a fresh review.")
    if action == "save_facts":
        source = session.get(Run, msg.run_id) if msg.run_id else None
        agent = session.get(Agent, source.agent_id) if source and source.agent_id else None
        finished = ((source.checkpoint or {}).get("draft") or {}).get("finished", {}) if source else {}
        if (not source or source.project_id != project_id or source.task != "draft" or not agent
                or agent.project_id != project_id or review_policy.current(session, agent, "draft_facts") == "feedback"
                or finished.get("fact_mode") != "propose" or finished.get("facts") != spec["facts"]
                or finished.get("approved")):
            raise ValueError("Story fact approval unavailable.")
        draft = source.checkpoint["draft"]
        source.checkpoint = {**source.checkpoint, "draft": {**draft, "finished": {**finished, "approved": True}}}
        if ch is None:
            raise ValueError("The reviewed chapter is unavailable.")
        for fact in spec["facts"]:
            story.capture(session, project_id, fact, "draft", f"message:{msg.id}", chapter,
                          [story.extracted(ch, fact)], approved=True)
        session.commit()
        note = "Saved the approved story facts."
    elif action == "run":
        target_id = (msg.recipients or [None])[0]
        target = session.get(Agent, target_id) if target_id else None
        if not target or target.project_id != project_id or review_policy.current(session, target, "handoff") == "feedback":
            raise ValueError("Handoff target unavailable")
        runs.append(run_task(project_id, target.id, spec.get("task") or "chat", chapter, msg.body,
                             thread_id=msg.thread_id, hops=int(spec.get("hops") or 1)))
        note = f"Approved. {target.name} is on it."
    elif action == "dismiss":
        note = "Skipped."
    elif action == "accept":
        v = session.get(ChapterVersion, spec.get("version_id"))
        if not v or not ch:
            raise ValueError("Version not found")
        if "expected_revision" not in spec:
            raise ValueError("This older proposal needs a new review in Versions.")
        if v.chapter_id != ch.id or not _set_text(
            session, ch, v.text, status="revising", revision=spec.get("expected_revision"), number=chapter
        ):
            raise ValueError("The chapter changed. Compare the proposal in Versions before restoring it.")
        judge.record_decision(session, v.id, "accept")
        from . import reflect  # local: reflect imports this module

        reflect.schedule(project_id, ch.number)
        note = "Accepted. The chapter text now uses this revision. The cast is reflecting on it."
    elif action == "reject":
        judge.record_decision(session, spec.get("version_id"), "reject")
        note = "Rejected. The revision stays in version history."
    elif action == "intentional":
        for key in spec.get("keys") or [f"review:{msg.id}"]:
            if session.exec(select(ContinuityExemption).where(
                ContinuityExemption.project_id == project_id, ContinuityExemption.finding_key == key
            )).first():
                continue
            exemption = ContinuityExemption(project_id=project_id, finding_key=key, reason="Author: intentional")
            session.add(exemption)
            mem.remember(session, project_id, "decision", f"Intentional, not a continuity error: {msg.body[:400]}",
                         chapter=chapter, source=f"exemption:{exemption.id}", importance=0.8, commit=False)
        session.commit()
        note = "Marked intentional. The Guardian will remember."
    elif action == "fix":
        editor = pick_agent(session, project_id, "revise", chapter)
        if not editor or chapter is None:
            raise ValueError("No editor available")
        session.commit()  # release the snapshot lock before submitting work
        runs.append(run_task(project_id, editor.id, "revise", chapter, f"Fix this continuity problem:\n{msg.body}",
                             thread_id=msg.thread_id, proposal_only=True,
                             target_base=(spec["chapter_id"], spec["expected_revision"])))
        note = f"{editor.name} is revising to fix it."
    refreshed = session.get(Message, msg.id)
    if refreshed is None:
        raise ValueError("Message not found")
    msg = refreshed
    msg.actions = []
    session.add(msg)
    session.commit()
    if thread and note:
        post(session, project_id, thread.id, "system", note, intent="note")
    return {"ok": True, "runs": [r.id for r in runs], "note": note}


def start_pipeline(session: Session, project_id: str, chapter: int, steps: list | None = None,
                   target_base: tuple[str, int] | None = None) -> Run:
    steps = [t for t in (steps or PIPELINE) if t in TASKS]
    first = pick_agent(session, project_id, steps[0], chapter)
    if not first:
        raise ValueError(f"No enabled agent for {steps[0]}")
    t = chapter_thread(session, project_id, chapter)
    post(session, project_id, t.id, "system", f"Pipeline started: {' → '.join(steps)}.", intent="note")
    return run_task(project_id, first.id, steps[0], chapter, "", thread_id=t.id, pipeline=steps[1:],
                    pipeline_index=1, pipeline_total=len(steps), target_base=target_base)
