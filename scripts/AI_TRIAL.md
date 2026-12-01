# BAZE Luna 1건 실험

`python -m scripts.evaluate_ai --as-of 2026-11-29 --details`는 저장본을 읽어 대상 공지, 분석 필드, 전체 전송 바이트 수, 출력 제한, 승인 해시를 표시한다. 승인 해시는 공지 ID와 시스템 프롬프트를 포함한 실제 요청 본문을 묶는다. 발췌와 프롬프트를 로컬에서 검토하고 사용자가 승인한 후에만 실험 옵션을 사용한다.

실험에 사용할 계정의 `/models/` 응답과 과금 조건을 확인해 로컬 가격 프로필을 작성한다. 공개 문서에서 LLM의 `pricing` 하위 키와 단위를 확정할 수 없으므로 임의 매핑을 적용하지 않는다.

| 프로필 필드 | 값 |
| --- | --- |
| `model` | `gpt-6-luna` |
| `pricing_digest` | 계정의 해당 모델 카드 `pricing` 객체를 `crawler_utils.ai_parser.digest`로 계산한 SHA-256 |
| `input_usd_per_million` | 확인한 일반 입력 100만 토큰당 USD |
| `output_usd_per_million` | 추론 토큰을 포함해 적용할 출력 100만 토큰당 USD |
| `payment_fee_rate` | 확인한 결제 수수료율의 소수 표기 |
| `extra_credits` | 적용 가능한 별도 비용을 고려한 크레딧 여유분 |

가격 프로필은 인증 정보 없이 작성한다. 현재 모델 카드의 가격 해시가 바뀌면 실험은 중단된다. 환율, 크레딧 환산율, VAT 적용 여부는 호출 전 계정 모델 목록 응답에서 확인한다. 별도 비용이나 추론 과금 조건을 합리적으로 평가할 수 없으면 실험을 보류한다.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.evaluate_ai --as-of 2026-11-29 --live-test --notice-id suwon_667_88381 --approve-input '<승인된 SHA-256>' --pricing-profile '<검토한 로컬 JSON 경로>'
```

실험은 공유 SQLite 장부에서 동일 승인 해시의 재전송을 차단한다. 비용 비교는 `billing`의 요청별 보고값과 `trial_audit`의 호출 전후 기록을 조인해 확인한다. 잔액·사용량은 동시 사용자에게 영향을 받으므로 차감 근거는 요청별 `billing.deducted_credit`를 우선한다.

## 기존 로컬 카탈로그 분석

`scripts.preview_program_ai`는 저장한 HTML·OCR 근거와 로컬 SQLite를 사용한다.
기본 모드는 요청 크기와 승인 해시만 출력한다. 모의 응답 검증은 별도 SQLite
파일을 사용하며 Baze에 접속하지 않는다.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.preview_program_ai --id 182326249 --id 1099276874 --id 1708373708
.\.venv\Scripts\python.exe -X utf8 -m scripts.preview_program_ai --mode quote --id 1099276874 --pricing-profile reviewed-pricing.json
```

`quote`는 모델 정보만 조회하며 생성 요청을 보내지 않는다. 유료 생성은 비용과
입력을 확인하고 승인받은 이후에 한 건씩 `--mode live --id ID --pricing-profile
reviewed-pricing.json --approval HASH`로 실행한다. 공지별 승인 해시와 장부를
재사용하며, 확정값과 충돌 항목은 보존한다.
