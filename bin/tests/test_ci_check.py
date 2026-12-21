#!/usr/bin/env python3
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skills" / "gitlab-ci" / "scripts" / "ci_check.py"
CODEX_SCRIPT = ROOT / "codex" / "assets" / "skills" / "gitlab-ci" / "scripts" / "ci_check.py"

GOOD = """
stages: [validate, build, deploy]
validate:
  stage: validate
  script: [go test ./...]
  rules:
    - if: '$CI_PIPELINE_SOURCE == "merge_request_event"'
build_prod:
  stage: build
  script: [docker build .]
  rules:
    - if: '$CI_COMMIT_BRANCH == "prod"'
deploy_dev:
  stage: deploy
  environment: {name: dev}
  script: ['ssh -i "$DEV_SSH_PRIVATE_KEY" root@dev ./up.sh']
  rules:
    - if: '$CI_COMMIT_BRANCH == "dev"'
deploy_prod_hk:
  stage: deploy
  needs: [build_prod]
  environment: {name: prod/hk}
  resource_group: app-prod-hk
  script: ['ssh -i "$PROD_SSH_PRIVATE_KEY" root@hk ./up.sh']
  rules:
    - if: '$CI_COMMIT_BRANCH == "prod"'
      when: manual
deploy_prod_china:
  stage: deploy
  needs: [build_prod]
  environment: {name: prod/china}
  resource_group: app-prod-china
  script: ['ssh -i "$PROD_SSH_PRIVATE_KEY" root@cn ./up.sh']
  rules:
    - if: '$CI_COMMIT_BRANCH == "prod"'
      when: manual
"""

DEPLOY = """
deploy_prod:
  stage: deploy
  environment: {name: prod}
  resource_group: prod
  script: ['ssh -i "$PROD_SSH_PRIVATE_KEY" root@h ./up.sh']
"""


class Case(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)

    def write(self, text, name=".gitlab-ci.yml"):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run_script(self, *args, stdin=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args], input=stdin, capture_output=True, text=True)

    def check(self, text=None, *args, branches=("--prod", "prod", "--test", "dev")):
        if text is not None:
            self.write(text)
        return self.run_script("check", "--repo", str(self.repo), *branches, *args)

    def found(self, done):
        return {(w[0], w[1], w[2].strip("[]")) for w in (l.split(" ", 3) for l in done.stdout.splitlines())
                if w[0] in ("ERROR", "WARN", "MANUAL", "INCOMPLETE")}

    def expect(self, done, level, rule, job, code):
        self.assertIn((level, rule, job), self.found(done), done.stdout + done.stderr)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)

    def reject(self, done, rule):
        self.assertNotIn(rule, {f[1] for f in self.found(done)}, done.stdout)

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)


