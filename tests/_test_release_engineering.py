"""Release engineering pins (M6 F1-F3).

The workflows, Dockerfile and compose file are text artifacts nothing else in
the suite executes; these assertions keep the release discipline from silently
disappearing (checksums asset, tag == source version, healthcheck, PUID/PGID).
The last class keeps merge leftovers (conflict markers) out of the tree.

Run with: python _test_release_engineering.py
"""
import os
import re
import contextlib
import importlib.util
import io
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


class VersionStringTests(unittest.TestCase):
    def test_source_version_strings_agree(self):
        src = read("wb_proxy.py")
        overview = re.search(r'"version"\s*:\s*"([^"]+)"', src)
        server = re.search(r'server_version\s*=\s*"wb-proxy/([^"]+)"', src)
        self.assertIsNotNone(overview, "overview version string not found")
        self.assertIsNotNone(server, "server header version string not found")
        self.assertEqual(overview.group(1), server.group(1))


class CoreProbeTests(unittest.TestCase):
    def setUp(self):
        path = os.path.join(ROOT, "scripts", "probe_core_interfaces.py")
        spec = importlib.util.spec_from_file_location("probe_core_interfaces", path)
        self.probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.probe)

    def add(self, status, **kwargs):
        report = self.probe.Report()
        with contextlib.redirect_stdout(io.StringIO()):
            report.add("probe", "route", status, 0.01, **kwargs)
        return report.rows[0]

    def test_normal_routes_require_a_success_status(self):
        self.assertTrue(self.add(200)["ok"])
        self.assertFalse(self.add(503)["ok"])

    def test_generic_expected_error_remains_a_4xx_assertion(self):
        self.assertTrue(self.add(400, expected=True)["ok"])
        self.assertFalse(self.add(503, expected=True)["ok"])

    def test_expected_status_accepts_configured_and_unconfigured_codearts(self):
        self.assertTrue(self.add(200, expected_status=(200, 503))["ok"])
        self.assertTrue(self.add(503, expected_status=(200, 503))["ok"])
        self.assertFalse(self.add(500, expected_status=(200, 503))["ok"])

    def test_media_models_permission_filter_is_expected(self):
        body = {"error": {"message": "当前 API Key 的模型白名单不包含任何该出口的媒体模型"}}
        status = self.probe._media_models_expected_status(400, body)
        self.assertEqual(status, (200, 400))
        self.assertIsNone(self.probe._media_models_expected_status(
            400, {"error": {"message": "request is invalid"}}))

    def test_account_probe_uses_the_live_panel_route(self):
        text = read("scripts", "probe_core_interfaces.py")
        self.assertIn('"/accounts/test"', text)
        self.assertNotIn('"/accounts/test-all"', text)


class WorkflowTests(unittest.TestCase):
    def test_tests_workflow_asserts_tag_against_source(self):
        text = read(".github", "workflows", "tests.yml")
        self.assertIn('tags: ["v*"]', text)
        self.assertIn("version-assert", text)
        self.assertIn("refs/tags/v", text)
        self.assertIn("GITHUB_REF_NAME", text)
        self.assertIn("server_version", text)
        # The workflow's extraction must see the same two strings the source
        # test pins, otherwise a passing CI would mean nothing.
        self.assertIn('"version"', text)

    def test_release_checksums_workflow_hashes_every_asset(self):
        text = read(".github", "workflows", "release-checksums.yml")
        self.assertIn("types: [published]", text)
        self.assertIn("gh release download", text)
        self.assertIn("sha256sum *", text)
        self.assertIn("gh release upload", text)
        self.assertIn("checksums.txt", text)


class DockerTests(unittest.TestCase):
    def test_healthcheck_probes_the_health_endpoint(self):
        text = read("Dockerfile")
        self.assertIn("HEALTHCHECK", text)
        self.assertIn("/health", text)

    def test_webgateway_package_is_copied_into_the_image(self):
        text = read("Dockerfile")
        self.assertIn("COPY wb_webgateway/ ./wb_webgateway/", text)

    def test_compose_supports_puid_pgid(self):
        text = read("docker-compose.yml")
        self.assertIn("${PUID:-", text)
        self.assertIn("${PGID:-", text)

    def test_compose_uses_continuation_image_and_persists_subbridge(self):
        text = read("docker-compose.yml")
        self.assertIn("ghcr.io/huangdale522-gif/workbuddy2api-hub", text)
        self.assertIn("./subbridge-data:/app/subbridge-data", text)
        self.assertNotIn("ghcr.io/ardeyouxipianyi/workbuddy2api-hub", text)


class ContinuationTests(unittest.TestCase):
    def test_update_sources_point_to_continuation_repository(self):
        expected = "huangdale522-gif/workbuddy2api-hub"
        self.assertIn(expected, read("wb_updates.py"))
        self.assertIn(expected, read("wb_update_portable.py"))
        self.assertIn(expected, read("quick-deploy.sh"))
        self.assertIn(expected, read("README.md"))

    def test_docker_workflow_keeps_manual_edge_builds_away_from_latest(self):
        text = read(".github", "workflows", "docker-publish.yml")
        self.assertIn("workflow_dispatch:", text)
        self.assertIn("tag=edge", text)
        self.assertIn("type=sha,prefix=sha-", text)
        self.assertIn("github.event_name == 'release' && !github.event.release.prerelease", text)


class ReadmeTests(unittest.TestCase):
    def test_readme_suite_count_matches_the_tree(self):
        names = [n for n in os.listdir(os.path.join(ROOT, "tests"))
                 if n.startswith("_test_") and n.endswith((".py", ".js"))]
        py = len([n for n in names if n.endswith(".py")])
        js = len([n for n in names if n.endswith(".js")])
        expected = "%d 个套件：%d 个 Python + %d 个 JS" % (len(names), py, js)
        self.assertIn(expected, read("README.md"))


class RepoHygieneTests(unittest.TestCase):
    """解冲突没解干净的残留（冲突标记）不许留在仓库里。

    main 上已经发生过三次：#131 专门清过一次 dashboard 的残留，README 又在
    #243/#245 那批合并里被提交进 12~15 行冲突标记。没有测试盯它的时候，
    Python 文件是直接 SyntaxError，HTML/JS 则是静默坏掉；回滚检查（revert
    guard）还会把「合并时顺手整理掉这些行」算成弄丢 main 的改动（见 #245）。
    """

    MARKER = re.compile(r"^(<{7}|>{7}|\|{7})(\s|$)")

    # 运行时数据与打包产物（.gitignore 里那些）：它们不是源码，不该被扫。
    SKIP_DIRS = (".git", "__pycache__", "node_modules", "accounts", "usage",
                 "logs", "suite-logs", "dist", "python", ".sdk-cache")

    def test_no_conflict_markers_in_the_tree(self):
        offenders = []
        for base, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in self.SKIP_DIRS]
            for name in files:
                path = os.path.join(base, name)
                try:
                    if os.path.getsize(path) > 4 * 1024 * 1024:
                        continue
                    with open(path, "rb") as fh:
                        raw = fh.read()
                except OSError:
                    continue
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    continue                    # 二进制，跳过
                for line in text.splitlines():
                    if self.MARKER.match(line):
                        offenders.append("%s: %s"
                                         % (os.path.relpath(path, ROOT), line[:60]))
                        break
        self.assertEqual(
            offenders, [],
            "冲突标记残留（解冲突没解干净，两边都要留）：\n" + "\n".join(offenders))


if __name__ == "__main__":
    unittest.main()
