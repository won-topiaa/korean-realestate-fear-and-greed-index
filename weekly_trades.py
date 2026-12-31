"""매주 실거래 넣기 (weekly-update.yml): 최근 3개 계약월(이번 달과 지난 두 달)의 서울·수도권·광역시 실거래를 다시 받아 저장소에 넣는다.

실거래는 계약 후 30일 안에 신고되고 해제도 늦게 들어오므로, 단지 검색·신고가·모의 투자가 한 달을 기다리지 않게 매주 받는다
(받은 뒤 '화면만 다시 배포'가 저장소 자료로 세 화면을 다시 계산한다). 지수는 그대로 매달 20일에만 계산한다:
월간 갱신이 최근 4개월을 다시 받아 통째로 바꾸므로, 지수에 쓰는 자료는 주간 갱신이 있든 없든 같다.
월간 갱신 무렵(KST 18~22일, 아직 안 끝났을 때)은 쉰다 (그날 호출 한도를 월간 갱신이 쓰게, 저장소 파일이 겹치지 않게).

결과는 data/weekly_state.json에 남긴다 (그 주 월요일, 결과, 시도 횟수). 예비 실행(월·화요일)은 이 기록을 보고
이번 주에 다 받았으면 건너뛰고, 일부 달만 받았으면 TRIES번까지 다시 받는다. 다 받은 달은 done에 적어 두고 다음 시도는 못 받은 달만
받는다 (2026-12-28 주: 서버가 느려 매번 첫 달부터 다시 받다가 세 번 모두 마지막 달 차례가 오지 않았음). 사이트의 status.json과 감시(register/worker.js)도 이 기록을 본다.

사용: python weekly_trades.py           (.env에 DATA_GO_KR_KEY)
      python weekly_trades.py --check   # 이번 주에 받을 차례면 due, 아니면 done (호출 없음, 패키지 없이 돎)
종료 코드: 0 받음(일부 달 실패 포함)·이미 받음 · 2 월간 갱신 무렵이라 건너뜀 · 1 서울·지역 모두 못 받음
"""
import datetime as dt
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "data" / "weekly_state.json"
KST = dt.timezone(dt.timedelta(hours=9))
BACK = 2   # 이번 달 + 지난 두 달 (월간 갱신은 4)
TRIES = 3  # 일부 달만 받은 주에 다시 받아 보는 횟수 (예비 실행마다 한 번)
BUDGET = {"서울": 15, "수도권·광역시": 30}  # 분. 보통 2분·6분 (2026-10-25: 75회·294회 호출). 서버가 늘어지면 끊고 다음 예비 실행에


def monday(now=None):
    d = (now or dt.datetime.now(KST)).date()
    return (d - dt.timedelta(days=d.weekday())).isoformat()


def load():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def months(now=None):
    """이번 주에 받을 계약월 (이번 달과 지난 BACK달)."""
    d = (now or dt.datetime.now(KST)).date()
    n = d.year * 12 + d.month - 1
    return [f"{k // 12}{k % 12 + 1:02d}" for k in range(n - BACK, n + 1)]


def done(name, now=None):
    """이번 주에 이미 저장소에 넣은 달."""
    t = load().get("trades") or {}
    return (t.get("done") or {}).get(name, []) if t.get("week") == monday(now) else []


def mark(name, saved, now=None):
    """저장소에 넣은 달을 바로 적는다 (그 뒤에 끊겨도 다음 시도가 이어받게). 결과·시도 횟수는 save가 적는다."""
    now = now or dt.datetime.now(KST)
    s = load()
    t = s.get("trades") or {}
    if t.get("week") != monday(now):
        t = {"week": monday(now), "result": "partial", "at": now.isoformat(timespec="minutes"), "tries": 0, "note": ""}
    t["done"] = {**(t.get("done") or {}), name: sorted({*(t.get("done") or {}).get(name, []), *saved})}
    s["trades"] = t
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=1) + "\n")


def due(state=None, now=None, manual=False):
    """manual=True(손으로 돌린 실행)면 횟수를 다 썼어도 못 받은 달이 있으면 받는다."""
    t = (state if state is not None else load()).get("trades") or {}
    if t.get("week") != monday(now):
        return True
    return t.get("result") in ("partial", "failed") and (manual or t.get("tries", 0) < TRIES)


def save(result, note, now=None):
    now = now or dt.datetime.now(KST)
    s = load()
    t = s.get("trades") or {}
    same = t.get("week") == monday(now)
    tries = t.get("tries", 0) + 1 if same else 1
    had = {"done": t["done"]} if same and t.get("done") else {}
    s["trades"] = {"week": monday(now), "result": result, "at": now.isoformat(timespec="minutes"), "tries": tries, "note": note[:300], **had}
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=1) + "\n")


def main():
    import update_pipeline as P
    from automation.backfill_left import monthly_busy

    if monthly_busy():
        print("월간 갱신 무렵이라 건너뜀 (월간 갱신이 최근 4개월을 받음)")
        save("skipped", "월간 갱신 무렵이라 월간 갱신이 받음")
        return 2
    ok, partial, notes = 0, False, []
    for name, fn in [("서울", P.refresh_molit), ("수도권·광역시", P.refresh_molit_regions)]:
        have = done(name)
        if set(months()) <= set(have):
            ok += 1
            notes.append(f"{name}: 이번 주에 이미 다 받음")
            print(notes[-1], flush=True)
            continue
        print(f"{name} 실거래 받기 (시간 한도 {BUDGET[name]}분)" + (f" · 이번 주에 이미 받은 달은 건너뜀: {', '.join(have)}" if have else ""), flush=True)
        try:
            msg = P.with_budget(lambda: fn(back=BACK, minutes=BUDGET[name], done=have, on_saved=lambda saved: mark(name, saved)), BUDGET[name])  # 한도보다 조금 먼저 스스로 멈추고 다 받은 달은 저장 (강제로 끊기면 그쪽은 지난 자료 그대로)
            ok += 1
            partial |= "일부 실패" in msg
        except RuntimeError as e:  # 모든 달이 실패한 경우만 아무것도 저장하지 않음 (지수에 쓰는 달 실패 알림은 주간엔 상관없음)
            msg = re.sub(r"^RuntimeError\(['\"](.*)['\"]\)$", r"\1", P._scrub(str(e)))  # 시간 한도용 자식 프로세스가 감싼 이름 떼기
            got = "모든 달" not in msg or bool(have)  # 앞 시도에서 받은 달이 있으면 전부 실패는 아님
            ok += got
            partial = True
        except Exception as e:  # noqa: BLE001  (시간 한도·예상 못 한 오류로 멈춰도 다른 쪽은 받는다)
            msg = P._scrub(f"{type(e).__name__}: {e}")
            ok += bool(done(name))
            partial = True
        print(f"{name}: {msg}", flush=True)
        notes.append(f"{name}: {msg}")
    save("failed" if not ok else "partial" if partial else "full", " / ".join(notes))
    return 0 if ok else 1


if __name__ == "__main__":
    if "--check" in sys.argv:
        print("due" if due() else "done")
        sys.exit(0)
    sys.exit(main())