class TeamScenarios(Case):
    def test_correct_isolation_passes(self):
        done = self.check(GOOD)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual({f[0] for f in self.found(done)}, {"MANUAL"}, done.stdout)
        self.assertIn("RESULT PASS", done.stdout)

    def test_build_declaring_prod_environment(self):
        done = self.check(GOOD.replace("script: [docker build .]", "script: [docker build .]\n  environment: production"))
        self.expect(done, "ERROR", "build-in-prod-environment", "build_prod", 1)

    def test_build_using_prod_key(self):
        done = self.check(GOOD.replace("docker build .", 'docker build --secret "$PROD_SSH_PRIVATE_KEY" .'))
        self.expect(done, "ERROR", "build-uses-prod-key", "build_prod", 1)

    def test_protected_key_on_unprotected_branch(self):
        done = self.check("deploy_preview:\n  stage: deploy\n  environment: preview\n  script: ['ssh -i $ONLINE_SSH_PRIVATE_KEY h up']\n  only: [branches]\n")
        self.expect(done, "ERROR", "key-on-unprotected-ref", "deploy_preview", 1)

    def test_protected_key_on_named_branch_needs_human(self):
        done = self.check("deploy_uat:\n  stage: deploy\n  environment: uat\n  script: ['ssh -i $SSH_PRIVATE_KEY h up']\n  only: [uat]\n")
        self.expect(done, "MANUAL", "branch-protection", "deploy_uat", 0)

    def test_prod_deploy_without_environment(self):
        done = self.check(GOOD.replace("  environment: {name: prod/hk}\n", ""))
        self.expect(done, "ERROR", "deploy-without-environment", "deploy_prod_hk", 1)

    def test_prod_deploy_with_test_environment(self):
        done = self.check(GOOD.replace("prod/hk}", "dev}"))
        self.expect(done, "ERROR", "wrong-environment", "deploy_prod_hk", 1)

    def test_sites_swapped(self):
        done = self.check(GOOD.replace("prod/hk}", "prod/china}"))
        self.expect(done, "ERROR", "wrong-environment", "deploy_prod_hk", 1)

    def test_sites_sharing_one_environment(self):
        done = self.check(GOOD.replace("prod/hk}", "prod}").replace("prod/china}", "prod}"))
        self.expect(done, "ERROR", "shared-site-environment", "deploy_prod_hk、deploy_prod_china", 1)

    def test_registered_target_mismatch(self):
        targets = self.repo / "targets.json"
        targets.write_text(json.dumps({"deploy_prod_hk": "production/hk"}))
        done = self.check(GOOD, "--targets", str(targets))
        self.expect(done, "ERROR", "wrong-environment", "deploy_prod_hk", 1)
        targets.write_text(json.dumps({"deploy_prod_hk": "prod/hk", "deploy_prod_china": "prod/china"}))
        self.assertEqual(self.check(None, "--targets", str(targets)).returncode, 0)

    def test_unregistered_same_environment_needs_human(self):
        done = self.check(DEPLOY.replace("deploy_prod:", "deploy_prod_api:") + DEPLOY.replace("deploy_prod:", "deploy_prod_ws:"), branches=("--prod", "prod"))
        self.assertIn(("MANUAL", "shared-environment", "deploy_prod_api、deploy_prod_ws"), self.found(done), done.stdout)

    def test_feature_branch_triggers_prod(self):
        for trigger in ("", "  only: [branches]\n", "  rules:\n    - if: '$CI_COMMIT_BRANCH'\n",
                        "  rules:\n    - when: manual\n", "  except: [dev]\n",
                        "  rules:\n    - if: '$CI_COMMIT_BRANCH =~ /^feature/'\n",
                        "  rules:\n    - if: '$CI_COMMIT_BRANCH != \"dev\"'\n",
                        "  rules:\n    - changes: [src/**/*]\n"):
            with self.subTest(trigger):
                self.expect(self.check(DEPLOY + trigger), "ERROR", "prod-reachable", "deploy_prod", 1)

    def test_merge_request_triggers_prod(self):
        done = self.check(DEPLOY + "  only: [merge_requests]\n")
        self.expect(done, "ERROR", "prod-reachable", "deploy_prod", 1)

    def test_test_branch_triggers_prod(self):
        done = self.check(DEPLOY + "  only: [prod, dev]\n")
        self.expect(done, "ERROR", "prod-reachable", "deploy_prod", 1)

    def test_manual_or_skipped_is_not_success(self):
        for status, code in (("manual", 3), ("skipped", 3), ("pending", 3), ("running", 3), ("canceled", 3), ("failed", 1), ("success", 0)):
            for stdin in (json.dumps([{"name": "deploy_prod", "status": status}]),
                          f"(success) • 00m 10s\tbuild\t\tbuild_prod\n({status}) • 00m 10s\tdeploy\t\tdeploy_prod\n"):
                with self.subTest(status=status, stdin=stdin[:10]):
                    done = self.run_script("result", "--job", "deploy_prod", stdin=stdin)
                    self.assertEqual(done.returncode, code, done.stdout)
        done = self.run_script("result", "--job", "deploy_prod", stdin="[]")
        self.assertEqual(done.returncode, 3)
        self.assertIn("NOT_CREATED", done.stdout)


class ProdOnly(Case):
    def test_restricted_to_prod(self):
        for trigger in ("  only: [prod]\n  when: manual\n", "  only: {refs: [prod], changes: [src/**]}\n  when: manual\n",
                        "  rules:\n    - if: '$CI_COMMIT_BRANCH == \"prod\" && $CI_PIPELINE_SOURCE == \"push\"'\n      when: manual\n    - when: never\n",
                        "  rules:\n    - if: '($CI_COMMIT_BRANCH == \"dev\" || $CI_COMMIT_TAG) && $CI_COMMIT_BRANCH == \"prod\"'\n",
                        "  only: ['/^prod$/']\n  when: manual\n",
                        "  rules:\n    - if: '$CI_COMMIT_BRANCH == \"prod\" && $ENABLE_DEPLOY == \"1\"'\n      when: manual\n",
                        "  rules:\n    - if: '$CI_MERGE_REQUEST_ID'\n      when: never\n    - if: '$CI_COMMIT_BRANCH == \"prod\"'\n      when: manual\n"):
            with self.subTest(trigger):
                done = self.check(DEPLOY + trigger)
                self.assertEqual(done.returncode, 0, done.stdout)
                self.reject(done, "prod-reachable")

    def test_workflow_limits_job(self):
        limited = "workflow:\n  rules:\n    - if: '$CI_COMMIT_BRANCH == \"prod\"'\n"
        self.assertEqual(self.check(limited + DEPLOY).returncode, 0)

    def test_unknown_variable_is_incomplete(self):
        done = self.check(DEPLOY + "  rules:\n    - if: '$ENABLE_DEPLOY == \"1\"'\n")
        self.expect(done, "INCOMPLETE", "prod-reachable", "deploy_prod", 3)

    def test_unparsable_condition_is_incomplete(self):
        done = self.check(DEPLOY + "  rules:\n    - if: '$CI_COMMIT_BRANCH == \"prod\" &&'\n")
        self.assertEqual(done.returncode, 3, done.stdout)

    def test_yaml_variable_value_is_used(self):
        rule = "  rules:\n    - if: '$ENABLE_DEPLOY == \"1\"'\n"
        self.assertEqual(self.check('variables: {ENABLE_DEPLOY: "0"}\n' + DEPLOY + rule).returncode, 0)
        self.assertEqual(self.check('variables: {ENABLE_DEPLOY: "1"}\n' + DEPLOY + rule).returncode, 1)

    def test_tag_and_automatic_deploy_need_human(self):
        done = self.check(DEPLOY + "  only: [tags]\n")
        self.expect(done, "MANUAL", "deploy-on-tag", "deploy_prod", 0)
        done = self.check(DEPLOY + "  only: [prod]\n")
        self.expect(done, "MANUAL", "automatic-prod-deploy", "deploy_prod", 0)


