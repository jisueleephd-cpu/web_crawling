"""Playwright(sync API) 기반 네이버 지도 맛집 크롤러.

네이버 지도(map.naver.com)에서 "{도시명} 맛집"으로 검색한 뒤, 검색 결과
목록(iframe#searchIframe)을 끝까지 스크롤하고 각 항목을 클릭해 상세페이지
(iframe#entryIframe)에서 정보를 추출한다.

주의: 네이버 지도의 DOM 클래스명은 배포마다 바뀔 수 있다. 이 모듈은
`#_pcmap_list_scroll_container`, `a.YTJkH`(목록 항목 링크)처럼 비교적
오래 유지되어 온 값을 사용하지만, 동작하지 않으면 개발자도구 Elements 탭으로
현재 구조를 확인하고 이 파일 상단의 선택자 상수를 갱신해야 한다.
"""

from __future__ import annotations

import logging
import random
import time
import urllib.parse
from dataclasses import dataclass
from typing import Optional

from playwright.sync_api import (
    Browser,
    Error as PlaywrightError,
    Frame,
    Page,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)

import parser as addr_parser

logger = logging.getLogger(__name__)

SEARCH_URL_TEMPLATE = "https://map.naver.com/p/search/{query}"
LIST_IFRAME_NAME = "searchIframe"
ENTRY_IFRAME_NAME = "entryIframe"
LIST_SCROLL_CONTAINER = "#_pcmap_list_scroll_container"
LIST_ITEM_SELECTOR = f"{LIST_SCROLL_CONTAINER} ul > li"
LIST_ITEM_LINK_SELECTOR = f"{LIST_SCROLL_CONTAINER} ul > li a.YTJkH"
CAPTCHA_MARKER = "보안 확인을 완료해 주세요"

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)


class CaptchaDetected(Exception):
    """네이버의 보안 확인(캡차) 화면이 감지되었을 때 발생시키는 예외.

    이 경우 즉시 재시도하면 차단이 더 심해지는 경향이 있어(관찰 결과), 재시도
    없이 바로 실패 처리하고 다음 항목 전에 더 긴 냉각(cooldown) 시간을 둔다.
    """


@dataclass
class PlaceItem:
    """수집된 가게 한 건에 대한 정보."""

    neighborhood: str
    name: str
    category: str
    rating: Optional[float]
    review_count: int
    address: str
    business_status: str
    url: str
    is_recommended: bool = False


