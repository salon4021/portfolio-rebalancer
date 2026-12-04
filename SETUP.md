# 설정 및 배포 가이드 (SETUP.md)

## 1. 구글 시트 준비 (이미 완료됨)
- 시트 주소: https://docs.google.com/spreadsheets/d/1dR3VPl32XwLGeSIl7nZb4l-UNN11tzRvc8RvIxBMFxM/edit
- `GOOGLE_SHEET_ID`: `1dR3VPl32XwLGeSIl7nZb4l-UNN11tzRvc8RvIxBMFxM`

## 2. Google Service Account 키(JSON) 발급 (무료)
1. [Google Cloud Console](https://console.cloud.google.com/) → 프로젝트 생성 → **Google Sheets API** 사용 설정
2. `IAM 및 관리자 → 서비스 계정` 생성 → `키 → 키 추가 → JSON` 다운로드
3. 서비스 계정 이메일(`...@...iam.gserviceaccount.com`)을 위 구글 시트에 **편집자**로 공유

## 3. 새 텔레그램 봇 생성 (별도 알림방, 무료)
1. 텔레그램에서 `@BotFather` → `/newbot` 실행 → `TELEGRAM_BOT_TOKEN` 복사
2. 생성한 봇에게 아무 메시지나 1회 전송
3. 브라우저에서 `https://api.telegram.org/bot<TOKEN>/getUpdates` 열어 `"chat":{"id":숫자}` 확인 (`TELEGRAM_CHAT_ID`)

## 4. GitHub 저장소 업로드 & Pages + Secrets 등록 (매시간 자동 갱신 웹 링크)
1. GitHub에 **Public 저장소**(예: `portfolio-rebalancer`)를 생성하고 이 폴더를 푸시합니다.
   - `.gitignore`가 `.env`, `service_account.json`, 평문 `dashboard.html`을 차단하므로 **코드만** 올라가고 계좌 정보는 절대 올라가지 않습니다.
2. 저장소 `Settings → Pages` → **Source**를 **`GitHub Actions`**로 선택합니다.
   - 배포될 대시보드 주소: `https://<GitHub아이디>.github.io/<저장소이름>/`
3. 저장소 `Settings → Secrets and variables → Actions → New repository secret`에 **6개** 등록:
   - `GOOGLE_SHEET_ID`: `1dR3VPl32XwLGeSIl7nZb4l-UNN11tzRvc8RvIxBMFxM`
   - `GOOGLE_SERVICE_ACCOUNT_JSON`: 다운로드한 JSON 파일 전체 내용
   - `TELEGRAM_BOT_TOKEN`: 새 봇 토큰
   - `TELEGRAM_CHAT_ID`: 본인 Chat ID
   - `DASHBOARD_PASSWORD`: 웹 대시보드 잠금 해제에 쓸 본인 비밀번호 (AES-256 암호화)
   - `DASHBOARD_URL`: `https://<GitHub아이디>.github.io/<저장소이름>/` (텔레그램 알림 하단에 자동 첨부)
4. `Actions` 탭 → **`Hourly Monitor & Encrypted Dashboard Deploy`** → **`Run workflow`** 클릭!
   - 약 1분 뒤 `https://<GitHub아이디>.github.io/<저장소이름>/`에서 비밀번호를 입력하면 매시간 자동 갱신되는 내 대시보드가 열립니다.

## 5. 토스증권 OpenAPI 연동 (선택 — 실시간 현재가 1순위 사용)

> 등록하지 않아도 Yahoo Finance / FinanceDataReader 폴백으로 동작합니다.

1. [토스증권 OpenAPI 개발자 센터](https://openapi.tossinvest.com)에서 앱 등록 → `client_id`, `client_secret` 발급
2. GitHub 저장소 `Settings → Secrets → Actions`에 **2개** 추가:
   - `TOSS_CLIENT_ID`: 발급받은 Client ID
   - `TOSS_CLIENT_SECRET`: 발급받은 Client Secret
3. 로컬 `.env` 파일에도 동일하게 추가:
   ```
   TOSS_CLIENT_ID=your_client_id_here
   TOSS_CLIENT_SECRET=your_client_secret_here
   ```
   또는 JSON 파일(`toss_config.json`)로 관리:
   ```json
   {"client_id": "...", "client_secret": "..."}
   ```
   ```
   TOSS_CONFIG_FILE=toss_config.json
   ```

> **기존 텔레그램 봇을 그대로 재사용**할 수 있습니다. `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` Secrets는 변경 없이 유지하세요.
