#!/usr/bin/env python3
"""Automatically discover MHLW medical-device insurance notice PDFs and parse them."""

import re
import json
import pathlib
import hashlib
import datetime
import unicodedata
import urllib.request
from urllib.parse import urljoin, urlparse
from html.parser import HTMLParser

import pdfplumber

SOURCE_PAGE = (
    "https://www.mhlw.go.jp/stf/seisakunitsuite/"
    "bunya/0000188411_00074.html"
)

PDF_DIR = pathlib.Path("data/source_pdfs")
OUT = pathlib.Path("data")

TERMS = [
    "内視鏡", "消化器", "胆道", "胆管", "膵", "胃", "食道",
    "大腸", "十二指腸", "ERCP", "EUS", "ESD", "EMR", "EST",
    "ステント", "ドレナージ", "消化管", "生検", "止血", "結石",
    "乳頭", "ガイドワイヤ", "スネア", "バルーン", "砕石",
    "瘻孔", "経鼻", "PEG", "PTBD", "PTGBD"
]

ALIASES = {
    "approval_number": ["承認番号又は認証番号", "承認番号", "認証番号"],
    "sales_name": ["販売名"],
    "product_name": ["製品名", "製品(販売)名", "製品（販売）名"],
    "product_code": ["製品コード", "JANコード"],
    "applicant": ["保険適用希望者", "製造販売業者"],
    "function_category": [
        "特定診療報酬算定医療機器の区分", "機能区分"
    ],
    "insurance_category": ["決定区分", "保険適用区分"],
    "price": ["償還価格", "材料価格", "価格"]
}


def clean(x):
    return re.sub(
        r"\s+",
        " ",
        unicodedata.normalize("NFKC", str(x or ""))
    ).strip()


def norm(x):
    return re.sub(r"\s+", "", clean(x)).replace("―", "-")


def fetch(url):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 GI-Insurance-Database"
        }
    )
    with urllib.request.urlopen(req, timeout=40) as response:
        return response.read()


class NoticeTableParser(HTMLParser):
    """Collect PDF links and surrounding table-row text."""

    def __init__(self):
        super().__init__()
        self.in_row = False
        self.in_anchor = False
        self.row_text = []
        self.row_links = []
        self.anchor_href = None
        self.anchor_text = []
        self.rows = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)

        if tag.lower() == "tr":
            self.in_row = True
            self.row_text = []
            self.row_links = []

        elif tag.lower() == "a" and self.in_row:
            self.in_anchor = True
            self.anchor_href = attrs.get("href")
            self.anchor_text = []

    def handle_data(self, data):
        if self.in_row:
            self.row_text.append(data)

        if self.in_anchor:
            self.anchor_text.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self.in_anchor:
            if self.anchor_href:
                self.row_links.append({
                    "href": self.anchor_href,
                    "text": clean(" ".join(self.anchor_text))
                })

            self.in_anchor = False
            self.anchor_href = None

        elif tag.lower() == "tr" and self.in_row:
            self.rows.append({
                "text": clean(" ".join(self.row_text)),
                "links": self.row_links[:]
            })

            self.in_row = False


def discover_pdfs():
    print("Fetching MHLW official page...")

    html = fetch(SOURCE_PAGE).decode("utf-8", errors="replace")

    parser = NoticeTableParser()
    parser.feed(html)

    found = []

    for row in parser.rows:
        row_text = norm(row["text"])

        if "医療機器の保険適用について" not in row_text:
            continue

        for link in row["links"]:
            url = urljoin(SOURCE_PAGE, link["href"])

            if not urlparse(url).path.lower().endswith(".pdf"):
                continue

            found.append({
                "url": url,
                "title": row["text"]
            })

    # URL deduplication
    unique = {}
    for item in found:
        unique[item["url"]] = item

    result = list(unique.values())

    print(f"Discovered notice PDFs: {len(result)}")

    return result


