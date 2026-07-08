"""네이버 지도 맛집 크롤러 CLI 진입점.

예시:
    uv run main.py --city "부산" --min-rating 4.0 --headless
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from crawler import NaverMapCrawler
from exporter import export_to_csv

FAILED_LOG_PATH = Path("failed_items.log")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="네이버 지도 맛집 크롤러")
    parser.add_argument("--city", required=True, help='검색할 도시명 (예: "부산", "광주")')
    parser.add_argument(
        "--min-rating",
        type=float,
        default=4.0,
        help="이 값 이상의 별점을 '맛집(is_recommended)'으로 분류합니다. 기본값 4.0",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="브라우저 창 없이 실행합니다. 지정하지 않으면 브라우저 창이 보이는 상태로 실행됩니다.",
    )
    parser.add_argument(
        "--output-dir",
        default=".",
        help="CSV를 저장할 디렉터리. 기본값은 현재 디렉터리",
    )
    return parser.parse_args()


def setup_logging() -> None:
    # Windows 콘솔의 기본 코드페이지(cp949 등)에서 한글 로그가 깨지는 것을 방지
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )


def write_failed_log(failed: list[str]) -> None:
    if not failed:
        return
    with FAILED_LOG_PATH.open("a", encoding="utf-8") as fh:
        for line in failed:
            fh.write(line + "\n")
    logging.getLogger(__name__).warning(
        "실패 항목 %d건을 %s 에 기록했습니다.", len(failed), FAILED_LOG_PATH
    )


def main() -> None:
    setup_logging()
    logger = logging.getLogger(__name__)
    args = parse_args()

    logger.info("'%s' 맛집 검색을 시작합니다. (min_rating=%s, headless=%s)", args.city, args.min_rating, args.headless)

    with NaverMapCrawler(headless=args.headless, min_rating=args.min_rating) as crawler:
        items, failed = crawler.crawl(args.city)

    if not items:
        logger.error("수집된 가게 정보가 없습니다. 도시명이나 네이버 지도 검색 결과를 확인해주세요.")
        write_failed_log(failed)
        return

    out_path = export_to_csv(items, args.city, output_dir=args.output_dir)
    write_failed_log(failed)

    logger.info(
        "완료: 총 %d개 가게 정보를 %s 에 저장했습니다. (실패 %d건)",
        len(items),
        out_path,
        len(failed),
    )


if __name__ == "__main__":
    main()
