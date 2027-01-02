#!/usr/bin/env bash
# 실패 알림 채널: GitHub Issue (label daily-failure). 저장소 주인을 @멘션해 메일·GitHub 앱 알림이 가게 한다.
# 카톡 자체가 막혔을 때도 알 수 있도록 카카오와 무관한 경로를 쓴다.
#   alert_issue.sh open  "<제목>" "<본문>"   열린 실패 Issue가 있으면 댓글, 없으면 새로 연다
#   alert_issue.sh close "<댓글>"            열린 실패 Issue를 댓글과 함께 닫는다 (정상 복구)
# 필요한 환경변수: GH_TOKEN(issues: write), GH_REPO, OWNER. LABEL 로 다른 종류의 알림을 따로 관리 (기본 daily-failure)
set -euo pipefail
LABEL=${LABEL:-daily-failure}
open_issue() {
  gh issue list --label "$LABEL" --state open --limit 1 --json number --jq '.[0].number // empty'
}
case "$1" in
  open)
    title=$2
    body="@${OWNER} $3"
    gh label create "$LABEL" --color d73a4a --description "아침 브리핑 자동 알림" >/dev/null 2>&1 || true
    n=$(open_issue)
    if [ -n "$n" ]; then
      gh issue comment "$n" --body "**${title}**"$'\n\n'"${body}"
      echo "실패 Issue #$n 에 댓글 추가"
    else
      gh issue create --title "$title" --label "$LABEL" --body "$body"
    fi
    ;;
  close)
    n=$(open_issue)
    if [ -n "$n" ]; then
      gh issue close "$n" --comment "$2"
      echo "실패 Issue #$n 닫음"
    fi
    ;;
  *) echo "사용법: $0 open <제목> <본문> | close <댓글>" >&2; exit 2 ;;
esac
