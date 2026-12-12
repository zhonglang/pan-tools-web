"""One-shot: backup library_items.xunlei_url, then replace from data/shares-*.xlsx.

Matching rule: leading digits in Excel「名称」 ↔ library_items.prefix (numeric).
"""

from __future__ import annotations

import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import openpyxl
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
EXCEL_FILES = ["shares-924.xlsx", "shares-925.xlsx"]


def _prefix_key(name: str) -> int | None:
    matched = re.match(r"^(\d{1,16})\b", str(name).strip())
    if not matched:
        return None
    return int(matched.group(1))


def load_excel_links() -> tuple[dict[int, str], list[str]]:
    mapping: dict[int, str] = {}
    notes: list[str] = []
    for filename in EXCEL_FILES:
        path = DATA_DIR / filename
        if not path.exists():
            raise FileNotFoundError(f"缺少 Excel：{path}")
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        sheet = workbook.active
        for index, row in enumerate(sheet.iter_rows(values_only=True)):
            if index == 0:
                continue
            values = list(row) + [None, None, None]
            name, url, _password = values[0], values[1], values[2]
            key = _prefix_key(str(name or ""))
            link = str(url or "").strip()
            if key is None or not link:
                notes.append(f"跳过 {filename} 行{index + 1}: {name!r}")
                continue
            if key in mapping:
                notes.append(f"重复序号 {key}: 以 {filename} 覆盖")
            mapping[key] = link
        workbook.close()
    return mapping, notes


def main() -> int:
    sys.path.insert(0, str(ROOT))
    from app.core.config import get_settings

    excel_links, notes = load_excel_links()
    engine = create_engine(get_settings().database_url)
    now = datetime.now(timezone.utc)

    with engine.begin() as conn:
        # Ensure column exists (alembic should have run; keep script resilient).
        exists = conn.execute(
            text(
                """
                select 1 from information_schema.columns
                where table_name='library_items' and column_name='xunlei_url_backup'
                """
            )
        ).scalar()
        if not exists:
            raise RuntimeError("缺少 xunlei_url_backup 列，请先 alembic upgrade head")

        rows = conn.execute(
            text(
                """
                select id, prefix, name, xunlei_url, xunlei_url_backup
                from library_items
                order by id
                """
            )
        ).mappings().all()

        backed_up = 0
        updated = 0
        unmatched_db: list[str] = []
        for row in rows:
            prefix = str(row["prefix"] or "").strip()
            if not prefix.isdigit():
                unmatched_db.append(f"{row['id']}:{prefix}:{row['name']}")
                continue
            key = int(prefix)
            old_url = row["xunlei_url"] or ""
            backup = row["xunlei_url_backup"] or ""
            # Only fill backup once so re-runs keep the original old-drive URL.
            if not backup and old_url:
                conn.execute(
                    text(
                        """
                        update library_items
                        set xunlei_url_backup = :backup, updated_at = :now
                        where id = :id
                        """
                    ),
                    {"backup": old_url, "now": now, "id": row["id"]},
                )
                backed_up += 1
            new_url = excel_links.get(key)
            if not new_url:
                unmatched_db.append(f"{prefix}:{row['name']}")
                continue
            if new_url != old_url:
                conn.execute(
                    text(
                        """
                        update library_items
                        set xunlei_url = :url, updated_at = :now
                        where id = :id
                        """
                    ),
                    {"url": new_url, "now": now, "id": row["id"]},
                )
                updated += 1

        matched_keys = {
            int(str(row["prefix"]))
            for row in rows
            if str(row["prefix"] or "").isdigit() and int(str(row["prefix"])) in excel_links
        }
        only_excel = sorted(set(excel_links) - matched_keys)

    print(f"Excel 可解析链接: {len(excel_links)}")
    print(f"已备份到 xunlei_url_backup: {backed_up}")
    print(f"已更新 xunlei_url: {updated}")
    print(f"库中未匹配 Excel: {len(unmatched_db)} -> {unmatched_db}")
    print(f"Excel 未匹配库: {len(only_excel)} -> {only_excel}")
    for note in notes:
        print(f"注意: {note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
