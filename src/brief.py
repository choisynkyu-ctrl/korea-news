"""아침 브리핑: 세계 뉴스 · 국내 뉴스·증시 · 연금 포트폴리오를 카톡 메시지 하나(리스트형, 링크 3개)로 보낸다.

- 세계 뉴스는 다른 저장소(News Scrap World)가 같은 시각에 만든다. 그 대시보드의 data/latest.json 이
  오늘 날짜가 될 때까지 최대 WORLD_WAIT_MIN 분 기다린다. 끝내 안 되면 '준비 중'으로 표시하고 링크만 넣는다.
- 리스트형 전송이 실패하면 예전처럼 항목별 텍스트 메시지 3개로 보낸다.
- 매수일 3일 전 ~ 당일에는 비공개 매수 수량 메시지를 하나 더 보낸다 (공개 페이지에는 수량을 싣지 않음).
- 하루 한 번만 보낸다: 브리핑이 전달되면(또는 전달됐을 수 있으면) SENT_MARK_FILE 에 날짜를 쓰고,
  워크플로가 저장소 변수 KAKAO_SENT_DATE 로 저장한다. 같은 날 다시 실행되면(수동 실행·notify-retry·늦은 스케줄)
  건너뛴다. 꼭 다시 보내려면 수동 실행에서 force 를 켠다(FORCE_SEND).
- 브리핑이 한 번이라도 전달된 뒤의 실패(텍스트 일부, 매수 수량)는 경고만 남기고 실패로 끝내지 않는다.
  실패로 끝나면 notify-retry 가 브리핑 전체를 다시 보내 중복이 되기 때문이다.
"""
from __future__ import annotations

import json
import os
import time
from datetime import date

import requests

from .config import DATA_DIR, DOCS
from .kakao import _numbers, _send, _text_template, refresh_access_token
from .portfolio import private_path

WORLD_WAIT_MIN = int(os.environ.get("WORLD_WAIT_MIN", "25"))
SHORT_ETF = [("S&P500", "S&P500"), ("배당다우", "배당다우"), ("고배당", "국내고배당"), ("국고채", "국고채"),
             ("금현물", "금"), ("리츠", "리츠")]


def _clip(s: str, n: int) -> str:
    s = (s or "").replace("\n", " ").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _world(d: date, url: str) -> dict | None:
    """세계 뉴스 latest.json (오늘 날짜일 때만)."""
    if not url:
        return None
    deadline = time.time() + WORLD_WAIT_MIN * 60
    while True:
        try:
            r = requests.get(url.rstrip("/") + f"/data/latest.json?t={int(time.time())}", timeout=20)
            if r.ok and r.json().get("date") == d.isoformat():
                return r.json()
            got = r.json().get("date") if r.ok else f"HTTP {r.status_code}"
        except Exception as e:  # 네트워크·JSON 오류
            got = type(e).__name__
        if time.time() > deadline:
            print(f"[brief] 세계 뉴스가 아직 오늘 것이 아닙니다 ({got}). 준비 중으로 표시합니다.")
            return None
        print(f"[brief] 세계 뉴스 대기 중 ({got}) — 60초 후 다시 확인", flush=True)
        time.sleep(60)


