"""네이버 지도 검색결과 텍스트에서 가게 정보를 파싱하는 유틸리티 모듈.

네이버 지도의 상세페이지(entryIframe)는 CSS 클래스명이 배포마다 바뀌므로,
비교적 안정적인 한국어 라벨 텍스트("주소", "영업시간" 등)와 화면에 보이는
줄바꿈 순서를 기준으로 정보를 추출한다. 페이지 구조가 바뀌면 이 파일의
정규식/라벨 문자열을 갱신해야 할 수 있다.
"""

from __future__ import annotations

import re
from typing import Optional

RATING_RE = re.compile(r"별점\s*\n\s*([0-5](?:\.[0-9]{1,2})?)")
REVIEW_COUNT_RE = re.compile(r"리뷰\s*([\d,]+)")
BUSINESS_STATUS_RE = re.compile(r"(영업\s*중|영업\s*전|영업\s*종료|준비\s*중|휴무)")

# 시/도, 시/군/구, 읍/면/동/가/리 순서로 등장하는 한글 행정구역 토큰을 찾는다.
SIDO_RE = re.compile(r"[가-힣]+(?:특별시|광역시|특별자치시|특별자치도|도)")
GU_RE = re.compile(r"[가-힣0-9]+(?:시|군|구)(?!\S)")
DONG_RE = re.compile(r"[가-힣0-9]+(?:동|읍|면|가|리)(?!\S)")


def extract_after_label(text: str, label: str) -> Optional[str]:
    """`label` 한 줄만 있는 라인 다음에 나오는 첫 비어있지 않은 줄을 반환한다."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.strip() == label:
            for j in range(i + 1, len(lines)):
                candidate = lines[j].strip()
                if candidate:
                    return candidate
    return None


def parse_rating(text: str) -> Optional[float]:
    match = RATING_RE.search(text)
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def parse_review_count(text: str) -> int:
    match = REVIEW_COUNT_RE.search(text)
    if not match:
        return 0
    try:
        return int(match.group(1).replace(",", ""))
    except ValueError:
        return 0


def parse_business_status(text: str) -> str:
    status = extract_after_label(text, "영업시간")
    if status:
        match = BUSINESS_STATUS_RE.search(status)
        if match:
            return match.group(1).replace(" ", "")
    match = BUSINESS_STATUS_RE.search(text)
    return match.group(1).replace(" ", "") if match else "정보없음"


def parse_address(text: str) -> str:
    address = extract_after_label(text, "주소")
    return address if address else ""


def parse_category(text: str, name: str) -> str:
    """상세페이지 텍스트에서 카테고리(업종)를 추출한다.

    가게명이 페이지에 두 번(상단 타이틀, 본문 헤더) 등장하는 점을 이용해
    두 번째로 등장하는 지점 바로 다음 줄을 카테고리로 간주한다. 그 줄에
    리뷰 수가 붙어 나오는 경우("육류,고기요리리뷰 2,877")도 있어 제거한다.
    """
    first = text.find(name)
    if first == -1:
        return ""
    second = text.find(name, first + len(name))
    if second == -1:
        return ""
    remainder = text[second + len(name):]
    for line in remainder.split("\n"):
        candidate = line.strip()
        if candidate and candidate != "별점":
            candidate = re.sub(r"리뷰\s*[\d,]+.*", "", candidate).strip()
            return candidate
    return ""


def parse_dong(address: str, guide_text: str = "") -> tuple[str, str]:
    """도로명/지번 주소에서 (시군구, 동네) 튜플을 뽑아낸다.

    도로명 주소는 행정동 명을 포함하지 않는 경우가 많아, 주소에서 못 찾으면
    "찾아가는길" 안내 문구(guide_text)에서 동/읍/면/가/리로 끝나는 토큰을
    보조적으로 탐색한다. 그래도 없으면 구/군 이름만이라도 채운다.
    """
    tokens = address.split()
    gu = ""
    for tok in tokens:
        if GU_RE.fullmatch(tok):
            gu = tok
            break

    dong = ""
    for tok in tokens:
        if DONG_RE.fullmatch(tok):
            dong = tok
            break

    if not dong and guide_text:
        match = DONG_RE.search(guide_text)
        if match:
            dong = match.group(0)

    if not dong:
        dong = gu if gu else "정보없음"

    return gu, dong


def format_neighborhood(gu: str, dong: str) -> str:
    """구/군과 동네를 CSV의 '동네' 컬럼 하나로 합친다."""
    if gu and dong and gu != dong:
        return f"{gu} {dong}"
    return dong or gu or "정보없음"