class Structure(Case):
    def test_global_key(self):
        for block in ("before_script: ['ssh-add $PROD_SSH_PRIVATE_KEY']\n", "default:\n  before_script: ['ssh-add ${SSH_PRIVATE_KEY}']\n"):
            with self.subTest(block):
                self.expect(self.check(block + GOOD), "ERROR", "global-key", ".gitlab-ci.yml", 1)

    def test_template_is_expanded(self):
        done = self.check(".base:\n  stage: deploy\n  script: ['ssh -i $PROD_SSH_PRIVATE_KEY h up']\n  only: [prod]\nrun_it:\n  extends: .base\n")
        self.expect(done, "ERROR", "deploy-without-environment", "run_it", 1)
        self.assertNotIn(".base]", done.stdout)

    def test_reference_is_expanded(self):
        done = self.check(".key:\n  script: ['ssh -i $PROD_SSH_PRIVATE_KEY h up']\nrun_it:\n  stage: deploy\n  only: [prod]\n  script:\n    - !reference [.key, script]\n    - echo ok\n")
        self.expect(done, "ERROR", "deploy-without-environment", "run_it", 1)

    def test_local_include_is_read(self):
        self.write(DEPLOY.replace("  environment: {name: prod}\n", "") + "  only: [prod]\n", ".gitlab/deploy.yml")
        done = self.check("include:\n  - local: .gitlab/*.yml\nbuild:\n  script: [make]\n")
        self.expect(done, "ERROR", "deploy-without-environment", "deploy_prod", 1)

    def test_unseen_content_is_never_pass(self):
        for text, rule, where in (("include:\n  - project: a/b\n    file: x.yml\nbuild:\n  script: [make]\n", "external-include", ".gitlab-ci.yml"),
                                  ("include: https://example.com/x.yml\nbuild:\n  script: [make]\n", "external-include", ".gitlab-ci.yml"),
                                  ("child:\n  trigger: {include: x.yml}\n", "child-pipeline", "child"),
                                  (DEPLOY.replace("name: prod}", "name: $TARGET}") + "  only: [prod]\n", "environment-variable", "deploy_prod")):
            with self.subTest(rule):
                self.expect(self.check(text), "INCOMPLETE", rule, where, 3)

    def test_environment_variable_is_expanded(self):
        done = self.check('variables: {SITE: prod}\n' + DEPLOY.replace("name: prod}", "name: $SITE/hk}") + "  only: [prod]\n")
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_query_job_needs_environment_action(self):
        job = "list_prod_images:\n  stage: inspect\n  environment: {name: prod%s}\n  script: ['ssh -i $PROD_SSH_PRIVATE_KEY h images']\n  only: [prod]\nstages: [inspect]\n"
        self.expect(self.check(job % ""), "ERROR", "query-records-deployment", "list_prod_images", 1)
        done = self.check(job % ", action: prepare")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.reject(done, "no-resource-group")

    def test_needs(self):
        self.expect(self.check(DEPLOY + "  only: [prod]\n  needs: [gone]\n"), "ERROR", "missing-needs", "deploy_prod", 1)
        absent = "build_it:\n  stage: build\n  script: [make]\n  only: [dev]\n"
        self.expect(self.check(absent + DEPLOY + "  only: [prod]\n  needs: [build_it]\n"), "ERROR", "missing-needs", "deploy_prod", 1)
        done = self.check(absent + DEPLOY + "  only: [prod]\n  needs: [{job: build_it, optional: true}]\n")
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_unknown_stage(self):
        self.expect(self.check("stages: [build]\n" + DEPLOY + "  only: [prod]\n"), "ERROR", "unknown-stage", "deploy_prod", 1)

    def test_deploy_concurrency(self):
        done = self.check(DEPLOY.replace("  resource_group: prod\n", "") + "  only: [prod]\n")
        self.expect(done, "WARN", "no-resource-group", "deploy_prod", 0)
        done = self.check("default: {interruptible: true}\n" + DEPLOY + "  only: [prod]\n")
        self.expect(done, "ERROR", "interruptible-deploy", "deploy_prod", 1)

    def test_secrets(self):
        self.expect(self.check(DEPLOY + "  only: [prod]\n  after_script: ['echo $PROD_SSH_PRIVATE_KEY']\n"), "ERROR", "key-in-log", "deploy_prod", 1)
        done = self.check(DEPLOY + "  only: [prod]\n  before_script: ['echo \"$PROD_SSH_PRIVATE_KEY\" | ssh-add -']\n")
        self.assertEqual(done.returncode, 0, done.stdout)
        fake = "glpat-" + "a" * 20
        done = self.check(f"build:\n  script: ['curl -H {fake}']\n")
        self.expect(done, "ERROR", "secret-in-file", ".gitlab-ci.yml", 1)
        self.assertNotIn(fake, done.stdout)


