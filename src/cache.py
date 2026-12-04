"""Response cache for the API (MP3's MovieCache, generalized to any string key).

Key convention: "<feature>:<endpoint>:<params>", e.g. "race_pace:laps:12:leclerc:sainz".
"""

import json
import logging

import fakeredis

logger = logging.getLogger(__name__)

DEFAULT_TTL_SECONDS = 600


class F1Cache:
    def __init__(self, ttl_seconds=DEFAULT_TTL_SECONDS):
        # Own FakeServer so each cache (e.g. one per test) starts empty
        self.client = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
        self.ttl_seconds = ttl_seconds

    def get(self, key):
        """Return the cached response, or None."""
        cached = self.client.get(key)
        if cached is None:
            logger.debug("Cache MISS: %s", key)
            return None
        logger.debug("Cache HIT: %s", key)
        return json.loads(cached)

    def set(self, key, value):
        """Cache a JSON-serializable response for ttl_seconds."""
        self.client.set(key, json.dumps(value), ex=self.ttl_seconds)

    def invalidate(self):
        """Remove every cached response (call after anything writes to the database)."""
        self.client.flushdb()
        logger.debug("Invalidated cache")