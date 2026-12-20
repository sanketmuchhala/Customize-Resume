"""Read private GitHub release assets or explicit offline/development overrides."""
import hashlib
import os
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from tailor.fetch import check_url

from .models import Manifest, Recent, Shard, Sources


class FeedError(RuntimeError):
    pass


class FeedClient:
    def __init__(self, client=None):
        self.retry_at = 0
        self.client = client or httpx.Client(timeout=20, follow_redirects=False)

    def get(self, url, limit, token='', binary=False):
        for _ in range(6):
            if check_url(url):
                raise FeedError('Feed URL is not an allowed public address.')
            headers = {'Accept': 'application/octet-stream' if binary else 'application/vnd.github+json',
                       'Accept-Encoding': 'identity'}
            if token and urlparse(url).netloc == 'api.github.com':
                headers['Authorization'] = f'Bearer {token}'
            with self.client.stream('GET', url, headers=headers, follow_redirects=False) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    target = urljoin(url, response.headers['location'])
                    if urlparse(target).scheme != 'https':
                        raise FeedError('Feed redirect must use HTTPS.')
                    if urlparse(target).netloc != urlparse(url).netloc:
                        token = ''
                    url = target
                    continue
                if response.status_code in (403, 429):
                    retry = response.headers.get('retry-after', '')
                    try:
                        self.retry_at = time.time() + float(retry)
                    except ValueError:
                        try:
                            self.retry_at = parsedate_to_datetime(retry).timestamp()
                        except (ValueError, TypeError):
                            self.retry_at = time.time() + 60
                    if response.headers.get('x-ratelimit-remaining') == '0':
                        try:
                            self.retry_at = max(self.retry_at, float(response.headers['x-ratelimit-reset']))
                        except (KeyError, ValueError):
                            pass
                if response.status_code in (401, 403, 404, 429):
                    raise FeedError(f'Feed unavailable (HTTP {response.status_code}); check access or rate limits.')
                response.raise_for_status()
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > limit:
                        raise FeedError('Feed asset exceeds its size limit.')
                return bytes(data)
        raise FeedError('Too many feed redirects.')

    def load(self):
        # A rolling release may change during download. Retry the complete read
        # once, never retry individual mismatched payloads into a mixed snapshot.
        for attempt in range(2):
            try:
                return self._load()
            except (ValueError, KeyError, OSError, httpx.HTTPError) as exc:
                if attempt:
                    raise FeedError('Feed contract or snapshot integrity check failed.') from exc
        raise FeedError('Feed unavailable.')

    def _load(self):
        fixture = os.getenv('FEED_MANIFEST_PATH')
        override = os.getenv('FEED_MANIFEST_URL')
        if fixture:
            path = Path(fixture).resolve()

            def read(name, limit):
                target = path if name == 'v1-manifest.json' else path.parent / name
                if target.stat().st_size > limit:
                    raise FeedError('Feed fixture exceeds size limit.')
                return target.read_bytes()
        elif override:
            def read(name, limit):
                url = override if name == 'v1-manifest.json' else urljoin(override, name)
                return self.get(url, limit, binary=True)
        else:
            token = os.getenv('FEED_GITHUB_TOKEN', '')
            if not token:
                raise FeedError('Set FEED_GITHUB_TOKEN or a feed fixture override to enable discovery.')
            import json
            base = 'https://api.github.com/repos/sanketmuchhala/job-posting-feed'
            release = json.loads(self.get(base + '/releases/tags/latest-feed', 1_000_000, token))
            assets = {}
            page = 1
            while True:
                batch = json.loads(self.get(f'{base}/releases/{int(release["id"])}/assets?per_page=100&page={page}',
                                           5_000_000, token))
                for asset in batch:
                    if asset['name'] in assets:
                        raise ValueError('Duplicate asset name')
                    assets[asset['name']] = int(asset['id'])
                if len(batch) < 100:
                    break
                page += 1
                if page > 100:
                    raise FeedError('Too many release assets.')

            def read(name, limit):
                return self.get(f'{base}/releases/assets/{assets[name]}', limit, token, binary=True)

        manifest = Manifest.model_validate_json(read('v1-manifest.json', 1_000_000))
        total = 0

        def verified(asset, limit):
            nonlocal total
            data = read(asset.name, limit)
            total += len(data)
            if total > 100_000_000:
                raise FeedError('Feed snapshot exceeds size limit.')
            if len(data) != asset.bytes or hashlib.sha256(data).hexdigest() != asset.sha256:
                raise ValueError('Asset integrity mismatch')
            return data

        sources = Sources.model_validate_json(verified(manifest.sources, 5_000_000))
        recent = Recent.model_validate_json(verified(manifest.recent, 5_000_000))
        for payload in (sources, recent):
            if payload.snapshot_id != manifest.snapshot_id or payload.generated_at != manifest.generated_at:
                raise ValueError('Mixed snapshots')
        if len(sources.sources) != manifest.sources.count or len(recent.listing_ids) != manifest.recent.count:
            raise ValueError('Incorrect source/recent count')
        source_ids = {s.id for s in sources.sources}
        if len(source_ids) != len(sources.sources) or len(set(recent.listing_ids)) != len(recent.listing_ids):
            raise ValueError('Duplicate IDs')
        listings = {}
        names = set()
        for asset in manifest.shards:
            if asset.name in names or not asset.name.endswith(f'-{asset.sha256}.json'):
                raise ValueError('Invalid shard identity')
            names.add(asset.name)
            shard = Shard.model_validate_json(verified(asset, 10_000_000))
            if len(shard.listings) != asset.count:
                raise ValueError('Incorrect shard count')
            for listing in shard.listings:
                if listing.id in listings or not set(listing.source_ids) <= source_ids:
                    raise ValueError('Duplicate listing or unknown source')
                if check_url(listing.posting_url):
                    raise ValueError('Unsafe posting URL')
                listings[listing.id] = listing.model_dump(mode='json')
        if len(listings) != manifest.listing_count or not set(recent.listing_ids) <= listings.keys():
            raise ValueError('Incorrect listing count or recent references')
        return manifest.model_dump(mode='json'), sources.model_dump(mode='json'), listings
