# GitHub Secrets 한 번에 등록 + 카카오 토큰 발급
# 실행: powershell -ExecutionPolicy Bypass -File scripts\setup_secrets.ps1 -RestKey <REST API 키>
# GH_PAT만 새로 등록(토큰 만료·교체): powershell -ExecutionPolicy Bypass -File scripts\setup_secrets.ps1 -OnlyGhPat
param([string]$RestKey, [switch]$OnlyGhPat)
$ErrorActionPreference = "Stop"
$gh = "C:\Program Files\GitHub CLI\gh.exe"
$RedirectUri = "https://localhost:5000"
$Repo = & $gh repo view --json nameWithOwner -q .nameWithOwner
$Existing = (& $gh secret list --repo $Repo) | ForEach-Object { ($_ -split "\s+")[0] }

function Read-Secret($prompt, [switch]$Optional) {
  while ($true) {
    $s = Read-Host $prompt -AsSecureString
    $v = ([Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))).Trim()
    if ($v -or $Optional) { return $v }
    Write-Host "  값이 비어 있습니다. 복사한 뒤 터미널에서 마우스 오른쪽 클릭으로 붙여넣고 Enter를 누르세요." -ForegroundColor Yellow
  }
}
function Set-Secret($name, $value) {
  $n = 15
  for ($i = 1; $i -le $n; $i++) {
    $ErrorActionPreference = "Continue"
    & $gh secret set $name --repo $Repo --body $value 2>$null | Out-Null
    $ok = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = "Stop"
    if ($ok) { Write-Host "  [OK] $name 등록" -ForegroundColor Green; return }
    if ($i -eq $n) { break }
    Write-Host "  GitHub 응답 오류, 12초 후 다시 시도 ($i/$n)" -ForegroundColor Yellow
    Start-Sleep -Seconds 12
  }
  Write-Host "  [실패] $name 등록 실패. 잠시 후 스크립트를 다시 실행하세요." -ForegroundColor Red
  exit 1
}
function Already($name) {
  if ($Existing -contains $name) {
    $a = Read-Host "  $name 은(는) 이미 등록돼 있습니다. 다시 입력할까요? (y/N)"
    return ($a -ne "y")
  }
  return $false
}
function Invoke-Kakao($uri, $body, $headers = @{}) {
  try { return Invoke-RestMethod -Method Post -Uri $uri -Body $body -Headers $headers }
  catch {
    $msg = ""
    if ($_.Exception.Response) {
      $msg = (New-Object IO.StreamReader($_.Exception.Response.GetResponseStream())).ReadToEnd()
    }
    Write-Host "`n카카오 오류: $msg" -ForegroundColor Red
    if ($msg -match "KOE010|invalid_client") {
      Write-Host "→ 클라이언트 시크릿 코드가 틀렸습니다. 'REST API 키 수정' 화면의 '카카오 로그인' 줄 코드(비즈니스 인증 줄 아님)를 다시 복사해 이 스크립트를 다시 실행하세요." -ForegroundColor Yellow
    } elseif ($msg -match "KOE320|invalid_grant") {
      Write-Host "→ 로그인 코드가 만료됐거나 이미 사용됐습니다. 스크립트를 다시 실행해 로그인부터 다시 하세요." -ForegroundColor Yellow
    } elseif ($msg -match "KOE006|redirect") {
      Write-Host "→ Redirect URI 설정 문제입니다. Claude에게 알려주세요." -ForegroundColor Yellow
    }
    exit 1
  }
}

# GH_PAT: 이 저장소 하나에만 권한이 있는 fine-grained 토큰을 받아 검사한 뒤 등록한다.
# (예전에는 gh 로그인 토큰을 그대로 넣었는데, 모든 저장소에 쓰기 권한이 있고 gh 재로그인 때 무효가 될 수 있었다.)
function Set-GhPat {
  Write-Host "`n[GH_PAT] 카카오 refresh token 자동 갱신과 하루 한 번 발송 기록(KAKAO_SENT_DATE)에 쓰는 GitHub 토큰입니다."
  Write-Host "  브라우저에서 새 fine-grained 토큰을 만드세요:"
  Write-Host "   - Token name: korea-news actions (아무 이름)"
  Write-Host "   - Expiration: 1년(366일) 이하 원하는 기간. 만료 14일 전부터 감시 작업이 GitHub Issue로 알려 줍니다."
  Write-Host "   - Repository access: Only select repositories → $Repo"
  Write-Host "     (세계 뉴스 저장소에도 같은 토큰을 쓸 거면 그 저장소도 함께 선택)"
  Write-Host "   - Permissions > Repository permissions: Secrets = Read and write, Variables = Read and write"
  Write-Host "     (Metadata = Read-only 는 자동으로 붙습니다. 다른 권한은 주지 마세요.)"
  Write-Host "   - Generate token → github_pat_ 로 시작하는 값을 복사"
  Start-Process "https://github.com/settings/personal-access-tokens/new"
  while ($true) {
    $t = Read-Secret "  토큰 붙여넣기"
    if ($t -notmatch "^github_pat_") {
      Write-Host "  github_pat_ 로 시작하는 fine-grained 토큰이 아닙니다. 위 안내대로 새로 만들어 붙여넣으세요." -ForegroundColor Yellow
      continue
    }
    $h = @{ Authorization = "Bearer $t"; Accept = "application/vnd.github+json" }
    $okS = $okV = $false; $exp = ""
    try { $r = Invoke-WebRequest -UseBasicParsing -Headers $h "https://api.github.com/repos/$Repo/actions/secrets/public-key"; $okS = $true; $exp = $r.Headers["github-authentication-token-expiration"] } catch {}
    try { Invoke-WebRequest -UseBasicParsing -Headers $h "https://api.github.com/repos/$Repo/actions/variables" | Out-Null; $okV = $true } catch {}
    if ($okS -and $okV) { break }
    Write-Host "  권한 확인 실패 (Secrets: $okS, Variables: $okV). 저장소 $Repo 가 선택됐는지, 두 권한이 Read and write 인지 확인하고 다시 붙여넣으세요." -ForegroundColor Yellow
  }
  Set-Secret "GH_PAT" $t
  if ($exp) { Write-Host "  만료 예정: $exp  (캘린더에 적어 두세요. 갱신: 이 스크립트를 -OnlyGhPat 로 실행)" -ForegroundColor Cyan }
}