def download_pdfs():
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)

    notices = discover_pdfs()

    manifest = {}
    errors = []

    for notice in notices:
        url = notice["url"]
        filename = pathlib.Path(urlparse(url).path).name

        if not filename:
            continue

        destination = PDF_DIR / filename

        try:
            if not destination.exists() or destination.stat().st_size == 0:
                print(f"Downloading: {filename}")

                data = fetch(url)

                if not data.startswith(b"%PDF"):
                    raise ValueError("Downloaded file is not a PDF")

                destination.write_bytes(data)

            manifest[filename] = {
                "title": notice["title"],
                "url": url
            }

        except Exception as error:
            errors.append({
                "url": url,
                "error": str(error)
            })

    (OUT / "source_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    (OUT / "download_errors.json").write_text(
        json.dumps(errors, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    pdfs = sorted(PDF_DIR.glob("*.pdf"))

    print(f"Local PDFs: {len(pdfs)}")
    print(f"Download errors: {len(errors)}")

    if len(pdfs) == 0:
        raise RuntimeError(
            "No PDFs downloaded. Check download_errors.json"
        )

    return manifest, pdfs


def find_headers(row):
    cells = [clean(x) for x in row]
    mapping = {}

    for field, aliases in ALIASES.items():
        for i, cell in enumerate(cells):
            if any(norm(alias) in norm(cell) for alias in aliases):
                mapping[field] = i
                break

    if "sales_name" not in mapping and "product_name" not in mapping:
        return None

    return mapping


def reiwa_date(text):
    match = re.search(
        r"令和\s*([元\d]+)\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日",
        text
    )

    if not match:
        return ""

    year = 1 if match.group(1) == "元" else int(match.group(1))

    return (
        f"{2018 + year:04d}-"
        f"{int(match.group(2)):02d}-"
        f"{int(match.group(3)):02d}"
    )


def parse_table(table, notice, pdfname, page, date):
    if not table:
        return []

    header_index = None
    mapping = None

    for i, row in enumerate(table[:8]):
        mapping = find_headers(row or [])

        if mapping:
            header_index = i
            break

    if mapping is None:
        return []

    results = []
    carry = {}

    for row in table[header_index + 1:]:
        cells = [clean(x) for x in (row or [])]

        if not any(cells):
            continue

        item = {
            key: cells[index] if index < len(cells) else ""
            for key, index in mapping.items()
        }

        for key in [
            "approval_number",
            "sales_name",
            "applicant",
            "function_category",
            "insurance_category"
        ]:
            if item.get(key):
                carry[key] = item[key]
            elif key in carry:
                item[key] = carry[key]

        if not (item.get("sales_name") or item.get("product_name")):
            continue

        item.update({
            "effective_date": date,
            "notice_title": notice.get("title", pdfname),
            "notice_url": notice.get("url", ""),
            "source_pdf": pdfname,
            "source_page": page,
            "raw_row": cells,
            "review_status": "needs_review"
        })

        blob = " ".join(
            item.get(key, "")
            for key in [
                "sales_name",
                "product_name",
                "applicant",
                "function_category"
            ]
        )

        item["gi_terms_matched"] = [
            term for term in TERMS if term.lower() in blob.lower()
        ]

        # Compatibility aliases for merge_candidates.py
        item.update({
            "product_name_candidate":
                item.get("product_name") or item.get("sales_name") or "",

            "manufacturer_candidate":
                item.get("applicant") or "",

            "effective_date_candidate":
                item.get("effective_date") or "",

            "insurance_category_candidate":
                item.get("insurance_category") or "",

            "price_yen_candidate":
                item.get("price"),

            "source_url":
                item.get("notice_url") or "",

            "collected_at":
                datetime.datetime.now(datetime.timezone.utc).isoformat(),

            "source_context":
                " | ".join(cells)
        })

        item["id"] = hashlib.sha256(
            (
                notice.get("url", "")
                + "|"
                + pdfname
                + "|"
                + str(page)
                + "|"
                + json.dumps(cells, ensure_ascii=False)
            ).encode()
        ).hexdigest()[:18]

        results.append(item)

    return results


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    manifest, pdfs = download_pdfs()

    rows = []
    errors = []

    for pdf in pdfs:
        notice = manifest.get(
            pdf.name,
            {"title": pdf.name, "url": ""}
        )

        print(f"Parsing: {pdf.name}")

        try:
            with pdfplumber.open(str(pdf)) as document:
                full_text = "\n".join(
                    page.extract_text() or ""
                    for page in document.pages
                )

                date = reiwa_date(full_text)

                for page_number, page in enumerate(document.pages, 1):
                    tables = page.extract_tables() or []

                    for table in tables:
                        rows.extend(
                            parse_table(
                                table,
                                notice,
                                pdf.name,
                                page_number,
                                date
                            )
                        )

        except Exception as error:
            errors.append({
                "pdf": pdf.name,
                "error": str(error)
            })

    gi_candidates = [
        row for row in rows
        if row.get("gi_terms_matched")
    ]

    metadata = {
        "generated_at":
            datetime.datetime.now(datetime.timezone.utc).isoformat(),

        "downloaded_pdf_count":
            len(pdfs),

        "parsed_rows":
            len(rows),

        "gi_candidates":
            len(gi_candidates),

        "note":
            "Automatically extracted data. Manual review required."
    }

    (OUT / "gi_insurance_candidates.json").write_text(
        json.dumps({
            "metadata": metadata,
            "records": gi_candidates
        }, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    (OUT / "all_extracted_rows.json").write_text(
        json.dumps({
            "metadata": metadata,
            "records": rows
        }, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    (OUT / "parser_errors.json").write_text(
        json.dumps(errors, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    print("=" * 50)
    print(f"PDFs downloaded : {len(pdfs)}")
    print(f"Extracted rows  : {len(rows)}")
    print(f"GI candidates   : {len(gi_candidates)}")
    print(f"Parse errors    : {len(errors)}")
    print("=" * 50)

    if len(rows) == 0:
        raise RuntimeError(
            "PDFs downloaded but zero rows extracted. "
            "Inspect parser_errors.json and PDF table structure."
        )


if __name__ == "__main__":
    main()
