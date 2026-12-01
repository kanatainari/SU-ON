# SU-ON

## 베타 실행과 Supabase 연결

프로젝트 루트에서 `py -m venv .venv`로 가상환경을 만들고 아래 기본
의존성을 설치합니다. `backend/.env`에 `DATABASE_URL`과
`SUON_JWT_SECRET`을 설정합니다. Supabase 대시보드의 PostgreSQL 연결
문자열을 사용하고, 외부 연결에는 `sslmode=require`를 지정합니다.
데이터베이스 비밀번호에 URL 예약 문자가 있으면 퍼센트 인코딩합니다.
연결 문자열과 JWT 키는 서버에만 보관합니다.

```dotenv
DATABASE_URL=postgresql://DB_USER:ENCODED_PASSWORD@DB_HOST:5432/postgres?sslmode=require
SUON_JWT_SECRET=GENERATED_64_HEX_CHARACTERS
```

API를 8000번에서 시작한 뒤 별도 PowerShell에서 아래 정적 파일 실행 절차로
`http://localhost:5500`을 엽니다.

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

기존 PostgreSQL 기본 스키마에 상세 카탈로그를 추가할 때는
[`001-catalog-postgresql.sql`](migrations/postgresql/001-catalog-postgresql.sql)을
사용합니다. 현재 운영 Supabase에는 이미 적용되어 있습니다.
[`001-catalog-rollback.sql`](migrations/postgresql/001-catalog-rollback.sql)은
카탈로그 확장 테이블에 데이터가 있으면 롤백을 거부합니다.

API 실행만으로 자동 크롤링이나 Luna가 시작되지 않습니다. 정기 수집 및
운영 반영 허용이 확인된 출처만 아래 **6시간 운영 수집 준비** 절차로
등록합니다. Canvas와 DSML은 현재 자동 수집 대상에서 제외합니다.

## 인증 설정과 기존 계정 전환

프로젝트 루트의 PowerShell에서 기본 의존성을 설치합니다.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:SUON_JWT_SECRET = (& .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))").Trim()
```

운영에서는 한 번 생성한 64자리 16진수 키를 서비스의 비밀 저장소나
`backend/.env`에 보관하고 모든 API 인스턴스에 같은 값을 주입합니다.
키가 없거나 형식 검사를 통과하지 못하면 시작이 중단됩니다. 키 교체 후에는
기존 JWT가 만료 시각과 관계없이 거부되므로 다시 로그인해야 합니다.

기존 로그인 경로에서 새 학번을 등록하거나 로그인할 때 비밀번호가 필요합니다.
신규 계정은 Argon2id 해시를 저장합니다. 기존 평문은 올바른 비밀번호로 첫
로그인할 때 해시로 전환됩니다. 잘못된 비밀번호로는 저장 값이 바뀌지 않습니다.
기존 `users.password`의 200자 컬럼을 그대로 사용합니다.

비밀번호가 비어 있던 계정은 관리자가 본인 확인 후 재설정해야 합니다.
과거 SQLite 사본에 들어 있던 비밀번호는 노출된 것으로 취급해 재설정합니다.
로그인하지 않은 평문 계정도 같은 명령으로 전환할 수 있습니다. 운영 실행은
DB 쓰기 승인 후 진행하며, 명령은 현재 환경의 `DATABASE_URL`을 우선 사용합니다.
비밀번호는 터미널에서 숨김 입력으로 두 번 받습니다.

```powershell
$suonStudentId = Read-Host "본인 확인을 마친 계정의 학번"
.\.venv\Scripts\python.exe -m scripts.reset_user_password $suonStudentId --apply
```

API는 저장소 루트의 `backend.main:app`으로 실행합니다.
`VSCodeFile/backend/main.py`의 이전 실행 경로는 차단했습니다.

## Git에 남은 사용자 데이터

다음 명령은 로컬 DB 파일을 보존하면서 Git 인덱스에서 두 경로를 제거합니다.

```powershell
git rm --cached -- VSCodeFile/backend/suon.db VSCodeFile/suon.db
```

기존 이력은 별도로 정리합니다. 자격 증명을 먼저 교체하고 협업자와 일정을
조율한 뒤, 승인된 별도 복제본에서 다음 명령으로 두 경로를 이력에서 제거합니다.
과거 파일명이 있었다면 그 경로도 포함합니다. 원격 반영 후에는 협업자가 새로
복제하고 포크·클론·PR 참조의 사본을 별도로 정리해야 합니다.
[GitHub 민감 데이터 제거 절차](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository)

```powershell
git filter-repo --sensitive-data-removal --invert-paths --path VSCodeFile/backend/suon.db --path VSCodeFile/suon.db
```

## 프로그램 조회 및 통합 수집

프로젝트 루트에서 기존 가상환경으로 API를 실행합니다. 프로그램 목록과
상세 조회는 각각 `/api/v1/programs`, `/api/v1/programs/{id}`입니다.
프론트엔드는 기존 API 주소인 `http://localhost:8000/api/v1`을 사용합니다.
로컬 Edge 검증용 정적 서버는 공개 파일만 복사한 디렉터리에서 실행합니다.
프론트엔드 수정 후에는 새 디렉터리에 다시 복사합니다.

