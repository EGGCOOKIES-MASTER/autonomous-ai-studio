# Autonomous AI Studio

Roblox 공개 게임 지표를 수집해 SQLite에 저장하는 Python CLI입니다. Python 3.10 이상과 표준 라이브러리로 실행하며 호출에 API 키, 로그인, 결제가 필요하지 않습니다.

## 실행

```sh
python -m market 994732206 --days 7
python -m unittest discover -s tests -v
```

게임 ID는 Roblox **Universe ID**를 입력합니다. 여러 ID를 공백으로 구분할 수 있습니다. 기본 DB는 `data/market.sqlite3`입니다. 클라우드에서 예약 실행할 경우 `--db`로 영속 볼륨의 경로를 지정해 모든 실행이 같은 DB와 호출 원장을 사용하게 합니다.

RoWatcher는 완료된 날짜의 평균·최소·최대 동시접속 수를 제공합니다. 수집 결과에는 출처, 요청 URL, 관측 기간, 수집 시간이 저장됩니다. RoWatcher 데이터를 인용할 때 RoWatcher를 표시하고 데이터 출처 링크를 첨부합니다. [공식 API 안내](https://rowatcher.com/developers) · [이용 약관](https://rowatcher.com/terms)

Roblox 정책과 해당 사용 범위를 검토한 운영자는 `--allow-roblox`를 지정할 수 있습니다. 그러면 RoWatcher를 사용할 수 없을 때, Roblox의 문서화된 공개 실험적 게임 엔드포인트에서 게임명·현재 동시접속·누적 방문을 읽습니다. SQLite에는 이 값을 별도의 `live_snapshot`으로 저장합니다. 누락된 과거 일별 지표는 결측으로 남습니다. [게임 API](https://create.roblox.com/docs/cloud/reference/domains/games) · [Roblox 약관](https://en.help.roblox.com/hc/en-us/articles/115004647846-Roblox-Terms-of-Use) · [서드파티 앱 정책](https://en.help.roblox.com/hc/en-us/articles/37924211313044-Creator-Third-Party-App-Policy)

## 호출 한도와 결과

- RoWatcher는 공식 무키 IP당 500회/일 중 최대 480회/일만 이 DB에서 예약합니다. Roblox에는 자체 보수적 제한인 60회/일을 적용합니다. 두 소스 모두 요청 예약 사이에 최소 2초를 둡니다. 같은 공인 IP에서 다른 수집기를 함께 운영하면 그 사용량도 고려해야 합니다.
- `429` 또는 `Retry-After`는 다음 요청 가능 시각을 DB에 기록합니다. RoWatcher의 일일 한도는 UTC 자정 기준입니다. 권한 오류는 즉시 중단하고 24시간 동안 해당 소스에 요청하지 않습니다. 일시 오류는 최대 세 번 재시도합니다.
- 출력은 대상별 JSON입니다. `collected`는 RoWatcher 일별 이력, `snapshot_fallback`은 Roblox 시점 관측치, `cached`는 지난 24시간 이내에 저장된 결과, `unavailable`은 사용할 데이터가 없는 상태입니다. 대상 하나라도 `unavailable`이면 종료 코드 1입니다. `inserted`가 0이면 새 행 없이 기존 관측치를 유지했다는 뜻입니다.
- SQLite 키는 출처·Universe ID·관측 유형·기간입니다. 완료된 날짜의 이력은 일별로, 시점 관측치는 UTC 5분 구간별로 한 건을 보관합니다. 테스트는 임시 합성 DB에서 실행하며 운영 DB와 분리됩니다.

제한된 Cloud 환경에서는 HTTPS 송신 허용 목록에 `rowatcher.com`을 추가합니다. Roblox 옵션을 사용할 경우 `games.roblox.com`도 필요합니다. 클라이언트는 제공된 프록시와 TLS 설정을 따릅니다.
