import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from tailor.db import Base, JobRow, SkillsDB
from tailor.discovery.client import FeedClient, FeedError
from tailor.discovery.models import Listing, Manifest
from tailor.discovery.service import Discovery
from tailor.fetch import Fetched
from tailor.jobs import JobsDB, Steps


def fixture(path):
    path.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    listing = dict(id='jobright:example', company='Synthetic Company', title='Example Engineer',
                   locations=['Example City'], work_model='remote', categories=['Engineering'], career_level='entry',
                   posting_url='https://jobright.ai/jobs/info/example?utm_source=test',
                   source_ids=['github-repo:1'], source_urls=['https://github.com/jobright-ai/example'],
                   source_posted_date=None, source_posted_raw=None, source_posted_precision='unknown',
                   source_posted_year_inferred=False, first_seen_at=now, last_seen_at=now, listed_in_source=True,
                   sponsorship=dict(status='unknown', evidence_text=None, source_url=None))
    source = dict(id='github-repo:1', repository='jobright-ai/example', url=listing['source_urls'][0],
                  classification='job_feed', health='healthy', last_checked_at=now, last_updated_at=now,
                  listing_count=1, error=None)
    assets = {}

    def write(name, payload, count):
        data = json.dumps(payload).encode()
        digest = hashlib.sha256(data).hexdigest()
        name = name.replace('HASH', digest)
        assets[name] = data
        (path / name).write_bytes(data)
        return dict(name=name, sha256=digest, bytes=len(data), count=count)

    manifest = dict(schema_version=1, snapshot_id='test-snapshot', generated_at=now, listing_count=1,
                    sources=write('v1-sources.json', dict(schema_version=1, snapshot_id='test-snapshot',
                                  generated_at=now, sources=[source]), 1),
                    recent=write('v1-recent.json', dict(schema_version=1, snapshot_id='test-snapshot',
                                 generated_at=now,
                                 window_start=(datetime.now(timezone.utc)-timedelta(days=7)).isoformat(),
                                 listing_ids=[listing['id']]), 1),
                    shards=[write('v1-jobs-000-HASH.json', dict(schema_version=1, listings=[listing]), 1)])
    write('v1-manifest.json', manifest, 1)
    return assets, listing, manifest


@pytest.fixture
def local(tmp_path, monkeypatch):
    assets, listing, manifest = fixture(tmp_path / 'feed')
    monkeypatch.setenv('FEED_MANIFEST_PATH', str(tmp_path / 'feed/v1-manifest.json'))
    monkeypatch.delenv('FEED_GITHUB_TOKEN', raising=False)
    return tmp_path, assets, listing, manifest


def test_fixture_and_contract(local):
    path, assets, listing, manifest = local
    m, sources, listings = FeedClient().load()
    assert m['listing_count'] == 1 and listings[listing['id']]['title'] == listing['title']
    assert sources['sources'][0]['id'] == 'github-repo:1'
    for model, payload in ((Manifest, manifest), (Listing, listing)):
        model.model_validate_json(json.dumps(payload))


def test_redirect_strips_token_and_asset_pagination(local, monkeypatch):
    _, assets, listing, _ = local
    monkeypatch.delenv('FEED_MANIFEST_PATH')
    monkeypatch.setenv('FEED_GITHUB_TOKEN', 'secret-test-token')
    names = list(assets)
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.host == 'download.example.com':
            assert 'authorization' not in request.headers
            return httpx.Response(200, content=assets[request.url.path[1:]])
        assert request.headers['authorization'] == 'Bearer secret-test-token'
        if '/tags/' in request.url.path:
            return httpx.Response(200, json={'id': 7})
        if request.url.path.endswith('/assets'):
            if request.url.params['page'] == '1':
                return httpx.Response(200, json=[{'name': f'ignored-{i}', 'id': 100+i} for i in range(100)])
            return httpx.Response(200, json=[{'name': name, 'id': i} for i, name in enumerate(names)])
        assert request.headers['accept'] == 'application/octet-stream'
        index = int(request.url.path.split('/')[-1])
        return httpx.Response(302, headers={'location': 'https://download.example.com/' + names[index]})

    client = FeedClient(httpx.Client(transport=httpx.MockTransport(handler)))
    assert listing['id'] in client.load()[2]
    assert len(calls) > 8


