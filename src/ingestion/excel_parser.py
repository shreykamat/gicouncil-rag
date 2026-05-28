import re
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)

MONTH_MAP = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}

# Rows to skip when iterating insurer data
_SKIP_LABELS = {
    "previous year", "general insurers", "stand-alone health insurers",
    "specialised insurers", "general insurers sub total",
    "stand-alone health sub total", "specialised sub total",
    "industry total", "previous year sub total", "% growth",
    "% market share", "previous year market share",
}

# Columns in the Segmentwise Report sheet (col index → segment name)
SEGMENT_COLS = {
    1:  "Fire",
    2:  "Marine Total",
    3:  "Marine Cargo",
    4:  "Marine Hull",
    5:  "Engineering",
    6:  "Motor Total",
    7:  "Motor OD",
    8:  "Motor TP",
    9:  "Health",
    10: "Aviation",
    11: "Liability",
    12: "Personal Accident",
    13: "All Other Misc",
    14: "Grand Total",
    15: "Growth Pct",
    16: "Market Pct",
}

INSURER_TYPE_LABELS = {
    "general insurers": "General",
    "stand-alone health insurers": "Standalone Health",
    "specialised insurers": "Specialised",
}


@dataclass
class PremiumRecord:
    year: int
    month: int
    fiscal_year: str       # e.g. "2025-26"
    insurer: str
    insurer_type: str      # General / Standalone Health / Specialised
    segment: str
    gross_premium_crore: Optional[float]
    growth_pct: Optional[float]
    market_pct: Optional[float]


class MonthlyReportParser:
    """
    Parses GI Council monthly Excel reports into structured PremiumRecord rows.

    One file → one month of data.
    Uses the 'Segmentwise Report' sheet which has all segments in a single view.
    """

    def parse(self, file_path: str) -> list[PremiumRecord]:
        path = Path(file_path)
        month, year = self._parse_date_from_filename(path.name)
        logger.info(f"Parsing {path.name}  →  month={month}, year={year}")

        xl = pd.ExcelFile(file_path)
        if "Segmentwise Report" not in xl.sheet_names:
            logger.warning(f"'Segmentwise Report' sheet not found in {path.name}")
            return []

        df = xl.parse("Segmentwise Report", header=None)
        fiscal_year = self._extract_fiscal_year(df)

        records = self._extract_records(df, month, year, fiscal_year)
        logger.info(f"  Extracted {len(records)} premium records")
        return records

    # ------------------------------------------------------------------
    # Parsing helpers
    # ------------------------------------------------------------------

    def _parse_date_from_filename(self, filename: str) -> tuple[int, int]:
        """'segment_january_2026.xlsx' → (1, 2026)"""
        lower = filename.lower()
        year_match = re.search(r"(\d{4})", lower)
        year = int(year_match.group(1)) if year_match else 0

        month = 0
        for name, num in MONTH_MAP.items():
            if name in lower:
                month = num
                break

        return month, year

    def _extract_fiscal_year(self, df: pd.DataFrame) -> str:
        """Extract '2025-26' from the title row."""
        title = str(df.iloc[0, 0])
        match = re.search(r"FY\s*(\d{4}-\d{2})", title, re.IGNORECASE)
        return match.group(1) if match else ""

    def _extract_records(
        self, df: pd.DataFrame, month: int, year: int, fiscal_year: str
    ) -> list[PremiumRecord]:
        records = []
        current_insurer_type = "General"

        # Data rows start at index 3 (0=title, 1=headers, 2=first group header)
        for idx in range(2, len(df)):
            raw_label = str(df.iloc[idx, 0]).strip()
            label_lower = raw_label.lower()

            # Detect insurer-type group header
            if label_lower in INSURER_TYPE_LABELS:
                current_insurer_type = INSURER_TYPE_LABELS[label_lower]
                continue

            # Skip non-data rows
            if label_lower in _SKIP_LABELS or not raw_label or raw_label == "nan":
                continue

            # "Previous Year" rows — skip
            if "previous year" in label_lower:
                continue

            row = df.iloc[idx]
            insurer = raw_label

            growth_pct = self._safe_float(row.iloc[15] if len(row) > 15 else None)
            market_pct = self._safe_float(row.iloc[16] if len(row) > 16 else None)

            for col_idx, segment in SEGMENT_COLS.items():
                if segment in ("Growth Pct", "Market Pct"):
                    continue
                value = self._safe_float(row.iloc[col_idx] if len(row) > col_idx else None)
                records.append(
                    PremiumRecord(
                        year=year,
                        month=month,
                        fiscal_year=fiscal_year,
                        insurer=insurer,
                        insurer_type=current_insurer_type,
                        segment=segment,
                        gross_premium_crore=value,
                        growth_pct=growth_pct,
                        market_pct=market_pct,
                    )
                )

        return records

    @staticmethod
    def _safe_float(val) -> Optional[float]:
        if val is None:
            return None
        try:
            f = float(val)
            return None if pd.isna(f) else f
        except (ValueError, TypeError):
            return None
