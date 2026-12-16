"""Unit tests for the unified installer engine (stdlib unittest, no deps).

Run from the repo root:
    python3 -m unittest discover -s tests -p 'test_installer.py' -v
or:
    bash tests/run-installer-tests.sh
"""

import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "infra" / "installer"))

import bundles  # noqa: E402
import composegen  # noqa: E402
import docker as dockermod  # noqa: E402
import envfile  # noqa: E402
import selection as selectionmod  # noqa: E402
import state  # noqa: E402


class TestBundles(unittest.TestCase):
    def test_all_bundle_fragments_exist_on_disk(self):
        for name, bundle in bundles.BUNDLES.items():
            for app in bundle.apps:
                self.assertIn(app, bundles.KNOWN_APPS, f"{name}: unknown app {app}")
                frag = bundles.APP_BAKE_FRAGMENT[app]
                self.assertTrue((ROOT / "compose" / frag).exists(),
                                f"{name}: missing fragment {frag}")
            for frag in bundle.service_fragments:
                self.assertTrue((ROOT / "compose" / frag).exists(),
                                f"{name}: missing fragment {frag}")
            for app in bundle.apps:
                for frag in bundles.APP_SERVICE_FRAGMENTS.get(app, ()):
                    self.assertTrue((ROOT / "compose" / frag).exists(),
                                    f"{name}: missing service fragment {frag}")

    def test_full_bundle_covers_everything(self):
        full = bundles.BUNDLES["full"]
        self.assertEqual(set(full.apps), set(bundles.KNOWN_APPS))
        self.assertTrue(full.demo_data_default)
        services = set()
        for app in full.apps:
            services.update(bundles.APP_SERVICE_FRAGMENTS.get(app, ()))
        services.update(full.service_fragments)
        # every service fragment in the catalogue must be reachable from full
        for frag in bundles.CANONICAL_FRAGMENTS:
            if frag in bundles.FRAGMENT_SERVICE:
                self.assertIn(frag, services, f"full bundle misses {frag}")

    def test_every_app_has_a_bake_fragment(self):
        for app in bundles.KNOWN_APPS:
            self.assertIn(app, bundles.APP_BAKE_FRAGMENT)

    def test_bare_full_is_the_default(self):
        self.assertEqual(bundles.DEFAULT_BUNDLE, "full")


