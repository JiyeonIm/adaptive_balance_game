"""적응형 밸런스 게임 실험용 서버.

게임 상태는 브라우저가 들고 있고, 서버는 다음 질문과 리액션을 만들어 주며 로그만 남긴다.
"""

import datetime
import json
import os
import random
import re
import threading
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from dotenv import load_dotenv
from pydantic import BaseModel, Field

# llm, store 가 불러올 때 환경 변수를 읽으므로 그보다 먼저 .env 를 올린다.
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

import llm  # noqa: E402
import store
from seeds import SEEDS, TOPICS

ROUNDS_PER_GAME = 5
DAILY_LLM_CAP = int(os.environ.get("DAILY_LLM_CAP", "4000"))
ADMIN_KEY = os.environ.get("ADMIN_KEY", "")
_BASE = os.path.dirname(os.path.abspath(__file__))

app = FastAPI(docs_url=None, redoc_url=None)

_cap_lock = threading.Lock()
_cap_day = None
_cap_count = 0


def _under_cap() -> bool:
    """하루 모델 호출 상한. 넘으면 질문 은행과 기본 멘트로만 진행한다."""
    global _cap_day, _cap_count
    today = datetime.date.today()
    with _cap_lock:
        if _cap_day != today:
            _cap_day, _cap_count = today, 0
        if _cap_count >= DAILY_LLM_CAP:
            return False
        _cap_count += 1
        return True


class OptionIn(BaseModel):
    name: str = Field(max_length=80)
    lines: list[str] = Field(max_length=6)
    catch: str = Field(max_length=200)
    trait: str = Field(default="", max_length=40)


class QuestionIn(BaseModel):
    title: str = Field(max_length=80)
    topic: str = Field(max_length=20)
    a: OptionIn
    b: OptionIn
    common: str = Field(default="", max_length=200)
    seed_id: int | None = None
    dim: str = Field(default="", max_length=20)


class RoundIn(BaseModel):
    question: QuestionIn
    choice: Literal["a", "b"]
    comment: str = Field(default="", max_length=200)
    ms: int = Field(default=0, ge=0)
    lead: str = Field(default="", max_length=600)  # 이 질문과 함께 화면에 나왔던 진행자의 말


class GameIn(BaseModel):
    sid: str = Field(min_length=8, max_length=64)
    game_no: int = Field(default=1, ge=1, le=50)
    topics: list[str] = Field(default_factory=list, max_length=8)
    note: str = Field(default="", max_length=200)
    rounds: list[RoundIn] = Field(default_factory=list, max_length=ROUNDS_PER_GAME)
    past: list[RoundIn] = Field(default_factory=list, max_length=100)
    spec: bool = False  # 고르기 전에 미리 만들어 두는 호출. 마지막 라운드의 선택은 가정이다.


class FeedbackIn(BaseModel):
    sid: str = Field(min_length=8, max_length=64)
    game_no: int = Field(ge=1, le=50)
    kind: Literal["fun", "again", "quit"]
    value: str = Field(default="", max_length=20)


def _topics(game: GameIn) -> list[str]:
    chosen = [t for t in game.topics if t in TOPICS]
    return chosen or list(TOPICS)


def _allowed_topics(game: GameIn) -> list[str]:
    """이번 판에서 두 번 쓴 주제는 빼고, 아직 안 쓴 주제를 앞에 둔다."""
    chosen = _topics(game)
    used = [r.question.topic for r in game.rounds]
    allowed = [t for t in chosen if used.count(t) < 2] or chosen
    return sorted(allowed, key=lambda t: used.count(t))


def _pick_seed(game: GameIn) -> dict | None:
    used_ids = {r.question.seed_id for r in game.rounds + game.past if r.question.seed_id}
    used_topics = {r.question.topic for r in game.rounds}
    dims_now = {r.question.dim for r in game.rounds}
    dims_past = {r.question.dim for r in game.past}
    chosen = _topics(game)
    pool = [s for s in SEEDS if s["seed_id"] not in used_ids and s["topic"] in chosen]
    # 이번 판에 이미 물어본 성향 축은 피하고, 가능하면 이전 판에서도 안 물어본 축을 고른다.
    candidates = pool
    for keep in (
        lambda s: s["dim"] not in dims_now,
        lambda s: s["topic"] not in used_topics,
        lambda s: s["dim"] not in dims_past,
    ):
        narrowed = [s for s in candidates if keep(s)]
        candidates = narrowed or candidates
    if not candidates:
        return None
    seed = dict(random.choice(candidates))
    if random.random() < 0.5:  # 한쪽 위치만 계속 누르는 버릇이 결과를 흐리지 않게 좌우를 섞는다.
        seed["a"], seed["b"] = seed["b"], seed["a"]
    return seed


def _any_seed(game: GameIn) -> dict:
    """모델을 못 쓸 때의 마지막 대체. 주제 제한을 풀고, 다 썼으면 다시 쓴다."""
    used_ids = {r.question.seed_id for r in game.rounds + game.past if r.question.seed_id}
    pool = [s for s in SEEDS if s["seed_id"] not in used_ids] or SEEDS
    return dict(random.choice(pool))