def _local(path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _already_sent(d: date) -> bool:
    force = os.environ.get("FORCE_SEND", "").strip().lower() in ("1", "true", "yes")
    return os.environ.get("KAKAO_SENT_DATE", "").strip() == d.isoformat() and not force


def _mark_sent(d: date) -> None:
    out = os.environ.get("SENT_MARK_FILE")
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(d.isoformat())


def _deliver(token: str, template: dict, d: date) -> None:
    """메시지 하나를 보내고 발송 기록을 남긴다.
    응답을 못 받은 경우(ReadTimeout)는 카카오에 이미 전달됐을 수 있어 보낸 것으로 친다(다시 보내면 중복)."""
    try:
        _send(token, template)
    except requests.ReadTimeout:
        _mark_sent(d)
        print("::warning::카카오 응답 시간 초과: 메시지가 전달됐을 수 있어 다시 보내지 않습니다. "
              "카톡에 안 왔으면 Actions에서 force를 켜고 수동 실행하세요.")
        return
    _mark_sent(d)


def _short(name: str) -> str:
    for k, v in SHORT_ETF:
        if k in name:
            return v
    return name


def notify_all(d: date) -> None:
    if _already_sent(d):
        print(f"[brief] {d} 브리핑은 이미 보냈습니다. 건너뜁니다 (다시 보내려면 수동 실행에서 force 선택).")
        return
    base = os.environ["DASHBOARD_URL"].rstrip("/") + "/"
    world_url = os.environ.get("WORLD_DASHBOARD_URL", "").strip()
    pf_url = base + "portfolio/"
    md = f"{d.month}/{d.day}"

    kr = _local(DATA_DIR / "latest.json")
    kr = kr if kr and kr.get("date") == d.isoformat() else None
    pf = _local(DOCS / "portfolio" / "data" / "latest.json")
    pf = pf if pf and pf.get("date") == d.isoformat() else None
    wd = _world(d, world_url)

    w_desc = _clip(wd.get("headline_of_day"), 60) if wd else "아직 생성 중이거나 실패했습니다. 눌러서 확인하세요."
    if kr:
        nums = _numbers(kr)
        closed = (kr.get("market") or {}).get("closed")
        k_desc = _clip(("(새 거래 없음) " if closed == "all" else "") + (nums or kr.get("market_headline", "")), 60)
    else:
        k_desc = "오늘 국내 브리핑 생성에 실패했습니다. 이전 화면이 열립니다."
    if pf:
        flag = " · 범위 밖" if pf["out_band"] else ""
        flag += " · 급락 점검!" if pf["crash"] else ""
        p_desc = _clip(f"위험 {pf['risk_now']} : 안전 {pf['safe_now']}{flag} · 수익률 {pf['ret_total']:+.1f}% (전일 {pf['ret_day']:+.1f}%)", 60)
    else:
        p_desc = "오늘 포트폴리오 계산에 실패했습니다. 이전 화면이 열립니다."

    items = [
        ("세계 주요 뉴스 Top 10", w_desc, world_url or base, "world.png"),
        ("국내 뉴스 Top 10 & 증시 브리핑", k_desc, base, "korea.png"),
        ("연금 포트폴리오", p_desc, pf_url, "pension.png"),
    ]
    link = lambda u: {"web_url": u, "mobile_web_url": u}
    template = {
        "object_type": "list",
        "header_title": f"{md} 아침 브리핑",
        "header_link": link(base),
        "contents": [{"title": t, "description": desc, "image_url": base + "icons/" + img,
                      "image_width": 400, "image_height": 400, "link": link(u)} for t, desc, u, img in items],
        "buttons": [{"title": "국내 브리핑", "link": link(base)}, {"title": "연금 포트폴리오", "link": link(pf_url)}],
    }

    token = refresh_access_token()
    try:
        _deliver(token, template, d)
        print("[brief] 리스트 메시지 전송 완료")
    except RuntimeError as e:
        # 접속 자체가 안 된 경우(ConnectionError)는 위로 올려 notify-retry 가 다른 서버에서 다시 보내게 한다
        print(f"[brief] 리스트형 실패 → 텍스트 3개로 보냅니다: {e}")
        for i, (t, desc, u, _) in enumerate(items):
            try:
                _deliver(token, _text_template(f"{md} {t}\n{desc}", u), d)
            except Exception as e2:
                if i == 0:
                    raise   # 아무것도 안 갔으면 실패로 끝내 notify-retry 가 다시 보내게 한다
                print(f"::warning::텍스트 {i + 1}/3번째부터 전송 실패 (앞의 {i}개는 전송됨, 중복 방지로 재시도 안 함): {e2}")
                break
        else:
            print("[brief] 텍스트 3개 전송 완료")

    # 매수일이 가까우면 비공개 매수 수량
    pv = _local(private_path())
    if pv and pv.get("orders") and pv.get("date") == d.isoformat():
        bd = date.fromisoformat(pv["buy_date"])
        if 0 <= (bd - d).days <= 3:
            lines = [f"{bd.month}/{bd.day} 매수 예정 ({pf['asof'][5:].replace('-', '/') if pf else '전날'} 종가 기준)"]
            for o in pv["orders"]:
                parts = [f"{_short(i['name'])} {'+' if i['qty'] > 0 else ''}{i['qty']}주" for i in o["items"]]
                lines.append(f"{o['account']}: " + " · ".join(parts))
            text = "\n".join(lines)
            if len(text) > 200:  # 카톡 텍스트 한도: 계좌별로 나눠 보냄
                chunks, cur = [], lines[0]
                for ln in lines[1:]:
                    if len(cur) + 1 + len(ln) > 200:
                        chunks.append(cur)
                        cur = ln
                    else:
                        cur += "\n" + ln
                chunks.append(cur)
            else:
                chunks = [text]
            try:
                for c in chunks:
                    _send(token, {"object_type": "text", "text": c, "link": link(pf_url), "button_title": "포트폴리오 열기"})
                print("[brief] 매수 수량 메시지 전송")
            except Exception as e:
                # 브리핑은 이미 갔으므로 실패로 끝내지 않는다. 매수일까지는 다음 날 실행에서 다시 보낸다
                print(f"::warning::매수 수량 메시지 전송 실패 (브리핑은 전송됨): {e}")
