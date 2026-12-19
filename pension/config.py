"""portfolio.xlsx 를 읽어 검증된 설정 객체로 바꿉니다."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd


class InputError(Exception):
    """입력 파일 문제. 메시지는 사용자에게 그대로 보여 줍니다."""


@dataclass
class Target:
    code: str
    name: str
    asset_class: str
    risky: bool
    weight: float          # 0~1
    bench: str = ""
    bench_krw: bool = False
    fee: float | None = None
    manual_div: float | None = None   # 최근 12개월 1주당 분배금(원). 야후에서 못 받을 때 사용
    fixed_amt: float | None = None    # 정액분할 계좌의 종목별 월 매수액(원)


@dataclass
class Holding:
    code: str
    name: str
    qty: float
    avg_price: float


@dataclass
class Account:
    name: str
    kind: str
    monthly: float
    cash: float
    band: float            # %p
    managed: bool
    method: str = "목표비중"     # 목표비중 / 정액분할
    split_left: int = 0          # 분할매수 남은 횟수. 0 이면 현금을 이번 달에 모두 씀
    holdings: list[Holding] = field(default_factory=list)
    targets: list[Target] = field(default_factory=list)


@dataclass
class Config:
    accounts: list[Account]
    settings: dict

    def all_codes(self) -> list[str]:
        codes: list[str] = []
        for a in self.accounts:
            for x in [*a.holdings, *a.targets]:
                if x.code not in codes:
                    codes.append(x.code)
        return codes

    def manual_dividends(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for a in self.accounts:
            for t in a.targets:
                if t.manual_div is not None:
                    out[t.code] = t.manual_div
        return out

    def name_of(self, code: str) -> str:
        for a in self.accounts:
            for x in [*a.targets, *a.holdings]:
                if x.code == code and x.name:
                    return x.name
        return code


DEFAULTS = {
    "목표월배당": 1_000_000, "연금개시연도": 2052, "글라이드시작연도": 2040, "연간주식축소": 2.5,
    "최종주식비중": 50, "IRP위험자산한도": 70, "종목부진기준": 3, "보수경고기준": 0.3, "최소주문금액": 10_000,
    "매수일": 22, "납입금처리": "자동", "현금버퍼": 1,
    "가계위험목표": 70, "가계안전하한": 25, "가계안전상한": 35, "점검월": "3,6,9,12", "급락기준": 15,
    "매도시점": "점검월",
}
TEXT_SETTINGS = {"납입금처리": ("자동", "포함", "별도"), "점검월": None, "매도시점": ("점검월", "매월")}


def _blank(v) -> bool:
    return v is None or (isinstance(v, float) and v != v) or str(v).strip() in ("", "nan", "None")


def _s(v, default: str = "") -> str:
    """빈 셀(NaN 포함)이면 기본값, 아니면 앞뒤 공백을 뗀 문자열."""
    return default if _blank(v) else str(v).strip()


def _code(v) -> str:
    """종목코드 정리: 앞자리 0 복원, 증권사 표기 'A161510' 의 A 제거, 영문 섞인 신규 코드(0091P0) 유지."""
    s = _s(v).upper()
    if s.endswith(".0"):
        s = s[:-2]
    if re.fullmatch(r"A[0-9][0-9A-Z]{5}", s):
        s = s[1:]
    return s.zfill(6) if s.isdigit() else s


def _yn(v, default: str = "Y") -> bool:
    return _s(v, default).upper() in ("Y", "YES", "TRUE", "1", "예", "O")


_NUM_JUNK = re.compile(r"[,\s원주%₩]")


def _num(v, default=0.0, where: str = "") -> float:
    """숫자 읽기. 빈 칸이면 기본값, 숫자가 아니면 어디가 문제인지 알려 주는 오류."""
    if _blank(v):
        return default
    if isinstance(v, (int, float)):
        return float(v)
    txt = _NUM_JUNK.sub("", str(v))
    try:
        return float(txt)
    except ValueError:
        if where:
            raise InputError(f"{where} 값 '{v}' 을(를) 숫자로 읽지 못했습니다. 숫자만 적어 주세요.")
        return default


def _pct(v, default: float, where: str) -> float:
    """% 단위 값. 엑셀 백분율 서식(5% → 0.05)으로 들어오면 100을 곱해 맞춤."""
    x = _num(v, default, where)
    if not _blank(v) and isinstance(v, float) and 0 < x < 1:
        x *= 100
    return x


def load(path: Path) -> Config:
    if not path.exists():
        raise InputError(f"입력 파일이 없습니다: {path}\n  setup.bat 을 먼저 실행하세요.")
    try:
        sheets = pd.read_excel(path, sheet_name=None, dtype=object)
    except PermissionError:
        raise InputError("portfolio.xlsx 가 엑셀에서 열려 있습니다. 엑셀을 닫고 다시 실행하세요.")
    for s in ("계좌", "보유", "목표", "설정"):
        if s not in sheets:
            raise InputError(f"portfolio.xlsx 에 [{s}] 시트가 없습니다.")

    def rows(sheet: str, *required: str):
        df = sheets[sheet]
        for c in required:
            if c not in df.columns:
                raise InputError(f"[{sheet}] 시트에 '{c}' 열이 없습니다. 첫 줄 머리글을 확인하세요.")
        for i, r in df.iterrows():
            if all(_blank(r.get(c)) for c in required):
                continue  # 빈 줄
            yield i + 2, r  # 엑셀 행 번호

    settings = dict(DEFAULTS)
    for n, r in rows("설정", "항목"):
        k = _s(r["항목"])
        k = re.sub(r"\(.*?\)|\s", "", k)  # '현금버퍼(%)' → '현금버퍼'
        if k in TEXT_SETTINGS:
            v = _s(r.get("값"), DEFAULTS[k])
            if v.endswith(".0"):
                v = v[:-2]
            allowed = TEXT_SETTINGS[k]
            if allowed and v not in allowed:
                raise InputError(f"[설정] 시트 '{k}' 값은 {' / '.join(allowed)} 중 하나여야 합니다. 지금 값: {v}")
            settings[k] = v
        else:
            settings[k] = _num(r.get("값"), settings.get(k, 0), f"[설정] {n}행 '{k}'")
    if not 0 <= settings["현금버퍼"] <= 20:
        raise InputError("[설정] 시트 '현금버퍼'는 0~20(%) 사이로 적어 주세요.")
    if not 1 <= int(settings["매수일"]) <= 28:
        raise InputError("[설정] 시트 '매수일'은 1~28 사이 날짜로 적어 주세요.")
    try:
        months = sorted({int(float(x)) for x in re.split(r"[,\s/·]+", str(settings["점검월"])) if x})
    except ValueError:
        months = []
    if not months or any(not 1 <= m <= 12 for m in months):
        raise InputError(f"[설정] 시트 '점검월'은 3,6,9,12 처럼 1~12 숫자를 쉼표로 적어 주세요. 지금 값: {settings['점검월']}")
    settings["점검월목록"] = months
    if not 0 < settings["가계안전하한"] < settings["가계안전상한"] < 100:
        raise InputError("[설정] 시트 '가계안전하한'은 '가계안전상한'보다 작은 0~100 사이 숫자여야 합니다.")

    accounts: dict[str, Account] = {}
    for n, r in rows("계좌", "계좌"):
        name = _s(r["계좌"])
        kind = _s(r.get("유형"), "일반")
        if kind not in ("ISA", "연금저축", "IRP", "일반"):
            raise InputError(f"[계좌] {n}행 '{name}' 유형은 ISA / 연금저축 / IRP / 일반 중 하나여야 합니다. 지금 값: {kind}")
        band = _pct(r.get("리밸런싱밴드(%p)"), 5, f"[계좌] {n}행 리밸런싱밴드")
        method = _s(r.get("매수방식"), "목표비중")
        if method not in ("목표비중", "정액분할"):
            raise InputError(f"[계좌] {n}행 '{name}' 매수방식은 목표비중 / 정액분할 중 하나여야 합니다. 지금 값: {method}")
        split = int(_num(r.get("분할남은횟수"), 0, f"[계좌] {n}행 분할남은횟수"))
        if split < 0:
            raise InputError(f"[계좌] {n}행 '{name}' 분할남은횟수는 0 이상으로 적어 주세요.")
        accounts[name] = Account(name, kind,
                                 _num(r.get("월납입액"), 0, f"[계좌] {n}행 월납입액"),
                                 _num(r.get("현금"), 0, f"[계좌] {n}행 현금"),
                                 band if band > 0 else 5, _yn(r.get("관리여부"), "Y"), method, split)

    def acct(name, sheet: str, n: int) -> Account:
        name = _s(name)
        if name not in accounts:
            raise InputError(f"[{sheet}] {n}행의 계좌 '{name}' 이(가) [계좌] 시트에 없습니다. 이름을 똑같이 적어 주세요.")
        return accounts[name]

    for n, r in rows("보유", "계좌", "종목코드"):
        if _blank(r.get("계좌")) or _blank(r.get("종목코드")):
            raise InputError(f"[보유] {n}행에 계좌나 종목코드가 비어 있습니다.")
        qty = _num(r.get("수량"), 0, f"[보유] {n}행 수량")
        if qty <= 0:
            continue
        a = acct(r["계좌"], "보유", n)
        code, avg = _code(r["종목코드"]), _num(r.get("평단가"), 0, f"[보유] {n}행 평단가")
        same = next((h for h in a.holdings if h.code == code), None)
        if same:  # 같은 종목이 두 줄이면 합침 (평단가는 가중평균)
            tot = same.qty + qty
            same.avg_price = (same.avg_price * same.qty + avg * qty) / tot
            same.qty = tot
        else:
            a.holdings.append(Holding(code, _s(r.get("종목명")), qty, avg))

    for n, r in rows("목표", "계좌", "종목코드"):
        if _blank(r.get("계좌")) or _blank(r.get("종목코드")):
            raise InputError(f"[목표] {n}행에 계좌나 종목코드가 비어 있습니다.")
        if _blank(r.get("위험자산")):
            raise InputError(f"[목표] {n}행 '위험자산' 칸이 비어 있습니다. 주식·금은 Y, 채권·예금은 N 으로 적어 주세요.")
        fee = _num(r.get("총보수(%)"), float("nan"), f"[목표] {n}행 총보수")
        mdiv = _num(r.get("최근12개월분배금"), float("nan"), f"[목표] {n}행 최근12개월분배금")
        famt = _num(r.get("월정액(원)"), float("nan"), f"[목표] {n}행 월정액")
        acct(r["계좌"], "목표", n).targets.append(Target(
            _code(r["종목코드"]), _s(r.get("종목명")), _s(r.get("자산군"), "기타"),
            _yn(r.get("위험자산")), _pct(r.get("목표비중(%)"), 0, f"[목표] {n}행 목표비중") / 100,
            _s(r.get("비교지수")), _yn(r.get("비교지수원화환산"), "N"),
            None if fee != fee else fee, None if mdiv != mdiv else mdiv,
            None if famt != famt or famt <= 0 else famt))

    for a in accounts.values():
        if a.managed and a.targets and a.method == "정액분할":
            miss = [t.name or t.code for t in a.targets if not t.fixed_amt]
            if miss:
                raise InputError(f"[목표] 시트에서 '{a.name}'은(는) 정액분할 계좌인데 {', '.join(miss)}의 '월정액(원)'이 비어 있습니다.")
            tot = sum(t.fixed_amt for t in a.targets)
            for t in a.targets:  # 목표비중은 월정액 비율로 자동 계산
                t.weight = t.fixed_amt / tot
            if a.monthly and abs(tot - a.monthly) > 1:
                raise InputError(f"[목표] 시트에서 '{a.name}' 월정액 합({tot:,.0f}원)이 [계좌] 월납입액({a.monthly:,.0f}원)과 다릅니다.")
            continue
        if a.managed and a.targets:
            s = sum(t.weight for t in a.targets)
            if abs(s - 1) > 0.001:
                raise InputError(f"[목표] 시트에서 '{a.name}' 계좌의 목표비중 합이 {s*100:.1f} 입니다. 100이 되게 고쳐 주세요. "
                                 "(셀 서식이 백분율이면 숫자 서식으로 바꿔 40, 60 처럼 적어 주세요)")
            codes = [t.code for t in a.targets]
            if len(codes) != len(set(codes)):
                raise InputError(f"[목표] 시트에서 '{a.name}' 계좌에 같은 종목코드가 두 번 있습니다.")
    return Config(list(accounts.values()), settings)