def test_url_override_never_uses_token(local, monkeypatch):
    _, assets, _, _ = local
    monkeypatch.delenv('FEED_MANIFEST_PATH')
    monkeypatch.setenv('FEED_MANIFEST_URL', 'https://fixtures.example.com/v1-manifest.json')
    monkeypatch.setenv('FEED_GITHUB_TOKEN', 'never-forward')

    def handler(request):
        assert 'authorization' not in request.headers
        return httpx.Response(200, content=assets[request.url.path[1:]])

    assert FeedClient(httpx.Client(transport=httpx.MockTransport(handler))).load()[0]['listing_count'] == 1


@pytest.mark.parametrize('status', [401, 403, 404, 429])
def test_release_errors(local, monkeypatch, status):
    monkeypatch.delenv('FEED_MANIFEST_PATH')
    monkeypatch.setenv('FEED_GITHUB_TOKEN', 'test')
    client = FeedClient(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status))))
    with pytest.raises(FeedError):
        client.load()


def test_missing_token(monkeypatch):
    for name in ('FEED_MANIFEST_PATH', 'FEED_MANIFEST_URL', 'FEED_GITHUB_TOKEN'):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(FeedError):
        FeedClient().load()


def test_atomic_cache_and_failed_refresh(local):
    path, _, listing, _ = local
    service = Discovery(SkillsDB(path / 'test.db'))
    service.refresh()
    assert service.browse()['jobs'][0]['id'] == listing['id']
    (path / 'feed/v1-sources.json').write_text('{}')
    service.refresh()
    assert service.browse()['total'] == 1
    assert service.status()['error']
    assert not service.start_refresh()


def test_concurrent_idempotent_import_and_deleted_job(local):
    path, _, listing, _ = local
    db = SkillsDB(path / 'test.db')
    service = Discovery(db)
    service.refresh()
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: service.import_jobs([listing['id']]), range(2)))
    assert sum(len(r['created']) for r in results) == 1
    assert sum(len(r['existing']) for r in results) == 1
    jobs = JobsDB(db)
    row = jobs.all()[0]
    assert not row.tailor_after and row.title == listing['title']
    jobs.delete(row.id)
    jobs.create(url='https://example.com/different-job')
    assert service.import_jobs([listing['id']])['created']


def test_import_reuses_manual_url_and_rejects_unknown(local):
    path, _, listing, _ = local
    db = SkillsDB(path / 'test.db')
    service = Discovery(db)
    service.refresh()
    job = JobsDB(db).create(url='https://jobright.ai/jobs/info/example')
    result = service.import_jobs([listing['id'], 'unknown'])
    assert result['existing'][0]['job_id'] == job.id
    assert len(result['rejected']) == 1


def test_filtering_and_schema_unchanged(local):
    path, _, _, _ = local
    columns = tuple(JobRow.__table__.columns.keys())
    service = Discovery(SkillsDB(path / 'test.db'))
    service.refresh()
    assert service.browse(q='SYNTHETIC', work_model='remote')['total'] == 1
    assert service.browse(category='Sales')['total'] == 0
    assert tuple(JobRow.__table__.columns.keys()) == columns
    assert 'discovery_state' in Base.metadata.tables


def test_needs_paste_does_not_analyze_and_can_resume(local):
    path, _, listing, _ = local
    db = SkillsDB(path / 'test.db')
    service = Discovery(db)
    service.refresh()
    job_id = service.import_jobs([listing['id']])['created'][0]['job_id']
    jobs = JobsDB(db)
    steps = Steps(jobs, lambda url: Fetched(url, 'needs_paste', reason='Paste posting'),
                  lambda row: pytest.fail('No JD means no LLM analysis'), lambda run: None, lambda *args: None)
    steps.run(job_id, 'analyze')
    assert jobs.get(job_id).status == 'needs_paste'
    assert jobs.get(job_id).title == listing['title']


def test_models_forbid_unknown_fields(local):
    _, _, listing, _ = local
    with pytest.raises(ValueError):
        Listing.model_validate_json(json.dumps({**listing, 'resume_text': 'forbidden'}))


