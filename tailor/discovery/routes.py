"""Local API registration. Feed reads never access the LLM factory."""
from fastapi import HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from .service import Discovery


class Selection(BaseModel):
    listing_ids: list[str] = Field(min_length=1, max_length=100)

    @field_validator('listing_ids')
    @classmethod
    def unique(cls, ids):
        if len(ids) != len(set(ids)) or any(not identity for identity in ids):
            raise ValueError('Select 1–100 unique listing IDs.')
        return ids


def register(app, db, store):
    discovery = Discovery(db)
    app.state.discovery = discovery

    @app.get('/api/discovery/jobs')
    def browse(q: str = '', category: str = '', career_level: str = '', work_model: str = '', source: str = '',
               sponsorship: str = '', posted_after: str = '', page: int = Query(1, ge=1),
               page_size: int = Query(25, ge=1, le=100)):
        discovery.start_refresh()
        return discovery.browse(q=q, category=category, career_level=career_level, work_model=work_model,
                                source=source, sponsorship=sponsorship, posted_after=posted_after,
                                page=page, page_size=page_size)

    @app.get('/api/discovery/sources')
    def sources():
        return discovery.status()

    @app.post('/api/discovery/refresh', status_code=202)
    def refresh():
        return {'started': discovery.start_refresh(force=True), **discovery.status()}

    @app.post('/api/discovery/import')
    def import_selected(selection: Selection):
        if not store.has_master():
            raise HTTPException(400, 'Import your master resume before analyzing selected jobs.')
        result = discovery.import_jobs(selection.listing_ids)
        for item in result['created']:
            app.state.job_queue.submit(item['job_id'], 'analyze')
        return result
