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
| `python bims_collector.py run` | 수집 시작 (06~23시). **직접 입력하지 않음**: 아래 '자동 실행'이 켜 주며, 두 개가 돌면 호출 수가 두 배가 됨 |
| `python bims_collector.py backup` | 지난 날짜 폴더를 지금 바로 Google Drive에 백업 (`--force`: 이미 백업한 것도 다시) |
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
| 생존 신호 | 5분마다 (밤에도) | healthchecks.io. 신호가 끊기면(기기 꺼짐, 인터넷 끊김) 마지막 신호 뒤 약 35분(주기 5분 + 유예 30분)에 사이트가 경고를 보냄 |
| 실패 신호 | 수집 시간대(06~23시)에 10분 넘게 성공한 호출이 없을 때 | healthchecks.io `/fail` |
| 어제 요약 | 매일 07시 이후 처음 한 번 | ntfy |
| 시작·오류 | 수집기 시작 (30분에 한 번), 오류 종료 (1시간에 한 번) | ntfy |

알림 전송이 실패해도 수집은 멈추지 않습니다.

## 자동 실행과 재시작 (Termux:Boot)

2026-11-28 새벽에 휴대폰이 Termux를 종료해 수집이 16일간 멈춘 뒤(자세한 경위는 `docs/dev-log` 브랜치의 개발 기록 03), 휴대폰이 켜질 때 자동으로 수집기를 시작하고 꺼지면 60초 뒤 다시 켜도록 했습니다.

| 준비 | 방법 |
|---|---|
| Termux:Boot 설치 | Termux와 같은 배포처(`f-droid.org/packages/com.termux.boot`)에서 APK를 받아 설치. Play 프로텍트 경고가 뜨면 무시하고 설치(옛 안드로이드 기준 앱이라서). 설치 후 **앱을 한 번 열기** |
| 절전 예외 | Termux, Termux:Boot의 배터리를 '제한 없음'으로. 개발자 옵션의 '하위 프로세스 제한 사용 중지' 켜기(안드로이드 12 이상) |
| 자동 실행 파일 | 아래 내용을 `~/.termux/boot/start-bims`로 저장하고 `chmod +x` |

```sh
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
cd ~
while true; do
  echo "$(date '+%F %T') START" >> ~/bims_run.txt
  python bims_collector.py run >> ~/bims_run.txt 2>&1
  echo "$(date '+%F %T') STOPPED code=$? - restart in 60s" >> ~/bims_run.txt
  sleep 60
done
```

- 시작·종료 시각과 오류는 `~/bims_run.txt`에 남습니다 (종료 코드 143 = 사람이 `pkill`로 끈 것).
- 수집기를 껐다 켜야 할 때(코드 교체 등): `pkill -f "bims_collector.py run"` 한 줄. 60초 뒤 새 코드로 다시 시작합니다.
- Termux를 최근 앱 화면에서 밀어 닫으면 수집기도 같이 꺼집니다.
- 수집기는 잠금 파일(`~/.bims_lock`)로 **한 개만** 실행됩니다. 이미 돌고 있을 때 `run`을 다시 실행하면 "이미 다른 수집기가 실행 중"이라고 알리고 종료 코드 3으로 끝납니다. `status`의 "수집기 실행" 줄로 돌고 있는지 볼 수 있습니다 (잠금 기능이 없던 옛 버전이 돌고 있으면 "아니오"로 보일 수 있으니 한 번 `pkill`로 재시작).
- 호출 한도를 넘어 HTTP 429가 오면 그 호출만 10분 쉬고 ntfy로 알립니다. 자정 압축·백업이 실패해도 수집은 멈추지 않고 10분 뒤 다시 시도합니다.

## Google Drive 백업 (rclone)

날짜가 바뀐 뒤 수집기의 첫 반복에서 전날 폴더를 `.jsonl.gz`로 압축하고, `rclone`이 있으면 `gdrive:뛸까말까_BIMS/날짜`로 복사합니다. 성공하면 폴더에 `_backup_ok`를 만들어 다시 올리지 않고, 실패하면 `_log.txt`에 기록한 뒤 다음 날 다시 시도합니다 (수집은 계속). rclone이 없으면 백업만 건너뜁니다. 아침 요약 알림에 `Drive 백업 완료` 또는 `⚠️ 아직 안 됨`이 표시됩니다.