_CANNED = ["오케이, 접수.", "ㅋㅋ 그럴 줄은 몰랐네.", "좋아, 다음 거 간다.", "흠, 그렇단 말이지.", "알겠어. 이제 좀 더 세게 간다."]


def _dump(game: GameIn) -> dict:
    return {
        "rounds": [r.model_dump() for r in game.rounds],
        "past": [r.model_dump() for r in game.past],
    }


def _ask(schema, game: GameIn, tail: str = ""):
    if not _under_cap():
        raise llm.LLMUnavailable("daily cap reached")
    data = _dump(game)
    topics = [t for t in game.topics if t in TOPICS]
    return llm.ask(schema, llm.build_messages(topics, game.note, data["rounds"], data["past"], tail))


def _strip(text: str, prefix: str) -> str:
    """화면이 붙이는 머리말("단,", "둘 다", "포기한 것:")을 모델이 또 쓴 경우 떼어 낸다."""
    return re.sub(rf"^(?:{prefix}\s*)+", "", text.strip())


def _clean(q: dict) -> dict:
    for side in ("a", "b"):
        q[side]["catch"] = _strip(q[side]["catch"], r"(?:단\s*,|대신\s|걸리는 조건\s*:)")
    q["common"] = _strip(q.get("common", ""), r"둘 다\s")
    return q


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _problem(q: dict, game: GameIn) -> str:
    """모델이 만든 질문이 중복인지 본다. 문제가 없으면 빈 문자열."""
    seen = {_norm(o.name) for r in game.rounds + game.past for o in (r.question.a, r.question.b)}
    for side in ("a", "b"):
        if _norm(q[side]["name"]) in seen:
            return f'"{q[side]["name"]}"은 이미 나온 선택지다'
    if _norm(q["a"]["name"]) == _norm(q["b"]["name"]):
        return "A와 B의 이름이 같다"
    shared = {_norm(x) for x in q["a"]["lines"]} & {_norm(x) for x in q["b"]["lines"]}
    if len(shared) >= 2:
        return "A와 B의 조건이 거의 똑같다. 같이 넣을 조건은 common에만 쓴다"
    return ""


def _turn(game: GameIn):
    """질문을 받아 보고 중복이면 이유를 알려 주고 한 번만 다시 받는다."""
    turn = _ask(llm.Turn, game)
    question = _clean(turn.question.model_dump())
    why = _problem(question, game)
    if why:
        print(f"[turn] retry: {why}", flush=True)
        turn = _ask(llm.Turn, game, llm.TAIL_RETRY.format(why=why))
        question = _clean(turn.question.model_dump())
    return turn.reaction, question


def _picked(r: RoundIn) -> str:
    return (r.question.a if r.choice == "a" else r.question.b).name


def _report(game: GameIn, lines: list[str], verdict: str) -> dict:
    """고른 것의 이름은 서버가 붙이고, 모델은 한마디만 쓴다."""
    items = [
        {"pick": _picked(r), "line": _strip(lines[i], r"포기한 것\s*:") if i < len(lines) else ""}
        for i, r in enumerate(game.rounds)
    ]
    return {"items": items, "verdict": verdict}


def _fallback_report(game: GameIn) -> dict:
    return _report(game, [], "오늘도 야무지게 골랐네. 다음 판엔 더 못 고르게 해줄게.")


@app.get("/")
def index():
    return FileResponse(os.path.join(_BASE, "static", "index.html"))


@app.get("/api/health")
def health():
    return {"ok": True, "provider": llm.provider_name()}


@app.post("/api/start")
def start(game: GameIn):
    game.rounds = []
    question, opener = None, ""
    # 시작할 때 쓴 말이 있으면 모델이 그걸로 첫 질문을 만든다. 없으면 은행에서 바로 꺼내 기다림 없이 시작한다.
    if not game.note:
        question = _pick_seed(game)
    if question is None:
        try:
            opener, question = _turn(game)
        except llm.LLMUnavailable as exc:
            print(f"[start] {exc}", flush=True)
            question = _pick_seed(game) or _any_seed(game)
    store.log(game.sid, "start", {
        "game_no": game.game_no, "topics": game.topics, "note": game.note,
        "provider": llm.provider_name(), "reaction": opener, "question": question,
    })
    return {"reaction": opener, "question": question, "round": 1, "total": ROUNDS_PER_GAME}


