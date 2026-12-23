import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/e012-reference-apps.yml"


class E012ReferenceAppsWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.source = WORKFLOW.read_text(encoding="utf-8")
        self.commit_job = self.source.split("  commit-locks:", 1)[1].split("  smoke:", 1)[0]
        self.smoke_job = self.source.split("  smoke:", 1)[1]

    def test_lock_commit_is_scoped_to_owner_approved_same_repository_prs(self):
        self.assertIn("github.event_name == 'pull_request'", self.commit_job)
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", self.commit_job)
        self.assertIn("always()", self.commit_job)
        self.assertIn("allow-automation-commits", self.commit_job)
        self.assertIn("contents: write", self.commit_job)
        self.assertEqual(self.commit_job.count("install -m 0644 -D"), 6)
        self.assertIn('git config user.name "github-actions[bot]"', self.commit_job)
        self.assertIn('41898282+github-actions[bot]@users.noreply.github.com', self.commit_job)


    def test_migration_command_uses_container_environment_not_compose_interpolation(self):
        compose = (ROOT / "experiments" / "e012" / "reference-apps" / "compose.yml").read_text(encoding="utf-8")
        self.assertEqual(compose.count('entrypoint: ["/bin/sh", "-ec"]'), 1)
        self.assertIn('E012_MIGRATOR_PASSWORD: ${E012_MIGRATOR_PASSWORD:?}', compose)
        self.assertIn('psql "postgresql://e012_migrator:$$E012_MIGRATOR_PASSWORD@db:5432/e012"', compose)
        self.assertNotIn('psql "$E012_MIGRATOR_DSN"', compose)

    def test_nestjs_typescript_config_uses_supported_node_resolution(self):
        config = json.loads((ROOT / "experiments" / "e012" / "reference-apps" / "nestjs" / "tsconfig.json").read_text(encoding="utf-8"))
        self.assertEqual(config["compilerOptions"]["module"], "Node16")
        self.assertEqual(config["compilerOptions"]["moduleResolution"], "Node16")
        package = json.loads((ROOT / "experiments" / "e012" / "reference-apps" / "nestjs" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["type"], "module")
        source = ROOT / "experiments" / "e012" / "reference-apps" / "nestjs" / "src"
        self.assertIn('from "./reference.controller.js"', (source / "app.module.ts").read_text(encoding="utf-8"))
        self.assertIn('from "./reference.service.js"', (source / "app.module.ts").read_text(encoding="utf-8"))
        self.assertIn('from "./app.module.js"', (source / "main.ts").read_text(encoding="utf-8"))
        controller = (source / "reference.controller.ts").read_text(encoding="utf-8")
        self.assertIn('from "./dto/create-item.dto.js"', controller)
        self.assertIn('from "./dto/rebuild.dto.js"', controller)
        self.assertIn('from "./reference.service.js"', controller)
        self.assertEqual(config["compilerOptions"]["rootDir"], "./src")
        self.assertNotIn("baseUrl", config["compilerOptions"])

    def test_fastapi_image_does_not_shadow_installed_framework_package(self):
        dockerfile = (ROOT / "experiments" / "e012" / "reference-apps" / "fastapi" / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY fastapi/ /app/reference_app/", dockerfile)
        self.assertIn('"uvicorn", "reference_app.main:app"', dockerfile)
        self.assertIn("-r /app/reference_app/requirements.lock", dockerfile)
        self.assertNotIn("-r /app/fastapi/requirements.lock", dockerfile)
        self.assertNotIn("COPY fastapi/ /app/fastapi/", dockerfile)

    def test_rails_image_builds_native_gems_and_keeps_runtime_slim(self):
        dockerfile = (ROOT / "experiments" / "e012" / "reference-apps" / "rails" / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("AS build", dockerfile)
        self.assertIn("build-essential libpq-dev", dockerfile)
        self.assertIn("libpq5", dockerfile)
        runtime = dockerfile.split("AS runtime", 1)[1]
        self.assertIn("BUNDLE_PATH=/usr/local/bundle", runtime)
        application = (ROOT / "experiments" / "e012" / "reference-apps" / "rails" / "config" / "application.rb").read_text(encoding="utf-8")
        self.assertIn('config.autoload_paths << Rails.root.join("lib")', application)
        self.assertIn('config.eager_load_paths << Rails.root.join("lib")', application)
        self.assertIn("COPY --from=build /usr/local/bundle /usr/local/bundle", dockerfile)
        self.assertIn("COPY --from=build /app /app/", dockerfile)
        self.assertIn('CMD ["bundle", "exec", "puma", "-b", "tcp://0.0.0.0:8000"]', dockerfile)
        self.assertNotIn('"rails", "server"', dockerfile)

    def test_aspnet_core_uses_npgsql_connection_string_format(self):
        compose = (ROOT / "experiments" / "e012" / "reference-apps" / "compose.yml").read_text(encoding="utf-8")
        aspnet = compose.split("  aspnet-core:", 1)[1]
        self.assertIn('E012_DATABASE_DSN: "Host=db;Port=5432;Database=e012;Username=e012_app;Password=${E012_APP_PASSWORD:?};GSS Encryption Mode=Disable"', aspnet)
        self.assertNotIn("postgresql://", aspnet)

    def test_aspnet_authenticates_before_resource_id_parsing(self):
        program = (ROOT / "experiments" / "e012" / "reference-apps" / "aspnet-core" / "Program.cs").read_text(encoding="utf-8")
        self.assertIn('app.MapGet("/v1/items/{id}"', program)
        self.assertIn('app.MapPost("/v1/items/{id}/rebuild"', program)
        self.assertNotIn('{id:guid}', program)
        read_route = program.split('app.MapGet("/v1/items/{id}"', 1)[1]
        self.assertLess(read_route.index("PrincipalFrom(context.Request)"), read_route.index("Guid.TryParse(id, out var itemId)"))
        rebuild_route = program.split('app.MapPost("/v1/items/{id}/rebuild"', 1)[1]
        self.assertLess(rebuild_route.index("PrincipalFrom(context.Request)"), rebuild_route.index("Guid.TryParse(id, out var itemId)"))

    def test_clean_room_smoke_waits_for_committed_locks_and_checks_out_updated_head(self):
        self.assertIn("needs: [lock-generation, commit-locks]", self.smoke_job)
        self.assertIn("always()", self.smoke_job)
        self.assertIn("needs.commit-locks.outputs.lock_ready", self.smoke_job)
        self.assertIn("github.event.pull_request.head.ref || github.ref", self.smoke_job)


if __name__ == "__main__":
    unittest.main()