class Conditions(Case):
    def test_file_conditions_do_not_hide_later_rules(self):
        for first in ("changes: ['docs/**']", "exists: [Dockerfile]", "if: '$CI_COMMIT_BRANCH'\n      changes: ['docs/**']"):
            with self.subTest(first):
                done = self.check(DEPLOY + f"  rules:\n    - {first}\n      when: never\n    - when: manual\n")
                self.expect(done, "ERROR", "prod-reachable", "deploy_prod", 1)

    def test_unseen_condition_before_never_is_incomplete(self):
        done = self.check(DEPLOY + "  rules:\n    - if: '$X == \"1\"'\n      when: never\n    - when: manual\n")
        self.expect(done, "INCOMPLETE", "prod-reachable", "deploy_prod", 3)

    def test_workflow_variables_change_conditions(self):
        done = self.check("variables: {DEPLOY: '0'}\nworkflow:\n  rules:\n    - if: $CI_COMMIT_BRANCH\n      variables: {DEPLOY: '1'}\n"
                          + DEPLOY + "  rules:\n    - if: '$DEPLOY == \"1\"'\n")
        self.expect(done, "ERROR", "prod-reachable", "deploy_prod", 1)

    def test_rule_variables_change_environment(self):
        job = ("publish:\n  stage: deploy\n  variables: {ENV_NAME: dev}\n  environment: {name: $ENV_NAME}\n  resource_group: x\n  script: [./deploy.sh]\n"
               "  rules:\n    - if: '$CI_COMMIT_BRANCH == \"dev\"'\n    - if: '%s'\n      variables: {ENV_NAME: prod}\n")
        self.expect(self.check(job % "$CI_COMMIT_BRANCH =~ /^feature/"), "ERROR", "prod-reachable", "publish", 1)
        done = self.check(job % '$CI_COMMIT_BRANCH == "prod"')
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_null_rules_cancel_inherited_rules(self):
        done = self.check(".b:\n  rules:\n    - if: '$CI_COMMIT_BRANCH == \"prod\"'\n" + DEPLOY + "  extends: .b\n  rules: null\n")
        self.expect(done, "ERROR", "prod-reachable", "deploy_prod", 1)

    def test_only_regex_with_project_suffix(self):
        self.expect(self.check(DEPLOY + "  only: ['/^feature.*$/@g/p']\n"), "ERROR", "prod-reachable", "deploy_prod", 1)

    def test_other_branches_tags_and_schedules_need_human(self):
        for trigger, rule in (("  only: ['/^hotfix\\/.*$/']\n", "prod-reachable"),
                              ("  rules:\n    - if: '$CI_COMMIT_BRANCH =~ /^(fix|hotfix|release)/'\n", "prod-reachable"),
                              ("  rules:\n    - if: '\"staging\" == $CI_COMMIT_BRANCH'\n", "prod-reachable"),
                              ("  rules:\n    - if: '$CI_COMMIT_TAG =~ /^v\\d+/'\n", "deploy-on-tag"),
                              ("  rules:\n    - if: '$CI_COMMIT_TAG =~ /^ship-/'\n", "condition-not-simulated"),
                              ("  only: [schedules]\n", "automatic-prod-deploy")):
            with self.subTest(trigger):
                self.expect(self.check(DEPLOY + trigger), "MANUAL", rule, "deploy_prod", 0)
        done = self.check("deploy_x:\n  stage: deploy\n  environment: x\n  script: ['ssh -i $SSH_PRIVATE_KEY h up']\n  only: [tags]\n")
        self.expect(done, "MANUAL", "branch-protection", "deploy_x", 0)

    def test_missing_test_branch_is_not_a_pass(self):
        self.expect(self.check(GOOD, branches=("--prod", "prod")), "INCOMPLETE", "no-test-branch", ".gitlab-ci.yml", 3)
        self.assertEqual(self.check(GOOD, branches=("--prod", "prod", "--no-test")).returncode, 0)


