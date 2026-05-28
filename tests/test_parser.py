import sys
import logging
sys.path.insert(0, '/app')

logging.basicConfig(level=logging.INFO)

from src.ingestion.pdf_parser import YearbookParser

# actual filename
PDF_PATH = "/app/data/raw/yearbooks/GIC_Yearbook_2022-23.pdf"

parser = YearbookParser(chunk_size=512, chunk_overlap=64)
chunks = parser.parse_pdf(PDF_PATH)

print(f"\nTotal chunks: {len(chunks)}")
print(f"\nContent type breakdown:")
from collections import Counter
types = Counter(c.content_type for c in chunks)
for t, count in types.items():
    print(f"  {t}: {count}")

print(f"\nSections detected:")
sections = Counter(c.section for c in chunks if c.section)
for s, count in sections.most_common(10):
    print(f"  {s}: {count}")

print(f"\n--- Sample narrative chunk ---")
narrative = next(c for c in chunks if c.content_type == "narrative")
print(f"Page: {narrative.page_num} | Section: {narrative.section}")
print(f"Text: {narrative.text[:400]}")

print(f"\n--- Sample table chunk ---")
table_chunks = [c for c in chunks if c.content_type == "table"]
if table_chunks:
    tc = table_chunks[0]
    print(f"Page: {tc.page_num}")
    print(f"Text: {tc.text[:400]}")
else:
    print("No table chunks found — check your PDF")
