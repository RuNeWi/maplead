from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import sys
from contextlib import asynccontextmanager
from typing import AsyncGenerator

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.models import BusinessCategory, ScrapeRequest, ScrapeResult
from app.scraper import get_scraper, shutdown_scraper

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

POPULAR_CITIES = [
    "Москва", "Санкт-Петербург", "Новосибирск", "Екатеринбург", "Казань",
    "Нижний Новгород", "Челябинск", "Самара", "Омск", "Ростов-на-Дону",
    "Уфа", "Красноярск", "Воронеж", "Пермь", "Волгоград", "Краснодар",
    "Саратов", "Тюмень", "Тольятти", "Ижевск", "Барнаул", "Ульяновск",
    "Иркутск", "Хабаровск", "Ярославль", "Владивосток", "Махачкала",
    "Томск", "Оренбург", "Кемерово", "Рязань", "Астрахань", "Пенза",
    "Липецк", "Киров", "Чебоксары", "Тула", "Калининград", "Сочи",
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await shutdown_scraper()


app = FastAPI(
    title="Yandex Maps Parser",
    description="Парсер компаний без сайта с Яндекс.Карт",
    version="1.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/")
async def index():
    return FileResponse("app/static/index.html")


@app.get("/api/cities")
async def get_cities():
    return {"cities": POPULAR_CITIES}


@app.get("/api/categories")
async def get_categories():
    return {
        "categories": [
            {"id": c.value, "name": _category_label(c)}
            for c in BusinessCategory
        ]
    }


def _category_label(cat: BusinessCategory) -> str:
    labels = {
        BusinessCategory.ALL: "Все категории",
        BusinessCategory.BEAUTY: "Красота и салоны",
        BusinessCategory.RESTAURANT: "Кафе и рестораны",
        BusinessCategory.MEDICAL: "Медицина",
        BusinessCategory.AUTO: "Авто",
        BusinessCategory.FITNESS: "Фитнес",
        BusinessCategory.RETAIL: "Магазины",
        BusinessCategory.SERVICES: "Услуги",
        BusinessCategory.HOTEL: "Отели",
        BusinessCategory.EDUCATION: "Образование",
    }
    return labels.get(cat, cat.value)


@app.post("/api/scrape", response_model=ScrapeResult)
async def scrape_companies(request: ScrapeRequest):
    try:
        scraper = await get_scraper()
        companies = await scraper.scrape(request)
        return ScrapeResult(
            success=True,
            message=f"Найдено {len(companies)} компаний",
            total_found=len(companies),
            companies=companies,
            city=request.city,
            filters_applied=request.model_dump(),
        )
    except Exception as e:
        logger.exception("scrape failed")
        raise HTTPException(status_code=500, detail=str(e))


@app.websocket("/ws/scrape")
async def ws_scrape(websocket: WebSocket):
    await websocket.accept()
    try:
        raw = await websocket.receive_text()
        request = ScrapeRequest.model_validate_json(raw)
        scraper = await get_scraper()

        async def on_progress(data: dict):
            await websocket.send_json(data)

        companies = await scraper.scrape(request, on_progress=on_progress)
        await websocket.send_json({
            "status": "complete",
            "message": f"Найдено {len(companies)} компаний",
            "companies_found": len(companies),
            "companies": [c.model_dump() for c in companies],
        })
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.exception("ws scrape error")
        try:
            await websocket.send_json({"status": "error", "message": str(e)})
        except Exception:
            pass


@app.post("/api/export/json")
async def export_json(companies: list[dict]):
    content = json.dumps(companies, ensure_ascii=False, indent=2)
    return StreamingResponse(
        io.BytesIO(content.encode("utf-8")),
        media_type="application/json",
        headers={"Content-Disposition": "attachment; filename=companies.json"},
    )


@app.post("/api/export/csv")
async def export_csv(companies: list[dict]):
    if not companies:
        raise HTTPException(status_code=400, detail="Нет данных для экспорта")

    output = io.StringIO()
    fields = [
        "name", "city", "address", "phone", "phones", "categories",
        "rating", "reviews_count", "working_hours", "website",
        "social_links", "needs_website_score", "main_photo", "yandex_url",
        "description",
    ]
    writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for c in companies:
        row = dict(c)
        row["phones"] = "; ".join(row.get("phones") or [])
        row["categories"] = "; ".join(row.get("categories") or [])
        row["social_links"] = "; ".join(row.get("social_links") or [])
        writer.writerow(row)

    return StreamingResponse(
        io.BytesIO(output.getvalue().encode("utf-8-sig")),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=companies.csv"},
    )