class Classification(Case):
    def test_prod_environment_is_checked_for_any_job(self):
        for job in ("up_site: {stage: up, environment: {name: production}, script: [./up.sh]}\nstages: [up]\n",
                    "up_site: {stage: k8s, environment: production, script: ['kubectl -n prod apply -f k8s/']}\nstages: [k8s]\n"):
            with self.subTest(job):
                self.expect(self.check(job), "ERROR", "prod-reachable", "up_site", 1)

    def test_deploy_on_prod_branch_needs_environment(self):
        for job in ("stage: build, script: ['bash deploy/prod.sh']", "stage: deploy, script: ['ssh -i $DEPLOY_KEY root@h ./up.sh']",
                    "stage: deploy, script: ['kubectl -n $NS set image deployment/x x=$TAG']", "stage: deploy, script: ['helm --kube-context x upgrade x .']",
                    "stage: deploy, script: ['if ! timeout 60 ssh h ./up.sh; then exit 1; fi']"):
            with self.subTest(job):
                self.expect(self.check("site: {%s, only: [prod, dev]}\n" % job), "ERROR", "deploy-without-environment", "site", 1)
        self.expect(self.check("部署正式站: {stage: 部署, script: [./up.sh], only: [prod]}\nstages: [部署]\n"), "ERROR", "deploy-without-environment", "部署正式站", 1)

    def test_deploy_without_environment_on_tag_or_manual_pipeline(self):
        job = "site: {stage: deploy, script: ['ssh -i $DEPLOY_KEY h ./up.sh'], %s}\n"
        self.expect(self.check(job % "only: [tags]"), "MANUAL", "deploy-without-environment", "site", 0)
        manual = "rules: [{if: '$CI_COMMIT_BRANCH == \"prod\" && $CI_PIPELINE_SOURCE == \"web\"'}]"
        self.expect(self.check(job % manual), "ERROR", "deploy-without-environment", "site", 1)

    def test_ssh_words_do_not_turn_build_into_deploy(self):
        for script in ("mkdir -p ~/.ssh", "docker build --ssh default .", "docker build -f deploy/Dockerfile .", "bash deploy/build.sh"):
            job = "build_prod:\n  stage: build\n  script: ['%s']\n  only: [prod]\n" % script
            with self.subTest(script):
                done = self.check(job)
                self.assertEqual(done.returncode, 0, done.stdout)
                self.expect(self.check(job + "  environment: production\n"), "ERROR", "build-in-prod-environment", "build_prod", 1)
        done = self.check("build_prod: {stage: build, script: ['docker build --ssh default=$PROD_SSH_PRIVATE_KEY .'], only: [prod]}\n")
        self.expect(done, "ERROR", "build-uses-prod-key", "build_prod", 1)

    def test_verification_may_use_prod_environment(self):
        job = "stages: [verify]\nverify_prod:\n  stage: verify\n  environment: {name: prod%s}\n  script: ['curl -f https://x/health']\n  only: [prod]\n"
        self.assertEqual(self.check(job % ", action: verify").returncode, 0)
        self.expect(self.check(job % ""), "ERROR", "build-in-prod-environment", "verify_prod", 1)
        done = self.check(DEPLOY.replace("name: prod}", "name: prod, action: access}") + "  only: [prod]\n")
        self.expect(done, "MANUAL", "deploy-with-query-action", "deploy_prod", 0)

    def test_correct_jobs_are_not_flagged(self):
        for job in ("deploy_pre_prod: {stage: deploy, environment: pre-prod, script: ['ssh -i $DEV_KEY h up'], only: [dev]}\n",
                    "deploy_staging: {stage: deploy, environment: staging, script: ['ssh -i $NON_PROD_SSH_KEY h up'], only: [dev]}\n",
                    "notify_prod: {stage: deploy, script: ['curl https://chat'], only: [prod]}\n",
                    "semantic_release: {stage: release, script: [semantic-release], only: [prod]}\nstages: [release]\n"):
            with self.subTest(job):
                done = self.check(job)
                self.assertEqual(done.returncode, 0, done.stdout)

    def test_unknown_job_on_prod_is_listed(self):
        done = self.check("site_prod: {stage: deploy, script: [./up.sh], only: [prod]}\n")
        self.expect(done, "MANUAL", "unclassified-job", ".gitlab-ci.yml", 0)
        self.assertIn("site_prod", done.stdout)

    def test_registered_job_is_compared_whatever_it_looks_like(self):
        targets = self.repo / "targets.json"
        targets.write_text(json.dumps({"site_hk": "prod/hk"}))
        for environment in ("environment: {name: prod/china}, ", ""):
            with self.subTest(environment):
                done = self.check("site_hk: {stage: deploy, %sscript: [./up.sh], only: [prod]}\n" % environment, "--targets", str(targets))
                self.expect(done, "ERROR", "wrong-environment", "site_hk", 1)


