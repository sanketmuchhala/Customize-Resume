"""Discover browser smoke check using intercepted local assets and fake API data."""
import json
from pathlib import Path

import pytest

from .test_discovery import fixture


def test_discover_selection_and_safe_text(tmp_path):
    from playwright.sync_api import sync_playwright

    assets, listing, _ = fixture(tmp_path / 'feed')
    listing['title'] = '<img src=x onerror=alert(1)>'
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception:
            pytest.skip('Chromium cannot launch in this environment')
        try:
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            root = Path(__file__).resolve().parents[2] / 'ui'
            errors, imports = [], []
            page.on('pageerror', lambda error: errors.append(str(error)))

            def route(request_route):
                request = request_route.request
                path = request.url.split('https://local.example.test', 1)[-1].split('?')[0]
                payload = None
                if path == '/api/status':
                    payload = {'master': False, 'api_key': False, 'libreoffice': False}
                elif path == '/api/discovery/jobs':
                    payload = {'jobs': [listing], 'total': 1, 'page_size': 25, 'sources': [], 'stale': False,
                               'refreshing': False, 'generated_at': listing['first_seen_at'],
                               'last_refreshed_at': None, 'error': None}
                elif path == '/api/discovery/import':
                    imports.append(json.loads(request.post_data))
                    payload = {'created': [{'listing_id': listing['id'], 'job_id': 1}], 'existing': [], 'rejected': []}
                if payload is not None:
                    request_route.fulfill(json=payload)
                else:
                    target = root / ('index.html' if path == '/' else path.lstrip('/'))
                    kind = 'text/javascript' if target.suffix == '.js' else (
                        'text/css' if target.suffix == '.css' else 'text/html')
                    request_route.fulfill(body=target.read_bytes(), content_type=kind)

            page.route('https://local.example.test/**', route)
            page.goto('https://local.example.test/#/discover')
            page.get_by_text(listing['title'], exact=True).wait_for()
            assert page.locator('article img').count() == 0
            page.get_by_role('checkbox').check()
            page.get_by_role('button', name='Analyze selected (1/100)').click()
            page.get_by_role('button', name='Analyze selected (0/100)').wait_for()
            assert imports == [{'listing_ids': [listing['id']]}]
            assert not errors
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        finally:
            browser.close()