Write-Host "=== 저장소: $Repo ===" -ForegroundColor Cyan
if ($OnlyGhPat) { Set-GhPat; Write-Host "`n완료!" -ForegroundColor Cyan; exit 0 }
Write-Host "입력한 값은 화면에 표시되지 않습니다. 붙여넣고 Enter만 누르면 됩니다.`n"

# 1) Gemini
if (-not (Already "GEMINI_API_KEY")) {
  Set-Secret "GEMINI_API_KEY" (Read-Secret "1) Gemini API 키")
}

# 2) Kakao 키
$rk = if ($RestKey) { $RestKey } else { Read-Secret "2) 카카오 REST API 키" }
if ($Existing -notcontains "KAKAO_REST_API_KEY" -or $RestKey) { Set-Secret "KAKAO_REST_API_KEY" $rk }

# 3) 클라이언트 시크릿 (토큰 발급에 바로 쓰므로 항상 입력)
$cs = Read-Secret "3) 카카오 클라이언트 시크릿 코드 (REST API 키 수정 화면 > 클라이언트 시크릿 > '카카오 로그인' 줄)" -Optional

# 4) 카카오 로그인 → refresh token
Write-Host "`n4) 브라우저에서 카카오 로그인 후 '동의하고 계속하기'를 누르세요."
Write-Host "   '사이트에 연결할 수 없음' 페이지가 뜨면 정상입니다. 그 주소창 URL 전체를 복사해 오세요."
Start-Process "https://kauth.kakao.com/oauth/authorize?client_id=$rk&redirect_uri=$([uri]::EscapeDataString($RedirectUri))&response_type=code&scope=talk_message&prompt=login"
while ($true) {
  $url = (Read-Host "   복사한 URL 붙여넣기 (https://localhost:5000/?code=... 형태)").Trim()
  if ($url -match "[?&]code=([^&]+)") { break }
  Write-Host "   URL에서 code를 찾지 못했습니다. 브라우저 주소창의 주소 전체를 복사해 다시 붙여넣으세요." -ForegroundColor Yellow
}
$body = @{ grant_type = "authorization_code"; client_id = $rk; redirect_uri = $RedirectUri; code = $Matches[1] }
if ($cs) { $body.client_secret = $cs }
$tok = Invoke-Kakao "https://kauth.kakao.com/oauth/token" $body

# 토큰이 성공했으니 시크릿도 확정 등록
if ($cs) { Set-Secret "KAKAO_CLIENT_SECRET" $cs }
Set-Secret "KAKAO_REFRESH_TOKEN" $tok.refresh_token

$tpl = '{"object_type":"text","text":"News digest setup OK","link":{"web_url":"https://developers.kakao.com","mobile_web_url":"https://developers.kakao.com"}}'
Invoke-Kakao "https://kapi.kakao.com/v2/api/talk/memo/default/send" @{ template_object = $tpl } @{ Authorization = "Bearer $($tok.access_token)" } | Out-Null
Write-Host "  [OK] 카카오톡 '나와의 채팅'으로 테스트 메시지 전송" -ForegroundColor Green

# 5) 카카오 토큰 자동 갱신·발송 기록용 GH_PAT
Write-Host "`n5) 카카오 토큰은 2개월마다 만료됩니다. 자동 갱신하려면 GitHub 토큰을 GH_PAT로 저장해야 합니다."
$yn = Read-Host "   자동 갱신을 켤까요? (Y/n)"
if ($yn -ne "n") { Set-GhPat }

Write-Host "`n완료! Claude에게 '끝났어'라고 알려주세요." -ForegroundColor Cyan
