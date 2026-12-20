"""Additive discovery cache and transactional selected-job import."""
import threading
import time
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import JSON, Float, Integer, String, delete, select, text
from sqlalchemy.orm import Mapped, mapped_column

from tailor.db import Base, JobRow
from tailor.jobs import new_batch

from .client import FeedClient


class FeedState(Base):
    __tablename__ = 'discovery_state'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    manifest: Mapped[dict] = mapped_column(JSON, default=dict)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    checked: Mapped[float] = mapped_column(Float, default=0)
    attempted: Mapped[float] = mapped_column(Float, default=0)
    retry_at: Mapped[float] = mapped_column(Float, default=0)
    error: Mapped[str] = mapped_column(String(300), default='')


class CachedListing(Base):
    __tablename__ = 'discovery_listings'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    data: Mapped[dict] = mapped_column(JSON)


class ListingJob(Base):
    __tablename__ = 'discovery_job_map'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)


def canonical(url):
    p = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(p.query) if not k.lower().startswith('utm_')]
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip('/'), urlencode(sorted(query)), ''))


class Discovery:
    def __init__(self, db, client=None):
        self.db = db
        self.client = client or FeedClient()
        self.lock = threading.Lock()
        self.worker = None

    def status(self):
        with self.db.session() as session:
            state = session.get(FeedState, 1)
            if state is None:
                return {'availability': 'unavailable', 'snapshot_id': None, 'generated_at': None,
                        'last_refreshed_at': None, 'cache_age_seconds': None, 'stale': True,
                        'refreshing': self.lock.locked(), 'error': None, 'sources': []}
            age = time.time() - state.checked if state.checked else None
            return {'availability': 'available' if state.manifest else 'unavailable',
                    'snapshot_id': state.manifest.get('snapshot_id'),
                    'generated_at': state.manifest.get('generated_at'), 'last_refreshed_at': state.checked or None,
                    'cache_age_seconds': age, 'stale': age is None or age >= 900 or (bool(state.manifest) and
                     time.time() - datetime.fromisoformat(state.manifest['generated_at']).timestamp() >= 10800),
                    'refreshing': self.lock.locked(), 'retry_at': state.retry_at or None,
                    'error': state.error or None, 'sources': state.sources}

    def start_refresh(self, force=False):
        if not self.lock.acquire(blocking=False):
            return False
        with self.db.session() as session:
            state = session.get(FeedState, 1)
            if state and (state.retry_at > time.time() or (not force and time.time() - state.attempted < 900)):
                self.lock.release()
                return False
        self.worker = threading.Thread(target=self._refresh, daemon=True, name='discovery-refresh')
        self.worker.start()
        return True

    def refresh(self):
        """Synchronous entry point for tests/CLI integrations; no LLM."""
        with self.lock:
            self._update()

    def _refresh(self):
        try:
            self._update()
        finally:
            self.lock.release()

    def _update(self):
        try:
            manifest, sources, listings = self.client.load()
            with self.db.session() as session:
                state = session.get(FeedState, 1) or FeedState(id=1)
                session.execute(delete(CachedListing))
                session.add_all(CachedListing(id=key, data=value) for key, value in listings.items())
                state.manifest, state.sources = manifest, sources['sources']
                state.checked = state.attempted = time.time()
                state.error = ''
                state.retry_at = 0
                session.add(state)
                session.commit()
        except Exception:
            # HTTP exception strings can contain signed download URLs. Never
            # persist those strings or tokens in status responses/logs.
            with self.db.session() as session:
                state = session.get(FeedState, 1) or FeedState(id=1)
                state.attempted = time.time()
                state.retry_at = getattr(self.client, 'retry_at', 0)
                state.error = 'Feed refresh failed. Check credentials, release availability, and feed integrity.'
                session.add(state)
                session.commit()

    def browse(self, *, q='', category='', career_level='', work_model='', source='', sponsorship='',
               posted_after='', page=1, page_size=25):
        with self.db.session() as session:
            rows = list(session.scalars(select(CachedListing)))
            cached_urls = {row.id: canonical(row.data['posting_url']) for row in rows}
            maps = {}
            for mapping in session.scalars(select(ListingJob)):
                job = session.get(JobRow, mapping.job_id)
                if job and canonical(job.url) == cached_urls.get(mapping.id):
                    maps[mapping.id] = job.id
            results = []
            for row in rows:
                j = row.data
                haystack = ' '.join([j['title'], j['company'] or '', *j['locations']]).casefold()
                if q.casefold() not in haystack or category and category not in j['categories']:
                    continue
                if any(value and j[key] != value for key, value in (
                    ('career_level', career_level), ('work_model', work_model))):
                    continue
                if (source and source not in j['source_ids']
                        or sponsorship and j['sponsorship']['status'] != sponsorship):
                    continue
                if posted_after and (not j['source_posted_date'] or j['source_posted_date'] < posted_after):
                    continue
                results.append({**j, 'job_id': maps.get(j['id'])})
            results.sort(key=lambda j: (j['first_seen_at'], j['id']), reverse=True)
        return {'jobs': results[(page-1)*page_size:page*page_size], 'total': len(results),
                'page': page, 'page_size': page_size, **self.status()}

    def import_jobs(self, ids):
        created, existing, rejected = [], [], []
        with self.db.session() as session:
            session.execute(text('BEGIN IMMEDIATE'))
            jobs = {canonical(j.url): j for j in session.scalars(select(JobRow)) if j.url}
            batch = new_batch()
            for identity in ids:
                cached = session.get(CachedListing, identity)
                if cached is None:
                    rejected.append({'listing_id': identity, 'reason': 'Listing is not in the cached feed.'})
                    continue
                mapping = session.get(ListingJob, identity)
                job = session.get(JobRow, mapping.job_id) if mapping else None
                data = cached.data
                if job and canonical(job.url) != canonical(data['posting_url']):
                    job = None  # SQLite can reuse a deleted job's integer primary key.
                job = job or jobs.get(canonical(data['posting_url']))
                if job is not None:
                    existing.append({'listing_id': identity, 'job_id': job.id})
                else:
                    job = JobRow(url=data['posting_url'], company=(data['company'] or '')[:120],
                                 title=data['title'][:120], location=', '.join(data['locations'])[:120],
                                 batch=batch, source='jobright_feed', status='queued', stage='Waiting',
                                 tailor_after=False)
                    session.add(job)
                    session.flush()
                    jobs[canonical(job.url)] = job
                    created.append({'listing_id': identity, 'job_id': job.id})
                if mapping:
                    mapping.job_id = job.id
                else:
                    session.add(ListingJob(id=identity, job_id=job.id))
            session.commit()
        return {'created': created, 'existing': existing, 'rejected': rejected}