class TestSelection(unittest.TestCase):
    def test_base_is_core_only(self):
        sel = selectionmod.resolve("base")
        self.assertEqual(sel.apps, ())
        self.assertEqual(sel.fragments, ())
        self.assertFalse(sel.demo_data)

    def test_full_selects_all_apps_and_fragments(self):
        sel = selectionmod.resolve("full")
        self.assertEqual(sel.apps, bundles.KNOWN_APPS)
        self.assertEqual(len(sel.fragments), len(bundles.CANONICAL_FRAGMENTS))
        self.assertTrue(sel.demo_data)

    def test_commerce_bundle(self):
        sel = selectionmod.resolve("commerce")
        self.assertEqual(sel.apps, ("shopify",))
        self.assertIn("apps-shopify.yml", sel.fragments)
        self.assertIn("shopify-bridge.yml", sel.fragments)
        self.assertIn("webhook-sink.yml", sel.fragments)
        self.assertFalse(sel.demo_data)

    def test_planning_is_service_only(self):
        sel = selectionmod.resolve("planning")
        self.assertEqual(sel.apps, ())
        self.assertEqual(sel.fragments, ("planner.yml",))
        # service-only => no app bake, but the scheduler service is present
        self.assertEqual(selectionmod.services_for(sel), ("scheduler",))

    def test_add_app_pulls_its_services(self):
        sel = selectionmod.resolve("base", add_apps=("shopify",))
        self.assertEqual(sel.apps, ("shopify",))
        self.assertIn("shopify-bridge.yml", sel.fragments)
        self.assertIn("webhook-sink.yml", sel.fragments)

    def test_remove_app_drops_its_services(self):
        sel = selectionmod.resolve("full", remove_apps=("shopify",))
        self.assertNotIn("shopify", sel.apps)
        self.assertNotIn("apps-shopify.yml", sel.fragments)
        self.assertNotIn("shopify-bridge.yml", sel.fragments)
        self.assertNotIn("webhook-sink.yml", sel.fragments)
        # the rest survives
        self.assertIn("metabase.yml", sel.fragments)
        self.assertIn("planner.yml", sel.fragments)

    def test_app_order_is_canonical(self):
        sel = selectionmod.resolve("base", add_apps=("my_invois", "barcode_shrdc"))
        self.assertEqual(sel.apps, ("barcode_shrdc", "my_invois"))

    def test_unknown_bundle_errors(self):
        with self.assertRaises(selectionmod.SelectionError):
            selectionmod.resolve("nope")

    def test_unknown_app_errors(self):
        with self.assertRaises(selectionmod.SelectionError):
            selectionmod.resolve("base", add_apps=("ghost",))
        with self.assertRaises(selectionmod.SelectionError):
            selectionmod.resolve("base", remove_apps=("ghost",))

    def test_remove_foreign_app_errors(self):
        with self.assertRaises(selectionmod.SelectionError):
            selectionmod.resolve("barcode", remove_apps=("shopify",))

    def test_demo_data_overrides(self):
        forced = selectionmod.resolve("barcode", demo_data=True)
        self.assertTrue(forced.demo_data)
        self.assertTrue(forced.demo_data_forced)  # subset + demo => warned about
        plain = selectionmod.resolve("full", demo_data=False)
        self.assertFalse(plain.demo_data)
        self.assertFalse(plain.demo_data_forced)

    def test_fragment_order_deterministic(self):
        # The same app set added in different orders yields identical,
        # canonically ordered fragments.
        a = selectionmod.resolve(
            "base", add_apps=("my_invois", "barcode_shrdc", "shopify")
        )
        b = selectionmod.resolve(
            "base", add_apps=("shopify", "my_invois", "barcode_shrdc")
        )
        self.assertEqual(a.fragments, b.fragments)
        self.assertEqual(
            a.fragments,
            ("apps-barcode.yml", "apps-shopify.yml", "apps-my-invois.yml",
             "shopify-bridge.yml", "webhook-sink.yml"),
        )


class TestEnvfile(unittest.TestCase):
    def test_parse(self):
        env = envfile.parse_env(
            "# comment\nFOO=bar\n  BAZ = qux \nEMPTY=\nQ=\"has space\"\n"
        )
        self.assertEqual(env["FOO"], "bar")
        self.assertEqual(env["BAZ"], "qux")
        self.assertEqual(env["EMPTY"], "")
        self.assertEqual(env["Q"], "has space")

    def test_managed_block_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / ".env"
            path.write_text("SITE_NAME=frontend\nERPNEXT_PORT=8000\n", encoding="utf-8")

            self.assertTrue(envfile.write_managed_apps(path, ("shopify",)))
            text = path.read_text(encoding="utf-8")
            self.assertIn("BENCH_APPS=shopify", text)
            self.assertIn(envfile.MANAGED_BEGIN, text)
            # original keys survive
            self.assertIn("SITE_NAME=frontend", text)

            # idempotent: same apps -> no change
            self.assertFalse(envfile.write_managed_apps(path, ("shopify",)))

            # changed apps -> block replaced in place, exactly one occurrence
            self.assertTrue(envfile.write_managed_apps(path, ()))
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count("BENCH_APPS="), 1)
            self.assertIn("BENCH_APPS=none", text)
            self.assertEqual(text.count(envfile.MANAGED_BEGIN), 1)
            self.assertIn("SITE_NAME=frontend", text)

            # the managed block is what parse_env sees
            env = envfile.read_env(path)
            self.assertEqual(env["BENCH_APPS"], "none")
            self.assertEqual(env["SITE_NAME"], "frontend")

    def test_stray_key_warning(self):
        text = "BENCH_APPS=old\n" + envfile._render_block(("shopify",))
        self.assertIsNotNone(envfile.warn_stray_apps_key(text))
        self.assertIsNone(envfile.warn_stray_apps_key(
            envfile._render_block(("shopify",))))


