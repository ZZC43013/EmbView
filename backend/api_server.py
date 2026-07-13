from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import sys
import os
import tempfile
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extractors.pdf_parser import parse_pdf
from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

parsed_docs = {}
extractor = PdfToSvdJsonExtractor()

UPLOAD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'uploads')
os.makedirs(UPLOAD_DIR, exist_ok=True)

def load_pdf(pdf_path):
    if pdf_path in parsed_docs:
        return parsed_docs[pdf_path]
    doc = parse_pdf(pdf_path)
    parsed_docs[pdf_path] = doc
    return doc

class SearchRequest(BaseModel):
    pdf_path: str
    query: str = ""

class ChapterRequest(BaseModel):
    pdf_path: str
    page_start: int = 1
    page_end: int = 1

class PDFRequest(BaseModel):
    pdf_path: str

@app.post("/api/search_pdf")
def search_pdf(req: SearchRequest):
    if not req.pdf_path or not req.query:
        raise HTTPException(status_code=400, detail="缺少参数")
    
    try:
        doc = load_pdf(req.pdf_path)
        chapters = doc.get_flat_chapters()
        
        results = []
        for chapter in chapters:
            title_lower = chapter.title.lower()
            query_lower = req.query.lower()
            
            if query_lower in title_lower:
                score = len(query_lower) / len(title_lower) * 100
                parent_title = chapter.parent.title if chapter.parent else ""
                
                results.append({
                    'title': chapter.title,
                    'level': chapter.level,
                    'page_start': chapter.page_start + 1,
                    'page_end': chapter.page_end + 1,
                    'parent_title': parent_title,
                    'score': score
                })
        
        results.sort(key=lambda x: (-x['score'], x['level'], x['page_start']))
        
        return {
            'results': results[:10],
            'total': len(results),
            'pdf_title': doc.title
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/get_chapters")
def get_chapters(req: PDFRequest):
    if not req.pdf_path:
        raise HTTPException(status_code=400, detail="缺少参数")
    
    try:
        doc = load_pdf(req.pdf_path)
        chapters = doc.get_flat_chapters()
        
        result = []
        for chapter in chapters:
            result.append({
                'title': chapter.title,
                'level': chapter.level,
                'page_start': chapter.page_start + 1,
                'page_end': chapter.page_end + 1
            })
        
        return {
            'chapters': result,
            'total_pages': doc.total_pages,
            'pdf_title': doc.title
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/get_chapter_content")
def get_chapter_content(req: ChapterRequest):
    if not req.pdf_path:
        raise HTTPException(status_code=400, detail="缺少参数")
    
    try:
        doc = load_pdf(req.pdf_path)
        start_idx = req.page_start - 1
        end_idx = req.page_end - 1
        
        text_blocks = []
        for page_num in range(start_idx, min(end_idx + 1, doc.total_pages)):
            for block in doc.get_blocks_by_page(page_num):
                text_blocks.append({
                    'text': block.text,
                    'page': page_num + 1,
                    'font_size': block.font_size,
                    'is_bold': block.is_bold
                })
        
        tables = []
        for page_num in range(start_idx, min(end_idx + 1, doc.total_pages)):
            for tbl in doc.get_tables_by_page(page_num):
                tables.append({
                    'page': page_num + 1,
                    'rows': tbl.rows,
                    'cols': tbl.cols,
                    'markdown': tbl.to_markdown()
                })
        
        return {
            'text_blocks': text_blocks[:200],
            'tables': tables[:10],
            'total_blocks': len(text_blocks)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='0.0.0.0', port=5000)


@app.post("/api/upload_pdf")
async def upload_pdf(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith('.pdf'):
        raise HTTPException(status_code=400, detail="请上传PDF文件")

    try:
        file_id = str(uuid.uuid4())[:8]
        filename = f"{file_id}_{file.filename}"
        filepath = os.path.join(UPLOAD_DIR, filename)

        content = await file.read()
        with open(filepath, 'wb') as f:
            f.write(content)

        doc = load_pdf(filepath)

        return {
            'file_id': file_id,
            'filename': file.filename,
            'filepath': filepath,
            'pdf_title': doc.title,
            'total_pages': doc.total_pages,
            'chapter_count': len(doc.get_flat_chapters()),
            'message': 'PDF上传解析成功'
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"PDF解析失败: {str(e)}")


@app.post("/api/parse_svd")
def parse_svd(req: PDFRequest):
    if not req.pdf_path:
        raise HTTPException(status_code=400, detail="缺少PDF路径")

    try:
        if not os.path.exists(req.pdf_path):
            raise HTTPException(status_code=404, detail="PDF文件不存在")

        svd_doc = extractor.extract_from_pdf(req.pdf_path)

        return {
            'svd_json': svd_doc.to_dict(),
            'peripheral_count': len(svd_doc.peripherals),
            'register_count': sum(len(p.registers) for p in svd_doc.peripherals),
            'device_name': svd_doc.device.name,
            'message': '解析完成'
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"解析失败: {str(e)}")