class NothingIsSilent(Case):
    def test_unknown_jobs_are_listed_whatever_triggers_them(self):
        job = "stages: [release, deploy, test]\n%s: {stage: %s, script: [./up.sh], %s}\n"
        for name, stage, trigger in (("release_prod", "release", "only: [tags]"), ("publish", "release", "rules: [{if: $CI_COMMIT_TAG, when: manual}]"),
                                     ("release_prod", "release", "only: ['/^release\\/.*$/']"), ("release_prod", "release", "only: [merge_requests]"),
                                     ("release_prod", "release", "environment: dev, only: [prod], when: manual"), ("x", "release", "only: ['/^ship-/']"),
                                     ("build_and_deploy_prod", "deploy", "only: [prod]"), ("check_it", "deploy", "only: [triggers]")):
            with self.subTest(name + trigger):
                done = self.check(job % (name, stage, trigger))
                self.expect(done, "MANUAL", "unclassified-job", ".gitlab-ci.yml", 0)
                self.assertIn(name, done.stdout)
        self.reject(self.check(job % ("x", "test", "only: [dev]")), "unclassified-job")
        done = self.check("deploy_dev: {stage: deploy, script: ['ssh h up'], only: [dev]}\n")
        self.assertEqual(self.found(done), set(), done.stdout)

    def test_deploy_without_environment_whatever_triggers_it(self):
        job = "site: {stage: deploy, script: ['%s'], %s}\n"
        for trigger in ("only: ['/^release\\/.*$/']", "rules: [{if: '$CI_COMMIT_BRANCH == \"hotfix\"', when: manual}]", "only: ['/^ship-/']",
                        "rules: [{if: '$CI_MERGE_REQUEST_SOURCE_BRANCH_NAME == \"hotfix\"'}]"):
            with self.subTest(trigger):
                self.expect(self.check(job % ("ssh h up", trigger)), "MANUAL", "deploy-without-environment", "site", 0)
        self.expect(self.check(job % ("ssh h up", "only: [triggers]")), "ERROR", "deploy-without-environment", "site", 1)
        for script in ("ansible-playbook x.yml", "make deploy", "docker --context prod compose up -d", "terraform apply -auto-approve"):
            with self.subTest(script):
                self.expect(self.check(job % (script, "only: [prod, dev]")), "ERROR", "deploy-without-environment", "site", 1)

    def test_workflow_conditions_are_simulated(self):
        workflow = "workflow: {rules: [{if: '$CI_COMMIT_BRANCH == \"prod\"'}, {if: '%s'}]}\n"
        done = self.check(workflow % '$CI_COMMIT_BRANCH == "staging"' + DEPLOY + "  when: manual\n")
        self.expect(done, "MANUAL", "prod-reachable", "deploy_prod", 0)
        self.assertIn("staging", done.stdout)
        done = self.check(workflow % "$CI_COMMIT_BRANCH =~ /^(prod|uat-)/" + DEPLOY + "  when: manual\n")
        self.expect(done, "MANUAL", "condition-not-simulated", "deploy_prod", 0)
        self.assertIn("/^uat-/", done.stdout)

    def test_other_sources_are_simulated(self):
        for trigger in ("  only: [triggers, api]\n", "  rules: [{if: '$CI_PIPELINE_SOURCE == \"schedule\" && $CI_COMMIT_BRANCH != \"prod\"'}]\n",
                        "  rules: [{if: '$CI_MERGE_REQUEST_SOURCE_BRANCH_NAME =~ /^release\\//'}]\n"):
            with self.subTest(trigger):
                self.expect(self.check(DEPLOY + trigger), "MANUAL", "prod-reachable", "deploy_prod", 0)
        done = self.check(DEPLOY + "  rules: [{if: '$CI_COMMIT_BRANCH =~ /^feature/ && $CI_PIPELINE_SOURCE == \"web\"'}]\n")
        self.expect(done, "ERROR", "prod-reachable", "deploy_prod", 1)

    def test_needs_with_unseen_workflow_condition(self):
        done = self.check("workflow:\n  rules:\n    - if: $CI_COMMIT_BRANCH && $CI_OPEN_MERGE_REQUESTS\n      when: never\n    - if: $CI_COMMIT_BRANCH\n"
                          "build_it: {stage: build, script: [make], only: [dev]}\n" + DEPLOY + "  only: [prod]\n  needs: [build_it]\n")
        self.expect(done, "MANUAL", "missing-needs", "deploy_prod", 0)

    def test_mixed_environment_names(self):
        for hk, china in (("production/hk", "prod/china"), ("prod", "prod/china")):
            with self.subTest(hk):
                done = self.check(GOOD.replace("prod/hk}", hk + "}").replace("prod/china}", china + "}"))
                self.assertIn("mixed-environment-names", done.stdout)
        self.reject(self.check(GOOD), "mixed-environment-names")