class TestComposegen(unittest.TestCase):
    def test_render_core_only(self):
        text = composegen.render(())
        self.assertIn("- ../docker-compose.yml", text)
        self.assertIn("name: comp_demo", text)
        self.assertNotIn("planner.yml", text)

    def test_render_with_fragments(self):
        text = composegen.render(("planner.yml", "apps-shopify.yml"))
        self.assertIn("- apps-shopify.yml", text)
        self.assertIn("- planner.yml", text)
        # core always first
        self.assertLess(text.index("../docker-compose.yml"),
                        text.index("apps-shopify.yml"))

    def test_write_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self.assertTrue(composegen.write(root, ("planner.yml",)))
            target = root / "compose" / "stack.local.yml"
            self.assertTrue(target.exists())
            self.assertFalse(composegen.write(root, ("planner.yml",)))
            self.assertTrue(composegen.write(root, ()))
            self.assertNotIn("planner.yml", target.read_text(encoding="utf-8"))


class TestState(unittest.TestCase):
    def test_roundtrip_and_change_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            self.assertIsNone(state.load(root))

            sel = selectionmod.resolve("commerce")
            state.save(root, sel, extra={"project": "comp_demo"})
            loaded = state.load(root)
            self.assertEqual(loaded["selection"]["apps"], ["shopify"])
            self.assertEqual(loaded["project"], "comp_demo")

            # same selection -> no rebuild signal
            self.assertFalse(state.apps_changed(loaded, sel))
            # different app set -> rebuild signal
            other = selectionmod.resolve("barcode")
            self.assertTrue(state.apps_changed(loaded, other))
            # no manifest -> always "changed" (first install builds)
            self.assertTrue(state.apps_changed(None, sel))

    def test_corrupt_manifest_is_tolerated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / ".compdemo").mkdir()
            (root / ".compdemo" / "manifest.json").write_text("{not json", encoding="utf-8")
            self.assertIsNone(state.load(root))


