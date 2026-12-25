"""Bounded parallel tag lookup; registry reads do not hold container lifecycle locks."""
import asyncio
from docker_management.runtime_interface import ImageReference, PodmanError


async def registry_results(registry, query, *, limit=8):
    if not isinstance(query, str):
        raise ValueError("Search query must be text")
    query = query.strip()
    if not query:
        return []
    hits = await asyncio.to_thread(registry.search, query, limit=limit)
    slots = asyncio.Semaphore(3)

    async def row(hit):
        ref = hit.name
        try:
            image = ImageReference.parse(ref + ":latest")
            registry.assert_registry_allowed(image)
        except PodmanError:
            return None
        async with slots:
            try:
                tags = await asyncio.to_thread(registry.get_available_tags, image, limit=15)
            except PodmanError:
                tags = []
        return dict(name=ref, description=hit.description, official=hit.is_official,
                    tags=[t.name for t in tags])

    rows = await asyncio.gather(*(row(hit) for hit in hits))
    return [item for item in rows if item is not None]