class Precision(Case):
    def test_environment_and_key_follow_the_rule(self):
        job = ("deploy_site:\n  stage: deploy\n  environment: {name: $ENV_NAME}\n  resource_group: $ENV_NAME\n  script: ['ssh -i $KEY h up']\n  rules:\n"
               "    - if: '$CI_COMMIT_BRANCH == \"dev\"'\n      variables: {ENV_NAME: dev, KEY: %s}\n"
               "    - if: '$CI_COMMIT_BRANCH == \"prod\"'\n      variables: {ENV_NAME: prod, KEY: $PROD_SSH_PRIVATE_KEY}\n      when: manual\n")
        done = self.check(job % "$DEV_SSH_KEY")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.expect(self.check(job % "$PROD_SSH_PRIVATE_KEY"), "ERROR", "wrong-environment", "deploy_site", 1)

    def test_harmless_commands(self):
        for script in ("helm plugin install x", "kubectl apply --dry-run=client -f k8s/", "aws s3 cp x s3://cache/x"):
            with self.subTest(script):
                done = self.check("build_it: {stage: build, script: ['%s'], only: [prod, dev]}\n" % script)
                self.assertEqual(done.returncode, 0, done.stdout)
        self.expect(self.check("site: {stage: up, script: ['aws s3 sync dist s3://site'], only: [prod]}\nstages: [up]\n"), "ERROR", "deploy-without-environment", "site", 1)

    def test_sourcing_a_deploy_file_is_still_a_build(self):
        done = self.check("build_prod: {stage: build, environment: production, script: ['source deploy/env.sh', 'docker build .'], only: [prod]}\n")
        self.expect(done, "ERROR", "build-in-prod-environment", "build_prod", 1)

    def test_key_name_is_not_its_value(self):
        done = self.check(DEPLOY + "  only: [prod]\n  before_script: ['if [ -z x ]; then echo \"\\$PROD_SSH_PRIVATE_KEY is empty\"; fi']\n")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.expect(self.check(DEPLOY + "  only: [prod]\n  before_script: ['{ echo $PROD_SSH_PRIVATE_KEY; }']\n"), "ERROR", "key-in-log", "deploy_prod", 1)

    def test_matrix_and_inputs(self):
        matrix = DEPLOY.replace("name: prod}", "name: $SITE}") + "  variables: {SITE: dev}\n  parallel: {matrix: [{SITE: [prod/hk, prod/china]}]}\n"
        done = self.check(matrix + "  only: [prod]\n")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.expect(self.check(matrix + "  only: [branches]\n"), "ERROR", "prod-reachable", "deploy_prod", 1)
        self.expect(self.check("a: {stage: '$[[ inputs.stage ]]', script: [make]}\n"), "INCOMPLETE", "component-input", "a", 3)

    def test_tier_and_inherit(self):
        tier = "up: {stage: deploy, environment: {name: live, deployment_tier: production}, script: [./up.sh]}\n"
        self.expect(self.check(tier), "ERROR", "prod-reachable", "up", 1)
        job = "variables: {SITE: prod}\n" + DEPLOY.replace("name: prod}", "name: $SITE}") + "  only: [prod]\n"
        self.assertEqual(self.check(job).returncode, 0)
        self.expect(self.check(job + "  inherit: {variables: false}\n"), "INCOMPLETE", "environment-variable", "deploy_prod", 3)
        job = "default: {interruptible: true}\n" + DEPLOY + "  only: [prod]\n  inherit: {default: %s}\n"
        self.assertEqual(self.check(job % "false").returncode, 0)
        self.expect(self.check(job % "[interruptible]"), "ERROR", "interruptible-deploy", "deploy_prod", 1)


class Keys(Case):
    def test_renamed_key_is_followed(self):
        done = self.check("variables: {A: $PROD_SSH_PRIVATE_KEY, DEPLOY_KEY: $A}\nbuild_it: {stage: build, script: ['ssh-add $DEPLOY_KEY']}\n")
        self.expect(done, "ERROR", "global-key", ".gitlab-ci.yml", 1)
        self.assertIn(("ERROR", "build-uses-prod-key", "build_it"), self.found(done), done.stdout)

    def test_key_in_hooks_printenv_and_kubeconfig(self):
        self.expect(self.check("default: {hooks: {pre_get_sources_script: ['ssh-add $PROD_SSH_PRIVATE_KEY']}}\n" + GOOD), "ERROR", "global-key", ".gitlab-ci.yml", 1)
        for script in ("printenv PROD_SSH_PRIVATE_KEY | ssh-add -", "kubectl --kubeconfig $PROD_KUBECONFIG version"):
            with self.subTest(script):
                self.expect(self.check(f"build_it: {{stage: build, script: ['{script}']}}\n"), "ERROR", "build-uses-prod-key", "build_it", 1)

    def test_printing_a_key(self):
        for script, bad in (("true && echo $PROD_SSH_PRIVATE_KEY", True), ("cat $PROD_SSH_PRIVATE_KEY", True), ("printenv PROD_SSH_PRIVATE_KEY", True),
                            ("cat $PROD_SSH_PRIVATE_KEY | ssh-add -", False), ("echo ${PROD_SSH_PRIVATE_KEY:+set}", False), ("echo ${#PROD_SSH_PRIVATE_KEY}", False)):
            with self.subTest(script):
                done = self.check(DEPLOY + "  only: [prod]\n  before_script: ['%s']\n" % script)
                self.assertEqual(done.returncode, int(bad), done.stdout)

    def test_literal_password_in_variables(self):
        self.expect(self.check("variables: {PROD_DB_PASSWORD: hunter2xyz}\n" + GOOD), "ERROR", "secret-in-file", ".gitlab-ci.yml", 1)
        done = self.check("variables: {MYSQL_ROOT_PASSWORD: '0000'}\n" + GOOD)
        self.expect(done, "MANUAL", "secret-in-file", ".gitlab-ci.yml", 0)
        self.assertNotIn("0000", done.stdout)


class Includes(Case):
    def test_external_definitions_are_incomplete(self):
        external = "include: [{project: a/b, file: x.yml}]\n"
        for job, rule in (("build: {stage: far, script: [make]}\n", "unknown-stage"), ("build: {script: [make], needs: [far]}\n", "missing-needs"),
                          ("far: {variables: {A: b}}\n", "no-script"), ("build: {extends: .far, script: [make]}\n", "external-base")):
            with self.subTest(rule):
                self.expect(self.check(external + job), "INCOMPLETE", rule, job.split(":")[0], 3)
        done = self.check(external + "x: {extends: .far}\n" + DEPLOY)
        self.expect(done, "ERROR", "prod-reachable", "deploy_prod", 1)

    def test_conditional_include_is_incomplete(self):
        self.write("deploy_prod: {only: [prod]}\n", "b.yml")
        done = self.check("include:\n  - local: b.yml\n    rules: [{if: '$CI_COMMIT_BRANCH == \"prod\"'}]\n" + DEPLOY + "  only: [prod]\n")
        self.expect(done, "INCOMPLETE", "conditional-include", ".gitlab-ci.yml", 3)

    def test_needs_that_may_be_absent(self):
        maybe = "build_it:\n  stage: build\n  script: [make]\n  rules: [{changes: [src/**]}]\n"
        self.expect(self.check(maybe + DEPLOY + "  only: [prod]\n  needs: [build_it]\n"), "MANUAL", "missing-needs", "deploy_prod", 0)

    def test_numeric_job_name(self):
        self.assertEqual(self.check("123: {script: [make]}\n").returncode, 0)