class TestMergeSelection(unittest.TestCase):
    def _installed(self, *apps, fragments=()):
        return selectionmod.Selection(
            bundle="test", apps=tuple(apps), fragments=tuple(fragments),
            demo_data=False,
        )

    def test_add_app_on_top_of_base(self):
        current = self._installed()
        merged = selectionmod.merge_selection(current, (), add_apps=("shopify",))
        self.assertEqual(merged.apps, ("shopify",))
        self.assertIn("apps-shopify.yml", merged.fragments)
        self.assertIn("shopify-bridge.yml", merged.fragments)
        self.assertIn("webhook-sink.yml", merged.fragments)

    def test_add_bundle_keeps_current_planner_fragment(self):
        # planning has no app: its fragment must survive an apps-only add
        current = self._installed(fragments=("planner.yml",))
        merged = selectionmod.merge_selection(
            current, current.fragments, add_apps=("my_invois",)
        )
        self.assertEqual(merged.apps, ("my_invois",))
        self.assertIn("planner.yml", merged.fragments)
        self.assertIn("apps-my-invois.yml", merged.fragments)

    def test_remove_app_drops_its_service_fragments(self):
        current = self._installed("shopify", fragments=(
            "apps-shopify.yml", "shopify-bridge.yml", "webhook-sink.yml",
            "planner.yml",
        ))
        merged = selectionmod.merge_selection(
            current, current.fragments, remove_apps=("shopify",)
        )
        self.assertEqual(merged.apps, ())
        self.assertNotIn("apps-shopify.yml", merged.fragments)
        self.assertNotIn("shopify-bridge.yml", merged.fragments)
        self.assertNotIn("webhook-sink.yml", merged.fragments)
        self.assertIn("planner.yml", merged.fragments)

    def test_merge_with_bundle_label(self):
        current = self._installed(fragments=("planner.yml",))
        merged = selectionmod.merge_selection(
            current, current.fragments, bundle_name="analytics"
        )
        self.assertEqual(merged.apps, ("metabase_integration",))
        self.assertIn("metabase.yml", merged.fragments)
        self.assertIn("planner.yml", merged.fragments)
        self.assertEqual(merged.bundle, "analytics")

    def test_unknown_names_error(self):
        current = self._installed()
        with self.assertRaises(selectionmod.SelectionError):
            selectionmod.merge_selection(current, (), bundle_name="ghost")
        with self.assertRaises(selectionmod.SelectionError):
            selectionmod.merge_selection(current, (), add_apps=("ghost",))
        with self.assertRaises(selectionmod.SelectionError):
            selectionmod.merge_selection(current, (), remove_apps=("shopify",))

    def test_add_is_rebuild_signal_when_apps_change(self):
        import state as state_mod
        current = self._installed()
        merged = selectionmod.merge_selection(current, (), add_apps=("shopify",))
        # a manifest recording `current` must flag `merged` as a rebuild
        manifest = {"selection": {"bundle": "base", "apps": [], "fragments": []}}
        self.assertTrue(state_mod.apps_changed(manifest, merged))
        self.assertFalse(state_mod.apps_changed(manifest, current))


class TestCliParsing(unittest.TestCase):
    def test_bare_invocation_is_install_full(self):
        import main as mainmod
        args = mainmod.build_parser().parse_args(["install"])
        self.assertEqual(args.command, "install")
        self.assertEqual(args.bundle, "full")

    def test_add_without_bundle_has_no_default(self):
        import main as mainmod
        args = mainmod.build_parser().parse_args(["add", "--apps", "shopify"])
        self.assertIsNone(args.bundle)
        self.assertEqual(args.apps, "shopify")

    def test_lifecycle_flags(self):
        import main as mainmod
        parser = mainmod.build_parser()
        self.assertTrue(parser.parse_args(["down", "--volumes", "--yes"]).volumes)
        logs = parser.parse_args(["logs", "bench", "--tail", "5", "-f"])
        self.assertEqual(logs.service, "bench")
        self.assertEqual(logs.tail, 5)
        self.assertTrue(logs.follow)
        up = parser.parse_args(["up", "barcode", "--force-build"])
        self.assertTrue(up.force_build)


class TestComposeWrapper(unittest.TestCase):
    def test_base_command_and_container_names(self):
        c = dockermod.Compose(pathlib.Path("/repo"), "my_proj", dry_run=True)
        cmd = c.base_cmd()
        self.assertEqual(cmd[:3], ["docker", "compose", "-p"])
        self.assertIn("my_proj", cmd)
        self.assertIn("-f", cmd)
        self.assertEqual(c.container_name("bench"), "my_proj-bench-1")

    def test_dry_run_does_not_execute(self):
        logged = []
        c = dockermod.Compose(pathlib.Path("/nonexistent"), "p",
                              dry_run=True, log=logged.append)
        result = c.run("ps")  # would fail for real: no docker, bad cwd
        self.assertEqual(result.returncode, 0)
        self.assertTrue(any("docker compose" in line for line in logged))

    def test_exec_builds_expected_argv(self):
        logged = []
        c = dockermod.Compose(pathlib.Path("."), "p", dry_run=True,
                              log=logged.append)
        c.exec("bench", "bash", "-c", "true", user="root",
               envs={"SITE_NAME": "frontend"})
        line = logged[-1]
        self.assertIn("exec -u root -e SITE_NAME=frontend -T bench bash -c true", line)


if __name__ == "__main__":
    unittest.main()