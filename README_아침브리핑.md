# 아침 브리핑 (세계 뉴스 · 국내 뉴스·증시 · 연금 포트폴리오)

매일 06:22 KST(예비 07:12·08:12)에 이 저장소(korea-news)의 Actions가 국내 브리핑을 만들고, 이어서 **연금 포트폴리오**를 전날 종가로 계산한 뒤
세계 뉴스(world-news)가 오늘 것으로 바뀌기를 기다렸다가(최대 25분) **카톡 메시지 1개(링크 3줄)** 로 보냅니다.

```
12/19 아침 브리핑
 ├ 세계 주요 뉴스 Top 10          → world-news 대시보드
 ├ 국내 뉴스 Top 10 & 증시 브리핑  → korea-news 대시보드
 └ 연금 포트폴리오                → korea-news/portfolio/ (비중 %만)
매수일 3일 전 ~ 당일: 계좌별 매수 수량 메시지 1개 추가 (카톡에만, 공개 페이지에는 없음)
```

## 개인정보
- 저장소와 GitHub Pages는 공개입니다. 그래서 `docs/portfolio/` 에는 **비중(%) · 수익률(%) · 목표 대비 %p** 만 씁니다.
- 보유 수량·평단·예수금은 PC의 `portfolio.xlsx` 를 GitHub Secret `PORTFOLIO_XLSX_B64` 로 올려 두고, 실행 중에만 임시 폴더에 풉니다.
- 매수 수량은 Actions 임시 폴더(`RUNNER_TEMP`)에만 저장했다가 카톡으로 보내고 커밋하지 않습니다.

## 매달 할 일
1. 매수 후 `주식(연금)\portfolio.xlsx` 의 보유수량·평단·예수금을 증권 앱 값으로 고치고 저장
2. `주식(연금)\upload_github.bat` 실행 → 다음 날 아침부터 반영

## 설정 값
- `WORLD_DASHBOARD_URL` (이 저장소 변수): 세계 뉴스 주소. `github_setup.bat` 이 자동으로 넣습니다.
- `COMBINED_BRIEF=true` (world-news 저장소 변수): 세계 뉴스 단독 카톡을 끕니다. 다시 따로 받으려면 이 변수를 지우세요.
- 리스트형 카톡이 실패하면 자동으로 항목별 텍스트 3개로 보냅니다.

## 파일
- `src/portfolio.py` 계산 · `src/portfolio_page.html` 화면 · `src/brief.py` 카톡 통합 전송
- `pension/` PC 리밸런싱 프로그램과 같은 계산 코드 (A안 규칙), `pension/glide_projection.json` 글라이드패스·시뮬레이션 배수

## 운영 안정화 업데이트 (2026-12-20 ~ 2027-01-03 점검 후)

12/20 이후 실행 기록을 점검한 결과, 발송이 빠진 날은 없었습니다. 다만 12/26부터 GitHub 예약 실행이 4~6시간씩 늦어져
브리핑이 10~13시에 오고, 장중 시세가 "전일 종가"로 저장되는 문제가 있었습니다. 아래를 고쳤습니다.

| 항목 | 내용 | 커밋 |
|---|---|---|
| 장중 시세 차단 | 15:40 KST 전에 실행되면 코스피·코스닥·국내 종목의 오늘 값(장중)을 버리고 전날 종가 사용. 대시보드(`src/market.py`)와 연금(`src/portfolio.py`) 모두. 해외 지수·환율은 그대로 | f64accb |
| push 실패 대비 | 대시보드 push가 거부되면 `git pull --rebase` 후 최대 3번 재시도. 끝내 실패해도 카톡은 보내고 실행은 실패로 표시 | f64accb |
| 하루 한 번만 발송 | 보낸 날짜를 저장소 변수 `KAKAO_SENT_DATE`에 기록, 같은 날 재실행·재시도는 카톡을 건너뜀. 수동 실행의 **force**로 다시 보내기. 브리핑이 간 뒤의 실패(텍스트 일부·매수 수량)는 경고만 | 0989b0a |
| 실패 알림 | 카톡이 끝내 안 가거나 뉴스·포트폴리오·push가 실패하면 GitHub Issue(`daily-failure`)를 열어 메일·앱으로 알림, 정상 실행 시 자동으로 닫음. `watchdog.yml`이 매일 15:00 KST에 그날 발송 기록이 없으면 알림 | fa37c74 |
| Gemini 안정화 | 404 모델(`gemini-2.5-flash`) 제거, 응답 대기 단축(10초/120초), 하루 한도 소진 모델 즉시 제외, 형식 오류는 한 번 더 기회, 총 30분 한도(`GEMINI_BUDGET_MIN`) | 5ed3510 |
| 예약 3회 | 06:22·07:12·08:12 KST. 오늘 대시보드(`docs/data/<오늘>.json`)가 이미 있으면 생성을 건너뛰고, 카톡은 발송 기록으로 판단 | 5ed3510 |
| GH_PAT 정리 | `scripts/setup_secrets.ps1 -OnlyGhPat`로 이 저장소 전용 fine-grained 토큰(Secrets·Variables 읽기/쓰기) 등록. 감시 작업이 매일 토큰 만료(14·7·3일 전)·권한을 점검해 Issue(`token-expiry`)로 알림 | f795578 |
| RSS 소스 경고 | 실패한 소스는 30초 뒤 한 번 더. 그래도 실패·0건인 소스나 후보가 평소 절반 미만이면 Actions 경고와 실행 요약 표 | 9da2e2f |
| 작은 개선 | 파이썬 로그 버퍼링 끔(`PYTHONUNBUFFERED`), 라이브러리 버전 고정(`requirements*.txt`, `constraints.txt`), Pages 반영을 90초 고정 대기 대신 배포 완료 확인(최대 5분), 매수일이 29~31일일 때 짧은 달은 말일로 | 이번 커밋 |

### 직접 해야 할 일
- **GH_PAT 교체**: 지금은 모든 저장소 권한이 있는 gh 로그인 토큰이 들어 있습니다.
  `powershell -ExecutionPolicy Bypass -File scripts\setup_secrets.ps1 -OnlyGhPat` 로 전용 토큰을 등록하고 만료일을 캘린더에 적어 두세요.
- **라이브러리 올리기**: 버전을 고정했으므로 야후 변경 등으로 `yfinance`가 깨지면 `requirements-portfolio.txt`와 `constraints.txt`의 버전을 함께 올립니다.

### 알아둘 점
- 실패 알림은 GitHub Issue로 옵니다. GitHub 알림(메일·앱)이 이 저장소에 켜져 있어야 받습니다.
- 매수일 계산은 주말만 피하고 KRX 휴장일(공휴일·12/31)은 반영하지 않습니다. PC 리밸런싱 프로그램과 같은 규칙을 유지하기 위해서입니다.
- 세계 뉴스 대기 한도(최대 25분)는 그대로 두었습니다. 줄이면 세계 뉴스가 늦는 날 "준비 중"으로 나가는 일이 잦아집니다.