class Results(Case):
    def result(self, stdin, job="deploy_prod"):
        return self.run_script("result", "--job", job, stdin=stdin)

    def test_names_are_matched_whole(self):
        lines = "(running) • 01m 02s\tdeploy\t\tdeploy_prod\n(success) • 00m 10s\tcheck\t\tdry run deploy_prod\n(success) • 1s\tdeploy\t\tdeploy: [hk]\n"
        self.assertEqual(self.result(lines).returncode, 3)
        self.assertEqual(self.result(lines, "deploy: [hk]").returncode, 0)

    def test_unreadable_input_is_not_a_result(self):
        for text in ("success rate too low, not running deploy_prod\n", "", '{"message": "401 Unauthorized"}'):
            with self.subTest(text):
                self.assertEqual(self.result(text).returncode, 2)

    def test_latest_retry_wins(self):
        retried = [{"id": 2, "name": "deploy_prod", "status": "failed"}, {"id": 1, "name": "deploy_prod", "status": "success"}]
        self.assertEqual(self.result(json.dumps(retried)).returncode, 1)
        self.assertEqual(self.result("(failed) • 1s\tdeploy\t\tdeploy_prod\n(success) • 1s\tdeploy\t\tdeploy_prod\n").returncode, 2)


class CommandLine(Case):
    def test_unknown_branches_are_not_guessed(self):
        self.write(GOOD)
        done = self.check(branches=())
        self.assertEqual(done.returncode, 2)
        self.assertIn("CANNOT_CHECK", done.stdout)

    def test_branches_come_from_policy(self):
        self.write(GOOD)
        self.git("init", "-q")
        policy = self.repo / "policy.json"
        policy.write_text(json.dumps({"repos": {"git.example.com/team/app": {"prod": "prod", "test": "dev"}}}))
        for url in ("git@git.example.com:team/app.git", "https://u@git.example.com/team/app.git", "ssh://git@git.example.com:22/team/app.git"):
            with self.subTest(url):
                self.git("config", "remote.origin.url", url)
                done = self.check(branches=("--policy", str(policy)))
                self.assertIn("正式分支 prod，測試分支 dev", done.stdout)

    def test_invalid_files(self):
        for text in ("a: [", "- list", "a:\n  extends: .gone\n  script: [x]\n", ".a:\n  extends: .b\n.b:\n  extends: .a\nc:\n  extends: .a\n  script: [x]\n"):
            with self.subTest(text):
                self.assertEqual(self.check(text).returncode, 2)
        (self.repo / ".gitlab-ci.yml").unlink()
        self.assertEqual(self.check().returncode, 2)

    def test_base_separates_existing_problems(self):
        old = DEPLOY.replace("  environment: {name: prod}\n", "") + "  only: [prod]\n"
        self.write(old)
        self.git("init", "-q")
        self.git("add", ".gitlab-ci.yml")
        self.git("commit", "-qm", "x")
        done = self.check(old + "build:\n  script: [make]\n", "--base", "HEAD")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("ERROR(既有) deploy-without-environment", done.stdout)
        self.assertIn("既有問題 1", done.stdout)
        done = self.check(old + "build:\n  script: [make]\n  environment: prod\n", "--base", "HEAD")
        self.expect(done, "ERROR", "build-in-prod-environment", "build", 1)

    def test_base_does_not_hide_new_problems_of_the_same_kind(self):
        first, second = "glpat-" + "a" * 20, "glpat-" + "b" * 20
        manual = DEPLOY + "  when: manual\n"
        base = "include: ci/*.yml\nbuild: {script: ['curl %s']}\n" % first
        self.write(base + manual)
        self.write(DEPLOY.replace("deploy_prod:", "deploy_sub:"), "ci/sub/d.yml")
        self.write("lint: {script: [make]}\n", "ci/a.yml")
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "x")
        for text, rule, where in ((base.replace("curl", f"curl {second}") + manual, "secret-in-file", ".gitlab-ci.yml"),
                                  (base + DEPLOY, "prod-reachable", "deploy_prod"),
                                  (base.replace("ci/*.yml", "ci/**/*.yml") + manual, "prod-reachable", "deploy_sub")):
            with self.subTest(where + rule):
                self.expect(self.check(text, "--base", "HEAD"), "ERROR", rule, where, 1)
        self.assertEqual(self.check(base + manual, "--base", "HEAD").returncode, 0)

    def test_codex_copy_is_identical(self):
        self.assertEqual(SCRIPT.read_bytes(), CODEX_SCRIPT.read_bytes())


if __name__ == "__main__":
    unittest.main()