class NaverMapCrawler:
    """네이버 지도에서 "{도시명} 맛집" 검색 결과를 수집하는 크롤러.

    `with NaverMapCrawler(...) as crawler:` 형태로 사용한다.
    """

    def __init__(self, headless: bool = False, min_rating: float = 4.0, max_retries: int = 2):
        self.headless = headless
        self.min_rating = min_rating
        self.max_retries = max_retries
        self._playwright = None
        self._browser: Optional[Browser] = None

    def __enter__(self) -> "NaverMapCrawler":
        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(headless=self.headless)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._browser:
            self._browser.close()
        if self._playwright:
            self._playwright.stop()

    def crawl(self, city: str) -> tuple[list[PlaceItem], list[str]]:
        """도시명을 검색해 맛집 목록을 수집한다.

        Returns:
            (수집된 PlaceItem 목록, 실패 항목 설명 문자열 목록)
        """
        assert self._browser is not None, "with 블록 안에서 사용해야 합니다."
        context = self._browser.new_context(
            user_agent=DEFAULT_USER_AGENT,
            viewport={"width": 1400, "height": 1000},
            locale="ko-KR",
        )
        page = context.new_page()
        failed: list[str] = []
        items: list[PlaceItem] = []

        try:
            query = f"{city} 맛집"
            url = SEARCH_URL_TEMPLATE.format(query=urllib.parse.quote(query))
            logger.info("네이버 지도 검색 시작: %s", url)
            page.goto(url, wait_until="domcontentloaded", timeout=30000)

            list_frame = self._get_list_frame(page)
            if list_frame is None:
                logger.error(
                    "검색 결과 목록(iframe)을 찾지 못했습니다. '%s'에 대한 검색 결과가 없을 수 있습니다.",
                    city,
                )
                return items, failed

            total = self._scroll_list(list_frame)
            logger.info("총 %d개 항목을 목록에서 확인했습니다.", total)

            seen_names: set[str] = set()
            index = 0
            while index < total:
                name_hint = f"index={index}"
                cooldown = random.uniform(1.0, 3.0)
                try:
                    li_links = list_frame.query_selector_all(LIST_ITEM_LINK_SELECTOR)
                    if index >= len(li_links):
                        logger.warning("목록 항목 수가 줄어들어 index=%d 를 건너뜁니다.", index)
                        index += 1
                        continue
                    name_hint = li_links[index].inner_text().split("\n")[0]
                    item = self._extract_detail(page, list_frame, index, name_hint)
                    if item is not None and item.name not in seen_names:
                        seen_names.add(item.name)
                        items.append(item)
                        logger.info("[%d/%d] 수집 완료: %s", index + 1, total, item.name)
                    index += 1
                except CaptchaDetected as exc:
                    reason = f"{name_hint}: {exc}"
                    logger.warning("항목 처리 실패 (%s)", reason)
                    failed.append(reason)
                    cooldown = random.uniform(6.0, 12.0)
                    index += 1
                except Exception as exc:  # noqa: BLE001 - 개별 항목 실패가 전체를 중단시키면 안 됨
                    reason = f"{name_hint}: {exc}"
                    logger.warning("항목 처리 실패 (%s)", reason)
                    failed.append(reason)
                    index += 1
                finally:
                    time.sleep(cooldown)

                if list_frame.is_detached():
                    logger.warning("검색 목록 프레임 연결이 끊겨 페이지를 다시 불러옵니다.")
                    page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    refreshed = self._get_list_frame(page)
                    if refreshed is None:
                        logger.error("페이지 복구에 실패해 남은 항목 수집을 중단합니다.")
                        break
                    list_frame = refreshed
                    total = self._scroll_list(list_frame)
                    logger.info("복구 후 목록 재확인: %d개 항목", total)
        finally:
            context.close()

        return items, failed

    # -- 내부 헬퍼 ------------------------------------------------------

    def _get_list_frame(self, page: Page, timeout_ms: int = 20000) -> Optional[Frame]:
        # searchIframe은 name 속성이 JS로 나중에 붙는 데다, 지도가 초기
        # 좌표에 맞춰 자리잡는 동안 플레이스홀더 iframe이 실제 iframe으로
        # 교체(detach)되기도 한다. 그래서 프레임을 찾은 뒤에도 컨테이너
        # 대기 중 detach 에러가 나면 프레임을 다시 조회하며 재시도한다.
        step = 300
        waited = 0
        while waited <= timeout_ms:
            frame = page.frame(name=LIST_IFRAME_NAME)
            if frame is not None:
                try:
                    frame.wait_for_selector(LIST_SCROLL_CONTAINER, timeout=2000)
                    return frame
                except PlaywrightError:
                    pass  # 아직 컨테이너가 없거나 프레임이 detach됨 - 재조회
            page.wait_for_timeout(step)
            waited += step
        return None

    def _scroll_list(self, list_frame: Frame, max_idle_rounds: int = 3, max_rounds: int = 200) -> int:
        """목록 컨테이너를 끝까지 스크롤하며 더 이상 새 항목이 없을 때까지 반복한다."""
        prev_count = -1
        idle = 0
        for _ in range(max_rounds):
            list_frame.eval_on_selector(LIST_SCROLL_CONTAINER, "el => el.scrollTo(0, el.scrollHeight)")
            list_frame.wait_for_timeout(700 + random.randint(0, 400))
            count = list_frame.eval_on_selector_all(LIST_ITEM_SELECTOR, "els => els.length")
            if count <= prev_count:
                idle += 1
            else:
                idle = 0
            prev_count = count
            if idle >= max_idle_rounds:
                break
        return max(prev_count, 0)

    def _get_entry_frame(self, page: Page, timeout_ms: int = 3000) -> Optional[Frame]:
        waited = 0
        step = 300
        while waited <= timeout_ms:
            frame = page.frame(name=ENTRY_IFRAME_NAME)
            if frame is not None:
                return frame
            page.wait_for_timeout(step)
            waited += step
        return None

    def _extract_detail(
        self, page: Page, list_frame: Frame, index: int, name_hint: str
    ) -> Optional[PlaceItem]:
        last_error: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                li_links = list_frame.query_selector_all(LIST_ITEM_LINK_SELECTOR)
                li_links[index].click()

                entry_frame = self._get_entry_frame(page)
                if entry_frame is None:
                    raise PlaywrightTimeoutError("entryIframe을 찾지 못했습니다.")

                entry_frame.wait_for_selector("body", timeout=8000)
                entry_frame.wait_for_timeout(800)
                text = entry_frame.evaluate("() => document.body.innerText")

                if CAPTCHA_MARKER in text:
                    # 캡차는 즉시 재시도하면 차단이 심해지는 경향이 있어 재시도하지 않는다.
                    raise CaptchaDetected("보안 확인(캡차) 화면이 감지되었습니다.")

                name = _extract_place_name(text) or name_hint
                category = addr_parser.parse_category(text, name)
                rating = addr_parser.parse_rating(text)
                review_count = addr_parser.parse_review_count(text)
                address = addr_parser.parse_address(text)
                business_status = addr_parser.parse_business_status(text)
                guide_text = addr_parser.extract_after_label(text, "찾아가는길") or ""
                gu, dong = addr_parser.parse_dong(address, guide_text)
                neighborhood = addr_parser.format_neighborhood(gu, dong)
                is_recommended = rating is not None and rating >= self.min_rating

                if rating is None:
                    logger.info("[%s] 별점 정보 없음 (None으로 처리)", name)
                if review_count == 0:
                    logger.info("[%s] 리뷰 수 정보 없음 (0으로 처리)", name)

                return PlaceItem(
                    neighborhood=neighborhood,
                    name=name,
                    category=category,
                    rating=rating,
                    review_count=review_count,
                    address=address,
                    business_status=business_status,
                    url=entry_frame.url,
                    is_recommended=is_recommended,
                )
            except PlaywrightError as exc:
                last_error = exc
                if attempt < self.max_retries:
                    logger.warning(
                        "[%s] 재시도 가능한 오류 발생 (%d/%d): %s",
                        name_hint,
                        attempt + 1,
                        self.max_retries,
                        exc,
                    )
                    page.wait_for_timeout(1500)
                    continue
                raise

        if last_error:
            raise last_error
        return None


def _extract_place_name(text: str) -> Optional[str]:
    """상세페이지 텍스트에서 "이전 페이지" 다음 줄을 가게명으로 추출한다."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.strip() == "이전 페이지":
            for j in range(i + 1, len(lines)):
                candidate = lines[j].strip()
                if candidate:
                    return candidate
    return None
