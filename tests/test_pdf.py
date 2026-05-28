import pdfplumber

# Replace with your actual filename
with pdfplumber.open("/app/data/raw/yearbooks/GIC_Yearbook_2019-20.pdf") as pdf:
    print(f"Total pages: {len(pdf.pages)}")
    
    # Inspect first 5 pages
    for i, page in enumerate(pdf.pages[:5]):
        text = page.extract_text() or ""
        tables = page.extract_tables()
        print(f"\n--- Page {i+1} ---")
        print(f"Text chars: {len(text)}")
        print(f"Tables found: {len(tables)}")
        print(f"Text preview: {text[:200]}")