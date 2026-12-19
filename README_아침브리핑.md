# 아침 브리핑 (세계 뉴스 · 국내 뉴스·증시 · 연금 포트폴리오)

매일 06:20 KST에 이 저장소(korea-news)의 Actions가 국내 브리핑을 만들고, 이어서 **연금 포트폴리오**를 전날 종가로 계산한 뒤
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