def test_api_browse_import_and_limits(local, monkeypatch):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from tailor.api import create_app
    from tailor.config import load_settings

    path, _, listing, _ = local
    settings = replace(load_settings(), db_path=path / 'api.db', master_json=path / 'master.json',
                       runs_dir=path / 'runs', cache_dir=path / 'cache')
    app = create_app(settings, llm_factory=lambda s: pytest.fail('Feed must not call LLM'))
    client = TestClient(app)
    app.state.discovery.refresh()
    assert client.get('/api/discovery/jobs').json()['total'] == 1
    assert client.post('/api/discovery/import', json={'listing_ids': [listing['id']]}).status_code == 400
    # has_master gate only; no worker is started by this test client.
    settings.master_json.write_text('{}')
    response = client.post('/api/discovery/import', json={'listing_ids': [listing['id']]})
    assert response.status_code == 200 and len(response.json()['created']) == 1
    assert len(app.state.job_queue.waiting) == 1
    assert client.post('/api/discovery/import', json={'listing_ids': [listing['id']]}).json()['existing']
    for ids in ([], ['a'] * 2, [str(i) for i in range(101)]):
        assert client.post('/api/discovery/import', json={'listing_ids': ids}).status_code == 422
    assert client.get('/api/discovery/jobs?page=0').status_code == 422
    assert 'FEED_GITHUB_TOKEN' not in client.get('/api/discovery/sources').text


@pytest.mark.parametrize('change', ['version', 'reference', 'count', 'hash', 'duplicate'])
def test_invalid_snapshot_is_rejected(local, change):
    path, assets, _, manifest = local
    if change == 'version':
        manifest['schema_version'] = 2
    elif change == 'reference':
        manifest['snapshot_id'] = 'other'
    elif change == 'count':
        manifest['listing_count'] = 2
    elif change == 'hash':
        manifest['sources']['sha256'] = '0' * 64
    else:
        manifest['shards'] *= 2
    (path / 'feed/v1-manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(FeedError):
        FeedClient().load()


def test_refresh_is_coalesced(local):
    import threading

    path, _, _, _ = local
    service = Discovery(SkillsDB(path / 'test.db'))
    entered, release = threading.Event(), threading.Event()
    original = service.client.load

    def blocked():
        entered.set()
        release.wait(3)
        return original()

    service.client.load = blocked
    assert service.start_refresh(force=True)
    assert entered.wait(3)
    assert not service.start_refresh(force=True)
    release.set()
    service.worker.join(3)
    assert service.status()['availability'] == 'available'
    assert not service.start_refresh()


def test_snapshot_rollback_preserves_prior_listings(local, monkeypatch):
    path, _, listing, _ = local
    service = Discovery(SkillsDB(path / 'test.db'))
    service.refresh()
    original = service.client.load

    def bad():
        m, s, listings = original()
        listings[listing['id']] = {'not_json': object()}
        return m, s, listings

    service.client.load = bad
    service.refresh()
    assert service.browse()['jobs'][0]['title'] == listing['title']


def test_retry_after_blocks_manual_refresh(local, monkeypatch):
    path, _, _, _ = local
    monkeypatch.delenv('FEED_MANIFEST_PATH')
    monkeypatch.setenv('FEED_GITHUB_TOKEN', 'test')
    client = FeedClient(httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(429, headers={'Retry-After': '3600'}))))
    service = Discovery(SkillsDB(path / 'test.db'), client)
    service.refresh()
    assert service.status()['retry_at']
    assert not service.start_refresh(force=True)


def test_import_rollback_leaves_no_application_or_mapping(local, monkeypatch):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from tailor.discovery.service import ListingJob

    path, _, listing, _ = local
    db = SkillsDB(path / 'test.db')
    service = Discovery(db)
    service.refresh()
    original = Session.commit

    def fail(session):
        raise RuntimeError('Synthetic commit failure')

    monkeypatch.setattr(Session, 'commit', fail)
    with pytest.raises(RuntimeError):
        service.import_jobs([listing['id']])
    monkeypatch.setattr(Session, 'commit', original)
    with db.session() as session:
        assert list(session.scalars(select(JobRow))) == []
        assert list(session.scalars(select(ListingJob))) == []
    assert service.import_jobs([listing['id']])['created']


def test_published_schema_has_all_envelopes_and_no_private_fields():
    from pathlib import Path

    schema = json.loads((Path(__file__).resolve().parents[2] / 'tailor/discovery/feed-v1.schema.json').read_text())
    assert len(schema['oneOf']) == 5
    assert set(schema['$defs']['Listing']['required']) == set(Listing.model_fields)
    assert schema['$defs']['Listing']['additionalProperties'] is False
    assert schema['$defs']['Listing']['properties']['source_ids']['uniqueItems']


def test_utc_and_strict_numeric_contract(local):
    _, _, _, manifest = local
    for payload in ({**manifest, 'generated_at': '2026-12-19T12:00:00'},
                    {**manifest, 'listing_count': '1'}):
        with pytest.raises(ValueError):
            Manifest.model_validate_json(json.dumps(payload))