**설정은 폰에만 있습니다.** Google 로그인 정보(token)와 OAuth 클라이언트 비밀번호는 rclone 설정 파일(`rclone config file`로 위치 확인)에 있고, 저장소에는 올리지 않습니다.

| 순서 | 할 일 |
|---|---|
| 1 | `pkg install rclone -y` |
| 2 | Google Cloud 콘솔에서 **직접 OAuth 클라이언트** 만들기 (rclone 공용 ID는 중단 예정): 프로젝트 만들기 → Google Drive API 사용 설정 → OAuth 동의 화면(앱 이름, 지원 이메일, 외부) → **앱 게시(프로덕션)** → 클라이언트 만들기(데스크톱 앱). 결제 수단은 필요 없음 |
| 3 | 앱 게시 때 홈페이지와 개인정보처리방침 주소가 필요하면 이 저장소와 `PRIVACY.md`를 사용. **게시하지 않고 '테스트'로 두면 로그인 정보가 7일마다 만료**되어 백업이 멈춤 |
| 4 | `rclone config` → `n` (새로 만들기) → 이름 `gdrive` → 종류 `drive` → client_id·client_secret 입력 → 권한 범위 `1`(전체) → 브라우저 로그인. "확인하지 않은 앱" 경고가 뜨면 **고급 → (앱 이름)(으)로 이동**을 눌러 허용 (직접 만든 앱이라 심사를 안 받았을 뿐) |
| 5 | 확인: `rclone lsd gdrive:` 로 드라이브 폴더 목록이 나오는지 |

| 점검 | 명령 |
|---|---|
| 지금 바로 백업 | `python ~/bims_collector.py backup` |
| Drive 남은 용량 | `rclone about gdrive:` (12/14 ~ 3/31 약 7 GB가 올라감) |
| 휴대폰 남은 용량 | `df -h ~/storage/shared` (백업 뒤에도 압축본이 폰에 남음) |
| Drive 폴더 | Google Drive의 `뛸까말까_BIMS` |

⚠️ `rclone config` 완료 화면, 인증키, client_secret은 캡처하거나 공유하지 않습니다 (token이 보임).

## 폰을 초기화하거나 바꿀 때 (복구 순서)

| 순서 | 할 일 |
|---|---|
| 1 | Termux 설치 (`f-droid.org/packages/com.termux` 웹사이트의 APK) 후 `pkg update && pkg upgrade -y` |
| 2 | `pkg install python rclone curl -y` → `termux-setup-storage` |
| 3 | 코드 받기: `curl -L -o bims_collector.py https://raw.githubusercontent.com/ush0528/run-or-walk/main/collector/bims_collector.py` 와 `stops.json` (캐시된 옛 파일이 오면 주소의 `main` 대신 커밋 번호를 쓰고 `wc -c`로 파일 크기 확인) |
| 4 | `keys.local.json` 만들기 (`keys.example.json` 참고, 비밀 값은 직접 입력. 알림 값이 없으면 알림 없이 수집만 함) |
| 5 | Drive 백업 설정 (위 표 4 ~ 5번) |
| 6 | Termux:Boot 설치, 배터리 예외, `~/.termux/boot/start-bims` 만들기 (위 '자동 실행') |
| 7 | `python bims_collector.py test` → 휴대폰 재부팅 → `python ~/bims_collector.py status`에서 `마지막 수집: 0분 전` 확인 |
| 8 | 알림 설정(ntfy 앱 구독, healthchecks.io 항목)이 필요하면 위 '알림' 참고 |

폰을 초기화하면 내장 저장공간의 `BIMS` 폴더가 사라질 수 있으므로, 초기화 전에 `python ~/bims_collector.py backup`으로 지난 날짜 자료를 Drive에 올려 둡니다. 당일 자료는 자정이 지나야 Drive에 사본이 생깁니다.
