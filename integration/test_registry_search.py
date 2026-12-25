import unittest
from types import SimpleNamespace
from docker_management.registry_manager import RegistryManager, RegistryUnavailable
from integration.registry_search import registry_results


class RegistrySearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_and_tag_listing(self):
        def transport(url, headers, timeout):
            if "/search/" in url:
                return 200, {"results":[{"repo_name":"alpine","is_official":True}]}
            return 200, {"results":[{"name":"latest"},{"name":"3.25.1"}]}
        rows=await registry_results(RegistryManager(transport=transport)," alpine ")
        self.assertEqual(rows,[{"name":"alpine","description":"","official":True,"tags":["latest","3.25.1"]}])

    async def test_search_failure_is_not_empty_result(self):
        def transport(*args):
            raise RegistryUnavailable("unavailable")
        with self.assertRaises(RegistryUnavailable):
            await registry_results(RegistryManager(transport=transport),"alpine")

    async def test_tag_failure_retains_repository(self):
        def transport(url, headers, timeout):
            if "/search/" in url:
                return 200, {"results":[{"repo_name":"alpine","is_official":True}]}
            raise RegistryUnavailable("tags unavailable")
        rows=await registry_results(RegistryManager(transport=transport),"alpine")
        self.assertEqual(rows[0]["tags"],[])
