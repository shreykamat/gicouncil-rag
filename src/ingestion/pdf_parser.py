
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import re
import logging
import pdfplumber

logger = logging.getLogger(__name__)

#Createa dataclass to hold the extracted data
@dataclass
class RawPage:
    '''Everything extracted from a single pdf page'''
    page_num: int
    text: str
    tables: list[list]
    char_count: int
    has_tables: bool
    source_file: str
    year: Optional[str] = None
    
@dataclass
class Chunk:
    '''A single unit of text ready for embedding'''
    text: str
    source_file: str
    page_num: int
    year: Optional[str]
    section: Optional[str]
    chunk_index: int
    content_type: str
    char_count: int = field(init=False)
    
    def __post_init__(self):
        self.char_count = len(self.text)
        

class YearbookParser:
    """
    Parses GI Council yearbook PDFs into structured chunks.
    
    Strategy:
    - Text-heavy pages  → RecursiveCharacterTextSplitter
    - Table pages       → convert table rows to structured text, then chunk
    - Mixed pages       → extract text and tables independently, chunk each
    """
    
    def __init__(self, chunk_size: int = 512, chunk_overlap: int = 64):
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
    
    def _parse_year_from_filename(self, filename: str) -> Optional[str]:
        """Eg: Extract '2022-23' from 'GIC_Yearbook_2022-23.pdf'"""
        match = re.search(r'(\d{4}-\d{2,4})', filename)
        return match.group(1) if match else None
    
    def _detect_section(self, text:str) -> Optional[str]:
        """
        Heuristic: look for section headings in the text.
        GI Council yearbooks use consistent heading patterns.
        """
        section_keywords = [
            "Motor Insurance", "Health Insurance", "Property Insurance",
            "Marine Insurance", "Crop Insurance", "Reinsurance",
            "Insurance Penetration", "Insurance Density",
            "Claims Data", "Underwriting Experience"
        ]
        
        text_upper = text.upper()
        for keyword in section_keywords:
            if keyword.upper() in text_upper:
                return keyword
        return None
    
    def _table_to_text(self, table: list[list]) -> str:
        """
        Convert a pdfplumber table (list of rows) into readable text.
        
        Why not just dump it as CSV? Because the LLM reads this as context.
        Natural language format retrieves better than raw CSV.
        
        Example output:
        'Row 1: Motor | HDFC Ergo | 2022 | 4521.3 crore
         Row 2: Health | Star Health | 2022 | 3201.8 crore'
        """
        
        if not table: 
            return ""
        
        rows = []
        #First row is usually the header
        headers = [str(cell or "").strip() for cell in table[0]]
        
        for row in table[1:]:
            cells = [str(cell or "").strip() for cell in row]
            # skip emplty rows
            if not any(cells):
                continue
            #Pair headers with cell values
            pairs = [f"{h}: {v}" for h, v in zip(headers, cells) if h or v]
            rows.append(" | ".join(pairs))
            
        return "\n".join(rows)
    
    def _split_text(self, text: str) -> list[str]:
        """
        Split text into chunks with overlap.
        
        Why RecursiveCharacterTextSplitter logic?
        It tries to split on paragraph breaks first (\n\n),
        then sentences, then words — preserving semantic units.
        We implement the core logic directly to avoid LangChain dependency
        in the parser (keeping imports minimal).
        """
        if len(text) <= self.chunk_size:
            return [text] if text.strip() else []
        
        chunks = []
        #Trying paragraph splits first
        paragraphs = text.split("\n\n")
        current = ""
        
        for para in paragraphs:
            para = para.strip()
            if not para:
                continue
            
            if len(current) + len(para) + 2 <= self.chunk_size:
                if current:
                    current = current + "\n\n" + para
                else:
                    current = para
            else:
                if current:
                    chunks.append(current.strip())
                    # Overlap: carry last sentence(s) into next chunk
                    sentences = current.split(". ")
                    overlap_text = ". ".join(sentences[-2:]) if len(sentences) > 1 else ""
                    current = (overlap_text + "\n\n" + para).strip()
                else:
                    # Single paragraph larger than chunk_size — split by sentences
                    sentences = para.split(". ")
                    for sent in sentences:
                        if len(current) + len(sent) <= self.chunk_size:
                            current = current + ". " + sent if current else sent
                        else:
                            if current:
                                chunks.append(current.strip())
                            current = sent
        if current.strip():
            chunks.append(current.strip())
            
        return chunks
    
    def parse_pdf(self, pdf_path: str) -> list[Chunk]:
        """
        Main entry point. Returns all chunks from a PDF.
        """
        path = Path(pdf_path)
        year = self._parse_year_from_filename(path.name)
        all_chunks = []
        chunk_index = 0
        
        logger.info(f"Parsing {path.name} (year={year})")
        
        with pdfplumber.open(pdf_path) as pdf:
            logger.info(f" Total pages: {len(pdf.pages)}")
            
            for page in pdf.pages:
                text = page.extract_text() or ""
                tables = page.extract_tables() or []
                section = self._detect_section(text)
                
                # Process narrative text
                if text.strip():
                    text_chunks = self._split_text(text)
                    
                    for chunk_text in text_chunks:
                        if len(chunk_text.strip()) < 50: #skip tiny fragements
                            continue
                        
                        content_type = "mixed" if tables else "narrative"
                        all_chunks.append(Chunk(
                            text = chunk_text.strip(),
                            source_file=path.name,
                            page_num=page.page_number,
                            year=year,
                            section=section,
                            chunk_index=chunk_index,
                            content_type=content_type,
                        ))
                        chunk_index += 1
                        
                
                # Process tables
                for table in tables:
                    table_text = self._table_to_text(table)
                    if len(table_text.strip()) < 30:
                        continue
                    
                    #Tables have their own chunks
                    table_chunks = self._split_text(table_text)
                    
                    for chunk_text in table_chunks:
                        all_chunks.append(Chunk(
                            text=chunk_text.strip(),
                            source_file=path.name,
                            page_num=page.page_number,
                            year=year,
                            section=section,
                            chunk_index=chunk_index,
                            content_type="table",
                        ))
                        chunk_index += 1
                        
        logger.info(f"  Extracted {len(all_chunks)} chunks")
        return all_chunks
                        
                
                
        
                    
        
        
        
        