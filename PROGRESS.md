# 진행 기록

기록일: 2026-12-11

## 이번 세션에서 한 일

1. `DEVLOG.md`를 읽고 프로젝트를 요약했다.
2. `PRD.md`를 작성했다. 근거는 DEVLOG뿐이었다.
3. 코드(`main.py`, `llm.py`, `store.py`, `static/index.html`)를 읽고 프로젝트 개요, 기술 스택, 아키텍처를 정리했다.
4. 사용자가 정리 내용을 바탕으로 `CLAUDE.md`를 작성했고, 검토 후 아래를 고쳤다.
   - 실행 커맨드를 npm에서 Python 기준으로 교체
     - 의존성 설치: `pip install -r requirements.txt`
     - 개발 서버: `uvicorn main:app --reload` (실제로 실행해 확인하지는 않음)
   - "쓰지 않는 코드" 섹션 추가 (`/api/start`, `/api/next`, `/api/choice`, `/api/react`, `llm.py`의 `SYSTEM`·스키마·`ask()`, `seeds.py`)
   - DEVLOG의 작업 원칙 네 가지 추가
   - 기술 스택에 "로그 저장(선택 사항)" 한 줄 추가
   - "규칙" 섹션과 `SPEC.md` 언급은 사용자 요청으로 그대로 둠

## 결정된 것

- `SPEC.md`는 나중에 만든다. 지금은 저장소에 없다.
- Postgres는 선택 사항으로 둔다. 로그 저장용이며 게임 동작에는 필요 없다. `DATABASE_URL`이 없으면 `data/events.jsonl`에 쓴다.
- "규칙" 섹션은 건드리지 않는다.

## 확인한 것과 확인하지 못한 것

확인함:
- 현재 경로는 `/api/chat` → `llm.chat()`이다. 서버는 상태가 없고 브라우저가 대화 전체를 보낸다.
- 하루 호출 상한(`DAILY_LLM_CAP`, 기본 4000), 로그 실패 무시, `/admin/logs`(`ADMIN_KEY` 필요)가 있다.
- Render 무료 Postgres는 생성 후 30일에 만료되고, 14일 유예 뒤 삭제된다. 1GB, 백업 없음, 워크스페이스당 1개다. (검색으로 확인한 2026-12-11 기준 정보. 신청 전에 [Render 문서](https://render.com/docs/free)로 재확인 필요)

확인하지 못함:
- 실제 배포처가 Render인지 (코드 주석에만 언급됨)
- `uvicorn main:app --reload`로 서버가 뜨는지
- 실제 배포에서 쓰는 모델 (환경 변수에 따라 다름)
- `PRD.md`는 코드를 읽기 전에 쓴 것이라 하루 호출 상한, Postgres 로그, 관리자 조회가 반영돼 있지 않다.

## 나중에 할 일

- [ ] Postgres 신청 여부 결정 (외부 테스트가 한 달 안이면 무료로 충분. 만료 전에 `/admin/logs`로 백업)
- [ ] `SPEC.md` 작성
- [ ] `PRD.md`에 하루 호출 상한, Postgres 로그, 관리자 조회 반영 (사용자 확인 필요)
- [ ] DEVLOG의 다음 단계 (아래는 DEVLOG 기준, 이번 세션에서는 착수하지 않음)
  - 리액션 한 문장 먼저 보여주기
  - 쿠폰 화면, 속도 개선을 하나씩 다시 올리기
  - 가족 밖 두세 명 테스트
  - 점수제 (재미가 확인된 뒤)

## 상태

- 이번 세션에서 새로 만든 파일은 `PRD.md`와 이 파일이다. 수정한 파일은 `CLAUDE.md`다. 게임 코드와 프롬프트는 수정하지 않았다.
- 커밋하지 않았다.