@app.post("/api/next")
def next_round(game: GameIn):
    n = len(game.rounds)
    if n == 0:
        raise HTTPException(400, "no rounds")
    tag = {"game_no": game.game_no, "spec": game.spec, "for_choice": game.rounds[-1].choice}

    if n >= ROUNDS_PER_GAME:
        try:
            rep = _ask(llm.Report, game, llm.TAIL_REPORT)
            out = {"reaction": rep.reaction, "report": _report(game, rep.lines, rep.verdict)}
        except llm.LLMUnavailable as exc:
            print(f"[report] {exc}", flush=True)
            out = {"reaction": random.choice(_CANNED), "report": _fallback_report(game)}
        store.log(game.sid, "report", {**tag, **out})
        return out

    try:
        reaction, question = _turn(game)
    except llm.LLMUnavailable as exc:
        print(f"[next] {exc}", flush=True)
        reaction, question = random.choice(_CANNED), _pick_seed(game) or _any_seed(game)
    store.log(game.sid, "question", {**tag, "round": n + 1, "reaction": reaction, "question": question})
    return {"reaction": reaction, "question": question, "round": n + 1, "total": ROUNDS_PER_GAME}


@app.post("/api/choice")
def choice(game: GameIn):
    """실제로 고른 것을 기록한다. 질문은 미리 만들어 두므로 선택 기록은 따로 받는다."""
    if not game.rounds:
        raise HTTPException(400, "no rounds")
    store.log(game.sid, "choice", {"game_no": game.game_no, "round": len(game.rounds), **game.rounds[-1].model_dump()})
    return {"ok": True}


@app.post("/api/react")
def react(game: GameIn):
    """한마디를 쓴 경우에만 부른다. 미리 만든 리액션 대신 그 말을 받아친 리액션을 돌려준다."""
    n = len(game.rounds)
    if n == 0:
        raise HTTPException(400, "no rounds")
    try:
        reaction = _ask(llm.Reaction, game, llm.TAIL_REACTION).reaction
    except llm.LLMUnavailable as exc:
        print(f"[react] {exc}", flush=True)
        reaction = ""
    store.log(game.sid, "reaction", {"game_no": game.game_no, "round": n, "reaction": reaction})
    return {"reaction": reaction}


@app.post("/api/feedback")
def feedback(fb: FeedbackIn):
    store.log(fb.sid, "feedback", fb.model_dump(exclude={"sid"}))
    return {"ok": True}


@app.get("/admin/logs")
def admin_logs(key: str = "", limit: int = 2000):
    if not ADMIN_KEY or key != ADMIN_KEY:
        raise HTTPException(404)
    return store.recent(min(max(limit, 1), 20000))


# ---------------------------------------------------------------------------
# 원문 모드. 화면은 지금 이 경로만 쓴다. 위의 /api/start, /api/next 등은 남겨 두었지만 쓰지 않는다.
# ---------------------------------------------------------------------------

class MsgIn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class ChatIn(BaseModel):
    sid: str = Field(min_length=8, max_length=64)
    game_no: int = Field(default=1, ge=1, le=50)
    messages: list[MsgIn] = Field(min_length=2, max_length=120)


def _check_chat(body: ChatIn) -> list[dict]:
    """/api/chat 과 /api/chat_stream 이 같이 쓰는 검사. 통과하면 사용자 말을 로그에 남기고 호출 횟수를 센다."""
    msgs = [m.model_dump() for m in body.messages]
    if msgs[0]["role"] != "assistant" or msgs[-1]["role"] != "user":
        raise HTTPException(400, "bad order")
    if any(a["role"] == b["role"] for a, b in zip(msgs, msgs[1:])):
        raise HTTPException(400, "roles must alternate")
    if any(m["role"] == "user" and len(m["content"]) > 300 for m in msgs):
        raise HTTPException(400, "message too long")
    store.log(body.sid, "said", {"game_no": body.game_no, "turn": len(msgs), "text": msgs[-1]["content"]})
    if not _under_cap():
        raise HTTPException(503, "daily cap reached")
    return msgs


@app.post("/api/chat_stream")
def chat_stream(body: ChatIn):
    """/api/chat 과 같은 일을 하되 답을 줄 단위 JSON(NDJSON)으로 흘려 보낸다.

    {"d": "조각"} 이 여러 번, 끝나면 {"done": true, "reply": "전체 글"}. 실패하면 {"error": true}.
    """
    msgs = _check_chat(body)

    def events():
        parts = []
        try:
            for piece in llm.chat_stream(msgs):
                parts.append(piece)
                yield json.dumps({"d": piece}, ensure_ascii=False) + "\n"
        except llm.LLMUnavailable as exc:
            print(f"[chat_stream] {exc}", flush=True)
            yield json.dumps({"error": True}) + "\n"
            return
        reply = "".join(parts).strip()
        store.log(body.sid, "reply", {
            "game_no": body.game_no, "turn": len(msgs) + 1, "text": reply,
            "provider": llm.provider_name(),
        })
        yield json.dumps({"done": True, "reply": reply}, ensure_ascii=False) + "\n"

    return StreamingResponse(
        events(), media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/chat")
def chat(body: ChatIn):
    msgs = _check_chat(body)
    try:
        reply = llm.chat(msgs)
    except llm.LLMUnavailable as exc:
        print(f"[chat] {exc}", flush=True)
        raise HTTPException(503, "model unavailable")
    store.log(body.sid, "reply", {
        "game_no": body.game_no, "turn": len(msgs) + 1, "text": reply,
        "provider": llm.provider_name(),
    })
    return {"reply": reply}
