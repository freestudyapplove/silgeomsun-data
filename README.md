# silgeomsun-data (실검순 순위 수집기)

이 저장소는 **실검순 앱이 읽는 순위 파일**을 15분마다 자동으로 만들어요.

- `collector/collect.py` : 순위를 모으는 프로그램 (공식 공개 데이터만 사용)
- `.github/workflows/collect.yml` : 15분마다 자동 실행 설정
- `docs/data/*.json` : 앱이 읽는 순위 파일 (자동으로 생겨요)
- `docs/privacy.html` : 개인정보처리방침 (구글 플레이에 이 주소를 적어요)

## 처음 한 번 설정
1. Settings → Secrets and variables → Actions 에 `YT_API_KEY`, `KOBIS_KEY` 를 넣어요.
2. Settings → Pages → Branch 를 `main`, 폴더를 `/docs` 로 정하고 Save.
3. Actions → collect → Run workflow 로 처음 한 번 직접 실행해요.

자세한 순서는 '실검순 구글 플레이 등록 안내서'를 보세요.
