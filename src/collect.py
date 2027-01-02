"""RSS 피드에서 최근 기사 후보를 모은다."""
import html
import os
import re
import time
from datetime import datetime, timedelta, timezone

import feedparser
import requests

from .config import FEEDS, LOOKBACK_HOURS, MAX_PER_FEED, OUTLET_ALIASES

UA = "feedparser/6.0 daily-news-digest/1.0"  # 일부 언론(Guardian)은 브라우저 위장 UA를 차단
_TAG = re.compile(r"<[^>]+>")


def _clean(text: str, limit: int) -> str:
    text = html.unescape(_TAG.sub(" ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _published(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return datetime.fromtimestamp(time.mktime(t), tz=timezone.utc)
    return None


RETRY_WAIT = 30      # 실패한 소스를 다시 시도하기 전 대기(초). 429(요청 과다)·DNS 오류는 잠시 뒤 풀리는 경우가 많다
LOW_RATIO = 0.5      # 후보가 최대치(소스 수 × MAX_PER_FEED)의 이 비율보다 적으면 경고


def _fetch(url: str):
    resp = requests.get(url, headers={"User-Agent": UA}, timeout=20)
    resp.raise_for_status()
    return feedparser.parse(resp.content)


def _why(e: Exception) -> str:
    """로그·경고용 짧은 실패 이유."""
    if isinstance(e, requests.HTTPError) and e.response is not None:
        return f"HTTP {e.response.status_code}"
    text = str(e)
    for key, label in (("NameResolution", "DNS 오류"), ("Failed to resolve", "DNS 오류"), ("timed out", "시간 초과")):
        if key in text:
            return label
    return type(e).__name__


def _add(source: str, feed, items: list[dict], seen_titles: set[str], cutoff: datetime) -> int:
    count = 0
    for entry in feed.entries:
        if count >= MAX_PER_FEED:
            break
        title = _clean(entry.get("title", ""), 200)
        link = entry.get("link", "")
        if not title or not link:
            continue
        # Google News는 여러 매체 기사를 모은 피드 → 원래 언론사를 따로 기록
        outlet = source
        origin = (entry.get("source") or {}).get("title")
        if source.startswith("Google News") and origin:
            outlet = origin
            if title.endswith(f" - {origin}"):
                title = title[: -len(f" - {origin}")]
        outlet = OUTLET_ALIASES.get(outlet, outlet)
        pub = _published(entry)
        if pub and pub < cutoff:
            continue
        key = title.lower()
        if key in seen_titles:
            continue
        seen_titles.add(key)
        items.append({
            "id": len(items),
            "source": source,
            "outlet": outlet,
            "title": title,
            "summary": _clean(entry.get("summary", ""), 300),
            "link": link,
            "published": pub.isoformat() if pub else None,
        })
        count += 1
    return count


def report_health(counts: dict[str, int], failed: dict[str, str], total: int) -> list[str]:
    """소스 상태 경고. GitHub Actions 경고(::warning::)로 띄우고 실행 요약(Step Summary)에 표를 남긴다.
    실패로 끝내지는 않는다 (후보가 20건 미만일 때만 build가 실패)."""
    warns = []
    if failed:
        warns.append(f"RSS 소스 {len(failed)}/{len(FEEDS)}곳 실패 (재시도 후): "
                     + ", ".join(f"{s}({why})" for s, why in failed.items()))
    empty = [s for s, n in counts.items() if n == 0]
    if empty:
        warns.append(f"RSS 소스 {len(empty)}곳에서 최근 {LOOKBACK_HOURS}시간 기사가 0건: {', '.join(empty)} (피드 주소·형식이 바뀌었을 수 있음)")
    full = len(FEEDS) * MAX_PER_FEED
    if total < full * LOW_RATIO:
        warns.append(f"후보 기사 {total}건으로 평소(최대 {full}건)의 {LOW_RATIO:.0%}보다 적습니다. 뉴스 선정 품질이 떨어질 수 있습니다.")
    for w in warns:
        print(f"::warning::{w}", flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        rows = [f"| {s} | {counts[s] if s in counts else '실패 (' + failed.get(s, '?') + ')'} |" for s, _ in FEEDS]
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"### RSS 소스 상태 (총 후보 {total}건)\n\n| 소스 | 후보 |\n|---|---|\n" + "\n".join(rows) + "\n\n")
            if warns:
                f.write("\n".join(f"- ⚠️ {w}" for w in warns) + "\n\n")
    return warns


def collect() -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=LOOKBACK_HOURS)
    items: list[dict] = []
    seen_titles: set[str] = set()
    counts: dict[str, int] = {}
    failed: dict[str, str] = {}

    def run(source: str, url: str) -> None:
        try:
            feed = _fetch(url)
        except Exception as e:  # 한 소스가 실패해도 계속 진행
            failed[source] = _why(e)
            print(f"[collect] {source} 실패: {e}", flush=True)
            return
        failed.pop(source, None)
        counts[source] = _add(source, feed, items, seen_titles, cutoff)
        print(f"[collect] {source}: {counts[source]}건")

    for source, url in FEEDS:
        run(source, url)
    if failed:  # 일시적 오류가 많으니 잠시 뒤 실패한 소스만 한 번 더
        print(f"[collect] 실패 {len(failed)}곳, {RETRY_WAIT}초 후 다시 시도", flush=True)
        time.sleep(RETRY_WAIT)
        for source, url in FEEDS:
            if source in failed:
                run(source, url)

    print(f"[collect] 총 후보 {len(items)}건")
    report_health(counts, failed, len(items))
    return items
