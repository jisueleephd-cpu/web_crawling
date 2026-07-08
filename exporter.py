"""수집된 맛집 정보를 CSV 파일로 저장하는 모듈."""

from __future__ import annotations

import datetime
import logging
from pathlib import Path

import pandas as pd

from crawler import PlaceItem

logger = logging.getLogger(__name__)

COLUMNS = [
    "동네",
    "가게명",
    "카테고리",
    "별점",
    "리뷰수",
    "주소",
    "영업상태",
    "URL",
    "is_recommended",
]


def export_to_csv(items: list[PlaceItem], city: str, output_dir: str | Path = ".") -> Path:
    """PlaceItem 목록을 동네 단위로 그룹핑/정렬해 CSV로 저장한다.

    파일명: {도시명}_맛집_{YYYYMMDD}.csv
    """
    rows = [
        {
            "동네": item.neighborhood,
            "가게명": item.name,
            "카테고리": item.category,
            "별점": item.rating if item.rating is not None else None,
            "리뷰수": item.review_count,
            "주소": item.address,
            "영업상태": item.business_status,
            "URL": item.url,
            "is_recommended": item.is_recommended,
        }
        for item in items
    ]

    df = pd.DataFrame(rows, columns=COLUMNS)
    df = df.sort_values(by=["동네", "가게명"], kind="stable").reset_index(drop=True)

    today = datetime.date.today().strftime("%Y%m%d")
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{city}_맛집_{today}.csv"

    # Excel에서 한글이 깨지지 않도록 BOM이 포함된 utf-8-sig로 저장한다.
    df.to_csv(out_path, index=False, encoding="utf-8-sig")
    logger.info("CSV 저장 완료: %s (%d행)", out_path, len(df))
    return out_path
