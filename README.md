# gangdong-hanam-tracker
강동구·하남시 500세대 이상 아파트 146곳 실거래가·세대수 트래커

## 세대수(분양/임대) 데이터
- 원천: 국토교통부 K-apt 공동주택 단지 기본정보 (2026-12-18 추출, 관리비 공개의무단지) — `분양세대수` / `임대세대수`(공공+민간)
- `data/listings.json` 각 항목 필드
  - `households`: 단지 전체 세대수
  - `saleHouseholds`: 분양 세대수 (미확인 시 `null`)
  - `rentalHouseholds`: 임대 세대수 (미확인 시 `null`)
  - `kaptCode`, `householdsSource`: 단지코드와 값 출처
- 검증 보정: K-apt 원천값이 모집공고·지자체 공동주택현황·KB부동산·SH공사 자료와 어긋난 단지는 보정했고, 단지별 원천값·보정 사유를 `data/households_source.json`에 남겼다.
