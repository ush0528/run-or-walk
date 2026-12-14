# BIMS 수집기

갤럭시 S21(Termux)에서 부산 BIMS 정류소 도착정보와 노선별 버스 위치를 수집합니다.
추가 패키지 없이 파이썬 기본 기능만 사용합니다.

## 준비

```bash
pkg install python -y
termux-setup-storage
cp keys.example.json keys.local.json   # 인증키 입력 (이 파일은 저장소에 올라가지 않음)
nano bims_collector.py                  # STOPS에 정류소 번호 입력
```

## 명령

| 명령 | 하는 일 |
|---|---|
| `python bims_collector.py find 성곡시장입구` | 정류소 번호(bstopid) 찾기 |
| `python bims_collector.py test` | 정류소마다 한 번씩 호출해 보기, 자동 간격 확인 |
| `python bims_collector.py plan` | 한도에 맞는 조회 간격 계산 |
| `termux-wake-lock && python bims_collector.py run` | 수집 시작 (06~23시) |
| `python bims_collector.py status` | 오늘 호출 수, 마지막 수집이 몇 분 전인지, 파일 크기, 알림 설정 여부 |
| `python bims_collector.py notify` | 알림 시험: ntfy 시험 메시지 + healthchecks 신호 1회 |
| `python bims_collector.py summary` | 어제 요약을 지금 만들어 ntfy로 보내기 (시험용) |

## 동작

- 상세기능별 하루 한도(`DAILY_LIMIT`)와 남은 시간을 보고 조회 간격을 자동으로 조절합니다 (최소 15초).
- 응답은 가공하지 않고 조회 시각과 함께 `내장 저장공간/BIMS/날짜/`에 저장합니다.
- 지난 날짜의 파일은 자동으로 `.jsonl.gz`로 압축합니다.

## 저장 파일

| 파일 | 내용 |
|---|---|
| `stopArr.jsonl` | 정류소 도착정보 원본 |
| `busPos.jsonl` | 노선별 버스 위치 원본 |
| `_counts.json` | 키·기능별 오늘 호출 수, 마지막 수집 시각 |
| `_errors.jsonl`, `_log.txt` | 오류와 진행 기록 |

## 알림 (선택)

`keys.local.json`에 `NTFY_TOPIC`(ntfy 주제 이름)과 `HC_PING_URL`(healthchecks.io Ping URL)을 적으면 켜집니다. 둘 다 비밀 값이라 저장소에 올리지 않습니다. 없으면 알림 없이 수집만 합니다.

| 알림 | 언제 | 방법 |
|---|---|---|
| 생존 신호 | 5분마다 (밤에도) | healthchecks.io. 신호가 끊기면(기기 꺼짐, 인터넷 끊김) 사이트가 경고를 보냄 |
| 실패 신호 | 수집 시간대(06~23시)에 10분 넘게 성공한 호출이 없을 때 | healthchecks.io `/fail` |
| 어제 요약 | 매일 07시 이후 처음 한 번 | ntfy |
| 시작·오류 | 수집기 시작 (30분에 한 번), 오류 종료 (1시간에 한 번) | ntfy |

알림 전송이 실패해도 수집은 멈추지 않습니다.