```powershell
$suonWebRoot = Join-Path $env:TEMP ("suon-web-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $suonWebRoot | Out-Null
Copy-Item index.html,app.js,data.js,auth.js,mypage.js,styles.css,mypage.css -Destination $suonWebRoot -ErrorAction Stop
robocopy .\guides (Join-Path $suonWebRoot 'guides') *.html *.js *.css /S /XJ /NJH /NJS /NP
if ($LASTEXITCODE -ge 8) { throw "SU:ON 가이드 파일 복사 실패" }
.\.venv\Scripts\python.exe -m http.server 5500 --bind 127.0.0.1 --directory $suonWebRoot
```

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
.\.venv\Scripts\python.exe -X utf8 run_crawlers.py --pages 1 --details
```

통합 수집의 기본값은 읽기 전용입니다. `--schedule`을 사용하면 실행 중인
프로세스가 서울 기준 다음 00시, 06시, 12시, 18시부터 수집합니다.
페이지 기본 상한은 사이트당 20페이지입니다. 오래된 모집 중 공지를 놓치지
않도록 오래된 게시일을 만나도 목록 탐색을 중단하지 않습니다. 다음 페이지가
남아 있거나 상한에 도달한 경우 이후 범위는 미확인으로 기록합니다.

Linux에서는 가상환경의 `python run_crawlers.py --schedule`을 서비스의
실행 명령으로 지정하고 로그를 journal에 남길 수 있습니다. 외부 타이머를
사용한다면 시스템 시간대를 `Asia/Seoul`로 적용하고 `--schedule` 없이
00시, 06시, 12시, 18시에 실행합니다. Windows에서는 같은 명령을 foreground에서
실행하거나 작업 스케줄러에 6시간 간격의 단발 명령을 지정할 수 있습니다.
저장이 별도로 승인된 경우 `--execute-storage` 옵션을 추가합니다. 기존
DB에 대응하는 식별자를 확인하지 못한 취창업지원처 공지는 `HOLD`로 남습니다.

로컬 OCR을 포함하려면 `run_crawlers.py`에 `--ocr`를 추가합니다. 실행 시
Tesseract와 한국어·영어 모델을 확인합니다. 이 확인에 실패하면 해당 실행은
수집과 저장을 시작하기 전에 종료합니다. OCR과 문서 크기 제한이 적용됩니다.

### 운영 작업 스케줄러

운영 저장과 Luna 실행이 승인된 환경에서는 기존 실행기의 증분 AI 옵션을
사용합니다. 아래 명령을 상시 실행하거나, 기존 작업 스케줄러로 반복할
경우에는 같은 명령에서 `--schedule`만 뺍니다.

```powershell
.\.venv\Scripts\python.exe -X utf8 run_crawlers.py --schedule --execute-storage --incremental-ai --ai-pricing-profile reviewed-pricing.json --daily-ai-credits 50
```

최초 실행은 기존 공지의 본문과 포스터 지문을 기준선으로 저장합니다.
이후 신규 공지와 본문·포스터 내용이 달라진 공지만 Luna 후보가 됩니다.
같은 이미지 바이트의 OCR 결과를 재사용하며, 모집 상태 계산은 기존
규칙을 사용합니다. 서울 시간 기준 일일 한도는
`--daily-ai-credits` 또는 `SUON_AI_DAILY_CREDITS`로 조정합니다.
계정 과금 정보를 확인할 수 없거나 한도를 넘을 수 있으면 크롤링과 규칙
기반 저장을 계속하고 AI는 대기 상태로 기록합니다. 대기 중인 공지와
실패한 공지는 원문이 그대로인 주기에 다시 호출하지 않습니다.
[계정 가격 프로필 형식](scripts/AI_TRIAL.md)

Windows 작업 스케줄러에서 프로그램에
`C:\Users\kt246\Desktop\SU-ON\.venv\Scripts\python.exe`, 인수에
`-X utf8 run_crawlers.py --ocr`, 시작 위치에
`C:\Users\kt246\Desktop\SU-ON`을 지정합니다. Windows 시간대를 한국 표준시로
설정하고 00:00에 시작해 6시간마다 무기한 반복하도록 구성합니다.
이미 실행 중인 경우 새 인스턴스를 시작하지 않도록 설정합니다. 통합 실행기도
같은 실행 계정의 로컬 파일 잠금으로 중복 기동을 차단합니다.
호스트 한 대에서 한 계정으로 운영하고, 통합 실행기와 개별 크롤러를 동시에
예약하지 않습니다.

등록 전에 운영 계정에서 다음 단발 명령으로 DB 연결과 OCR을 확인합니다.

```powershell
.\.venv\Scripts\python.exe -X utf8 run_crawlers.py --pages 1 --ocr --details
```

Tesseract에 `kor`와 `eng` 학습 데이터가 필요합니다. PATH 밖에 설치했다면
운영 계정의 `SUON_TESSERACT`에 실행 파일의 절대 경로를 지정합니다.
`requirements-attachments.txt`와 `requirements-ocr.txt`는 문서·이미지 처리용
추가 의존성입니다. 통합 실행기는 Luna를 호출하지 않습니다.

정기 저장을 승인한 뒤에는 작업 인수를
`-X utf8 run_crawlers.py --ocr --execute-storage`로 지정합니다.
작업 계정에만 `backend/.env` 읽기 권한을 주고 `DATABASE_URL`을 설정합니다.
정적 웹 서버에는 배포할 프론트엔드 파일만 제공합니다.
저장 시 기존 프로그램 ID와 품질 감사로 지정된 필드 값은 유지하고,
신뢰 가능한 모집 기간을 사용해 시점에 따라 달라지는 모집 상태를 갱신합니다.

### Canvas 공개 비교과 과정

`python run_crawlers.py --canvas-public --pages 2 --ocr --details`는 기존 수집기에 Canvas 공개 목록을 추가하는 일회성 점검이다. 익명 공개 목록의 세션과 페이지 인덱스로 JSON을 읽고, 모집 기간·학습 기간 및 본문에 표기된 제출 기간을 각각 처리한다. 썸네일과 본문 포스터의 출처를 구분한다. Canvas의 정기 수집 및 재게시 허용 범위 확인 전에는 스케줄 모드와 운영 저장에서 제외한다.

수원대 통합공지는 제목·표·본문·첨부에서 공모전 제출, 행사 일정, 모집 기간 및 주관 기관을 구분한다. 취업지원처는 정형 신청·교육 기간과 본문·포스터의 혜택·마일리지·절차를 대조한다. DS&ML은 본문, 포스터, 첨부 및 외부 신청 링크에서 참여 조건·활동·혜택을 추출한다. Canvas는 정형 신청·학습 기간을 각각 사용하고 설명 HTML과 포스터에서 대상·조건·제출 일정을 확인한다. 같은 공지가 여러 곳에 게시된 경우 출처와 마감의 용도를 각각 유지한다.

대표 양식 점검에는 통합공지 자율주행, 메이저페스타, 생성형 AI 활용 학습 수기 공모전, 취업지원처 졸업생 멘토, 반도체 공정교육, Google AI Professional Certificate, DS&ML AI 챌린저, AI 바이브코딩, 교외 경진·학술대회 활동 지원, Canvas PerkinElmer 특강, 생성형 AI 활용 학습 수기 공모전, AI 활용 온라인 학습법워크숍을 사용했다.

### 로컬 카탈로그 스키마

`python -m scripts.migrate_catalog_v2`는 미리보기 SQLite만 열어 `local-refresh/backups`에 온라인 백업을 만든다. 프로그램 원본 행과 외래 키를 검사하고, 마이그레이션 중 오류가 나면 트랜잭션을 롤백한다. 완료된 마이그레이션을 되돌릴 때는 로컬 미리보기를 중지하고 첫 백업을 별도 위치에 복원해 검증한 뒤 미리보기 DB로 교체한다. 운영 연결 설정을 읽지 않는다.

`programs`는 공통 필드와 원본 OCR·AI 증거, 기존 키워드를 보존한다. `canvas_programs`, `career_programs`, `notice_programs`는 출처 고유 필드를 담고, `career_courses`는 출처에서 실제로 확인된 개별 신청 단위다. 출처별 `*_program_details` 뷰에서 공통 필드를 조인해 조회한다. `program_schedules`, `program_benefits`, `program_assets`는 기존 JSON/포스터 필드를 조회하는 뷰다. `program_evidence`의 필드별 상태와 출처 참조는 원본 값을 복제하지 않는다. 새 키워드 관계 테이블은 이후 작업을 위해 비워 둔다.

사이트 및 통합 수집에서 DSML 단독 게시판을 비활성화한다. 통합공지의 작성 부서·주관 기관은 필터 조건에 포함하지 않는다.

### 6시간 운영 수집 준비

통합공지, 취업지원처, 공개 Canvas를 출처별로 실행한다. 단독 DSML 게시판은 실행 대상에서 제외한다. PostgreSQL 상세·회차·근거 저장은 공통 프로그램 저장과 같은 트랜잭션에서 실행하며, 취업지원처 미확인 ID나 URL 불일치는 HOLD 처리한다. 출처 수집이 중단되면 해당 출처 배치를 보류한다. 모집 상태 갱신은 검증된 기간 정보로 수행한다.

운영 저장 옵션 없이 아래 명령을 실행하면 운영 스키마와 수집 후보를 읽기 전용으로 점검한다. Luna는 기본 비활성이다.

```powershell
.\.venv\Scripts\python.exe -X utf8 run_crawlers.py --pages 1 --ocr --canvas-public
```

정기 수집과 운영 반영이 허용된 출처에만 `--source`를 지정한다. 통합공지는 `suwon`, 취업지원처는 `career`를 사용한다. 아래는 통합공지 단독 실행 예시다.

```powershell
.\.venv\Scripts\python.exe -X utf8 run_crawlers.py --source suwon --ocr --execute-storage
```

상주 실행을 선택할 때는 위 명령에 `--schedule`을 추가한다. Windows 작업 스케줄러를 선택한 경우는 아래의 1회 실행 액션을 사용한다. Windows 시간대는 KST여야 하며 실행 계정에 DB 설정 읽기와 Tesseract `kor+eng` 접근이 필요하다. 아래 등록 명령은 운영 쓰기 승인 이후에만 실행한다.

```powershell
if ((Get-TimeZone).Id -ne 'Korea Standard Time') { throw 'Windows task requires KST' }
$root = (Get-Location).Path
$python = Join-Path $root '.venv\Scripts\python.exe'
$runner = Join-Path $root 'run_crawlers.py'
$source = 'suwon' # Change to 'career' only if that source is authorized.
$action = New-ScheduledTaskAction -Execute $python -WorkingDirectory $root -Argument ('-X utf8 "' + $runner + '" --source ' + $source + ' --ocr --execute-storage')
$triggers = @(0,6,12,18 | ForEach-Object { New-ScheduledTaskTrigger -Daily -At ((Get-Date).Date.AddHours($_)) })
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "SU-ON $source 6h KST" -Action $action -Trigger $triggers -Settings $settings
```

실행 계정의 `%LOCALAPPDATA%\suon`에 중복 실행 잠금, 이미지 해시 OCR 캐시와 회전 로그 `crawler.log`가 저장된다. 편집이 없는 원문은 기존 결과와 근거를 재사용한다. Luna 선별 분석은 별도 승인 후 `--incremental-ai --ai-pricing-profile <검토된 요금 파일> --daily-ai-credits 50`으로 활성화할 수 있다. 가입자 수만 바뀌거나 동일 본문·포스터가 반복 수집되면 Luna를 호출하지 않는다. 과금 확인 실패, 예산 소진 및 기존 요청 실패는 장부에 기록하고 중복 청구를 차단한다.
