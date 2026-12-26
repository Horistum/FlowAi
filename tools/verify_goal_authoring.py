# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Exercise the installed text entry point with a bounded deterministic peer and the real compiler."""
import copy
import json
import os
from pathlib import Path
import subprocess

from authoring_host.contracts import canonical, loads, read, require


def verify(root, cli, work, config, sequence, counter):
    author = cli.with_name("flow-author")
    config_file = work / "goal-provider.json"
    config_file.write_bytes(canonical(config))

    def run(expected, *args):
        outcome = subprocess.run([str(author), *map(str, args)], cwd=work, capture_output=True, text=True,
                                 timeout=180)
        require(outcome.returncode == expected,
                f"Goal command returned {outcome.returncode}, expected {expected}: {outcome.stderr} {outcome.stdout[:1200]}")
        return json.loads(outcome.stdout) if expected in (0, 3, 4) else None

    verify_independent_scenarios(root, cli, work, config_file, sequence)

    verify_recovery_revision(run, root, work, config_file, sequence, counter)

    from verify_infrastructure_goals import verify as verify_infrastructure
    scope_work = work / "infrastructure-goals"
    scope_work.mkdir()
    verify_infrastructure(root, cli, scope_work, config, sequence, counter)
    deployment = loads(read(root / "examples/proposals/faithful.json"))
    retirement = loads(read(root / "examples/system-automation/environment-retirement.proposal.json"))
    structured = root / "conformance/structured-authoring/maintenance-window.proposal.json"
    for name, source, criteria in (
        ("deploy", deployment, "examples/proposals/reviewed-requirements.json"),
        ("retire", retirement, "examples/system-automation/environment-retirement.requirements.json"),
        ("maintenance", loads(read(structured)), "conformance/structured-authoring/maintenance-window.requirements.json")
    ):
        goal = source["request"]["userText"]
        sequence([source])
        folder = work / name
        args = ["plan", goal, "--config", config_file, "--out", folder]
        plan = run(3, *args)
        require(plan["goal"] == goal and plan["status"] == "plan-ready-for-review" and
                plan["requestFidelity"] == "unassessed" and Path(plan["planFile"]).is_file() and
                plan["targetDisposition"] == "not-requested", "Unexpected goal-only review")
        require(plan["candidateIntent"] == source["response"]["normalizedIntent"], "Proposal changed during review")
        payload = loads(read(folder / "attempt-000/provider-request.json"))
        require(payload["input"]["request"] == source["request"], "Original goal changed before dispatch")
        # Check parameters, dependencies and prohibited operations on the exact retained plan,
        # using independent criteria after authoring and without calling the provider again.
        review_dir = work / (name + "-review")
        subprocess.run([str(cli), "proposal", plan["proposalFile"], "--requirements", str(root / criteria),
                        "--out", str(review_dir)], cwd=work, check=True, stdout=subprocess.DEVNULL)
        review = loads(read(review_dir / "proposal-review.json"))
        require(review["requestFidelity"] == "requirements-satisfied" and
                review["graphDigest"] == loads(read(plan["reviewFile"]))["graphDigest"] and
                counter.read_text() == "1", "Independent review did not bind the original plan")

    # Both positive and negative checks use the ordinary installed reader on the saved graph.
    folder = work / "deploy"
    original_state = read(folder / "state.json")
    for flags, code, text in (
        (["--expect", "DEPLOY", "environment=staging", "--expect", "VERIFY", "resource=payments",
          "--in-order", "--forbid", "CHECKOUT"], 0, "SATISFIED order:"),
        (["--expect", "VERIFY", "resource=payments", "--expect", "DEPLOY", "--in-order"], 4, "VIOLATED order:"),
        (["--expect", "VERIFY", "resource=another", "--forbid", "DEPLOY"], 4, "VIOLATED excluded operation: DEPLOY"),
        (["--expect", "BACKUP", "typo=payments"], 2, "catalog parameter"),
    ):
        result = subprocess.run([str(author), "check", "--run", str(folder), *flags],
                                capture_output=True, text=True, cwd=work, timeout=180)
        require(result.returncode == code and text in result.stdout + result.stderr, "Unexpected saved-plan check result")
    require(counter.read_text() == "1" and read(folder / "state.json") == original_state,
            "Checking expectations replayed or modified a session")

    # Selecting a target later must preserve the reviewed graph. The existing-image
    # fixture currently has no authorized executable Jenkins rendering.
    target_dir = work / "selected-target"
    deployed = work / "deploy" / "attempt-000"
    materialized = subprocess.run([str(cli), "proposal", str(deployed / "proposal.json"),
                                  "--target", "jenkins", "--render", "--out", str(target_dir)],
                                 cwd=work, stdout=subprocess.DEVNULL)
    selected = loads(read(target_dir / "proposal-review.json"))
    require(materialized.returncode == selected["exitCode"] == 3 and selected["stage"] == "MATERIALIZATION" and
            selected["target"] == "jenkins" and selected["renderAuthorized"] is False and
            selected["graphDigest"] == loads(read(deployed / "review/proposal-review.json"))["graphDigest"] and
            counter.read_text() == "1", "Target selection bypassed review or changed the plan")

    # A wrong but compilable provider candidate must fail the caller's independent constraint.
    wrong = copy.deepcopy(retirement)
    steps = wrong["response"]["normalizedIntent"]["workflows"][0]["steps"]
    next(s for s in steps if s["id"] == "remove-network")["params"]["target"] = "shared-network"
    sequence([wrong])
    blocked = run(4, "plan", retirement["request"]["userText"], "--config", config_file,
                  "--requirements", root / "examples/system-automation/environment-retirement.requirements.json",
                  "--target", "jenkins", "--render", "--out", work / "unsafe-retirement")
    require(blocked["status"] == "fidelity-violation" and blocked["targetDisposition"] == "withheld-for-fidelity",
            "A shared resource removal escaped independent review")

    ambiguous = copy.deepcopy(deployment)
    question = "Which environment should receive the existing image?"
    goal = deployment["request"]["userText"].replace(" to staging", "")
    ambiguous["response"]["report"]["openQuestions"] = [
        {"id": "environment", "question": question, "field": "environment", "severity": "REQUIRED"}]
    del ambiguous["response"]["normalizedIntent"]["workflows"][0]["steps"][1]["params"]["environment"]
    sequence([ambiguous, deployment])
    folder = work / "clarify-goal"
    result = run(3, "plan", goal, "--config", config_file, "--out", folder)
    require(result["status"] == "awaiting-user" and result["questions"] == [{"id": "1:question-0", "question": question}],
            "Goal did not surface the missing decision")
    run(2, "answer", "--run", folder, "--reviewer", "operator", "--answer", "wrong-id", "staging")
    require(counter.read_text() == "1", "Invalid answer spent provider quota")
    finished = run(3, "answer", "--run", folder, "--reviewer", "operator", "--answer", "1:question-0", "staging")
    payload = loads(read(folder / "attempt-001/provider-request.json"))["input"]
    require(finished["status"] == "plan-ready-for-review" and payload["request"]["userText"] == goal and
            payload["userAnswers"] == [{"id": "1:question-0", "question": question, "answer": "staging"}] and counter.read_text() == "2",
            "A continuation lost the original goal or explicit answer")
    forbidden = work / "premature-target"
    run(2, "plan", goal, "--config", config_file, "--out", forbidden, "--target", "jenkins", "--render")
    require(not forbidden.exists() and counter.read_text() == "2", "Unreviewed target request spent quota")

    catalog = loads(read(work / "deploy/attempt-000/provider-request.json"))["input"]["capabilityCatalog"]
    operations = {entry["capability"]: entry for entry in catalog}
    require(operations["DATA_SYNC"]["requiredParams"] == ["source", "destination"]
            and "resource" in operations["VERIFY"]["optionalParams"]
            and "system" in operations["VERIFY"]["bindingOnlyParams"],
            "Installed provider request must carry the executable catalog and binding restrictions")
    verify_source_goal(run, work, config_file, root, author, sequence, counter)
    verify_binding_draft(run, work, config, author, sequence, counter)
    verify_export(run, work, config_file, root, author, sequence, counter)
    verify_dialogue(run, work, config_file, structured, sequence, counter)
    verify_conversation(author, work, config_file, structured, sequence, counter)


def verify_recovery_revision(run, root, work, config_file, sequence, counter):
    # Compilable graph with the promised approval and backup mentioned only in the narrative.
    recovery = loads(read(root / "examples/system-automation/data-recovery-rehearsal.proposal.json"))
    incomplete = copy.deepcopy(recovery)
    steps = incomplete["response"]["normalizedIntent"]["workflows"][0]["steps"]
    steps.pop(1)
    steps[1]["requires"] = ["backup"]
    steps[1]["params"]["recoveryPoint"] = "previous-night"
    incomplete["response"]["report"]["explanation"] = ["After manual approval, restore from this run's new backup."]
    sequence([incomplete, recovery, recovery])
    session = work / "reviewed-recovery-revision"
    criteria = root / "examples/system-automation/data-recovery-rehearsal.requirements.json"
    draft = run(3, "plan", recovery["request"]["userText"], "--config", config_file, "--out", session)
    failed = run(4, "check", "--run", session, "--requirements", criteria, "--json")
    unmet = {r["id"] for r in failed["requirements"] if r["state"] != "SATISFIED"}
    require({"approval-before-restore", "restore-backup"} <= unmet and counter.read_text() == "1"
            and failed["unmetChecks"]["restore-backup"]["parameter"] == "recoveryPoint",
            "Narrative approval or a literal backup reference passed independent review")
    note = "Put the approval in the graph and connect the restore input to this run's backup."
    fixed = run(0, "revise", "--run", session, "--reviewer", "recovery-operator", "--feedback", note,
                "--graph-digest", draft["graphDigest"], "--requirements", criteria)
    require(fixed["status"] == "accepted" and fixed["reviewerRevisions"] == 1 and fixed["graphDigest"] != draft["graphDigest"]
            and fixed["requestFidelity"] == "requirements-satisfied" and not fixed["renderAuthorized"]
            and counter.read_text() == "2", "Revision lost its independent graph review or produced a target")
    payload = loads(read(session / "attempt-001/provider-request.json"))
    require(payload["input"]["request"] == recovery["request"] and payload["input"]["compilerFeedback"] is None
            and payload["input"]["userAnswers"][-1]["answer"] == note
            and all(identifier not in str(payload) for identifier in ("approval-before-restore", "recovery-operator")),
            "Revision exposed private criteria or omitted the reviewer's correction")
    repeated = run(4, "revise", "--run", session, "--reviewer", "recovery-operator",
                   "--feedback", "Add another verification after the migration.")
    require(repeated["status"] == "revision-unchanged", "An ignored graph correction was reported as completed")
    checked = run(0, "check", "--run", session, "--json")
    require(checked["sessionStatus"] == "revision-unchanged" and checked["state"] == "REQUIREMENTS_SATISFIED"
            and checked["graphDigest"] == fixed["graphDigest"] and counter.read_text() == "3",
            "Rechecking the unchanged candidate lost the outstanding revision or replayed it")
    target = work / "ignored-revision-target"
    run(2, "export", "--run", session, "--target", "jenkins", "--out", target)
    require(not target.exists(), "An unresolved revision published a target file")


def verify_source_goal(run, work, config, root, author, sequence, counter):
    repo = "https://github.com/stone-lab/north-ridge.git"
    branch = "basalt-31"
    goal = f"Give me a Jenkinsfile containing one Git checkout. The source is {repo} and the branch is {branch}."
    example = loads(read(root / "examples/proposals/accepted.json"))
    intent = example["response"]["normalizedIntent"]
    del intent["inputs"]
    steps = intent["workflows"][0]["steps"]
    extra = steps.pop()
    extra["params"]["image"] = "example/reference:build"
    params = steps[0]["params"]
    params.update(url=repo, branch=branch)
    sequence([example])
    folder = work / "source-checkout"
    plan = run(0, "plan", goal, "--out", folder, "--config", config)
    captured = loads(read(folder / "requirements-0.json"))
    reviewed = loads(read(folder / "contracts.json"))
    require(reviewed.get("sourceTarget") == "jenkins" and not plan.get("target"),
            "The portable preview must retain the original renderer identity without selecting it")
    public = loads(read(folder / "attempt-000/provider-request.json"))["input"]
    require(plan["sourceGoalReview"] == {"state": "REQUIREMENTS_SATISFIED", "unmet": []}
            and public["sourceOperation"]["parameters"] == {"branch": branch, "url": repo}
            and captured["request"] == public["request"] and captured["origin"] == "SOURCE_DECLARED"
            and "checkout-scope" not in json.dumps(public), "Source facts or provenance changed before dispatch")

    def export(output, *args, expected, message):
        result = subprocess.run([str(author), "export", "--out", str(output), *map(str, args)],
                                cwd=work, capture_output=True, text=True, timeout=180)
        require(result.returncode == expected and message in result.stdout + result.stderr and
                output.exists() == (expected == 0), f"Unexpected source export: {result.stdout} {result.stderr}")

    output = work / "source-output"
    export(output, "--run", folder, expected=0, message="Target file:")
    artifact = (output / "Jenkinsfile").read_text()
    require("skipDefaultCheckout()" in artifact and artifact.count("git branch:") == 1 and f"git branch: '{branch}', url: '{repo}'" in artifact,
            "Export lost the source checkout or included another checkout")
    export(work / "wrong-target", "--run", folder, "--target", "github-actions", expected=2,
           message="PROPOSAL_TARGET_CONFLICT")
    export(work / "conflicting-extra-check", "--run", folder, "--expect", "CHECKOUT", "branch=main",
           expected=4, message="VIOLATED")
    original = loads(read(plan["proposalFile"]))
    actions = copy.deepcopy(original)
    actions["request"]["userText"] = f"Prepare a GitHub Actions workflow that checks out {repo} at branch {branch}."
    actions_file = work / "source-actions.json"
    actions_file.write_bytes(canonical(actions))
    actions_target = work / "source-actions-output"
    export(actions_target, "--proposal", actions_file, expected=0, message="Target file:")
    workflow = (actions_target / "github-actions.yml").read_text()
    require(workflow.count('uses: "actions/checkout@') == 1 and 'repository: "stone-lab/north-ridge"' in workflow
            and f'ref: "{branch}"' in workflow, "GitHub Actions lost the original repository or branch")
    for mutation, obligation in (("omitted", "checkout-branch"), ("replaced", "checkout-branch"),
                                 ("other-url", "checkout-url"), ("extra-step", "checkout-scope"),
                                 ("scheduled", "checkout-scope"), ("required-input", "checkout-scope")):
        mutated = copy.deepcopy(original)
        changed = mutated["response"]["normalizedIntent"]["workflows"][0]["steps"]
        if mutation == "omitted":
            del changed[0]["params"]["branch"]
        elif mutation == "replaced":
            changed[0]["params"]["branch"] = "main"
        elif mutation == "other-url":
            changed[0]["params"]["url"] = "https://github.com/stone-lab/other.git"
        elif mutation == "extra-step":
            changed.append(extra)
        elif mutation == "scheduled":
            workflow = mutated["response"]["normalizedIntent"]["workflows"][0]["name"]
            mutated["response"]["normalizedIntent"]["triggers"] = [
                {"id": "nightly", "type": "SCHEDULE", "workflows": [workflow],
                 "schedule": {"kind": "CRON", "expression": "0 2 * * *", "timezone": "UTC"}}]
        else:
            mutated["response"]["normalizedIntent"]["inputs"] = [{"name": "ticket", "type": "text", "required": True}]
        proposal = work / f"{mutation}.json"
        proposal.write_bytes(canonical(mutated))
        export(work / f"blocked-{mutation}", "--proposal", proposal, "--expect", "CHECKOUT",
               expected=4, message=obligation)
        if mutation == "omitted":
            sequence([mutated])
            blocked = work / "source-omitted-session"
            result = run(4, "plan", goal, "--config", config, "--out", blocked)
            require(result["sourceGoalReview"]["unmet"] == [obligation] and result["status"] == "fidelity-violation",
                    "The author failed to report the original missing branch")
            export(work / "blocked-saved", "--run", blocked, "--expect", "CHECKOUT", "url=" + repo,
                   expected=4, message=obligation)
    require(counter.read_text() == "1", "Reading or exporting a source-reviewed session replayed the provider")
    unknown = copy.deepcopy(original)
    unknown["request"]["userText"] = goal + " Then notify the owner."
    proposal = work / "partial-goal.json"
    proposal.write_bytes(canonical(unknown))
    export(work / "partial-output", "--proposal", proposal, "--target", "jenkins", expected=2,
           message="does not cover this whole goal")

    goal = (f"Prepare a Jenkinsfile to fetch branch {branch} from {repo}, then build image "
            "field/gauge:r70 from directory sensor. Do not push the image.")
    combined = copy.deepcopy(original)
    combined["request"]["userText"] = goal
    combined_steps = combined["response"]["normalizedIntent"]["workflows"][0]["steps"]
    combined_steps.append(copy.deepcopy(extra))
    combined_steps[1]["params"].update(image="field/gauge:r70", path="sensor", push=False)
    sequence([combined])
    session = work / "ordered-source"
    plan = run(0, "plan", goal, "--config", config, "--out", session)
    require(plan["sourceGoalReview"]["state"] == "REQUIREMENTS_SATISFIED", "Failed source sequence review")
    output = work / "ordered-target"
    export(output, "--run", session, expected=0, message="Target file:")
    artifact = (output / "Jenkinsfile").read_text()
    checkout = f"git branch: '{branch}', url: '{repo}'"
    build = "docker.build('field/gauge:r70', 'sensor')"
    require(artifact.count(checkout) == artifact.count(build) == 1 and artifact.index(checkout) < artifact.index(build)
            and "skipDefaultCheckout()" in artifact and ".push()" not in artifact, "Incorrect executable sequence")
    # Weaker caller-owned expectations still have to pass the compiler's independent source checks.
    for mutation, obligation in (("no-order", "order-1-2"), ("embedded-push", "forbid-build-push"),
                                 ("changed-directory", "operation-2"), ("extra-argument", "operation-scope")):
        changed = copy.deepcopy(combined)
        first, second = changed["response"]["normalizedIntent"]["workflows"][0]["steps"]
        if mutation == "no-order":
            second["requires"] = []
        elif mutation == "embedded-push":
            second["params"]["push"] = True
        elif mutation == "changed-directory":
            second["params"]["path"] = "elsewhere"
        else:
            first["params"]["depth"] = 1
        candidate = work / f"{mutation}.json"
        candidate.write_bytes(canonical(changed))
        export(work / f"blocked-{mutation}", "--proposal", candidate, "--expect", "CHECKOUT", "--expect", "BUILD_IMAGE",
               expected=4, message="VIOLATED source requirement: " + obligation)
    rejected = copy.deepcopy(combined)
    rejected["response"]["normalizedIntent"].setdefault("failure", {})["stopOnError"] = False
    candidate = work / "continue-after-failure.json"
    candidate.write_bytes(canonical(rejected))
    export(work / "continue-after-failure", "--proposal", candidate, expected=4, message="STOP_ON_ERROR_FALSE_UNSUPPORTED")

    # A model previously returned just the build for this kind of ticket. Running it
    # would use a fresh runner without the requested checkout or its workspace.
    missed_source = copy.deepcopy(combined)
    missed_source["request"]["userText"] = (f"This job requires a GitHub Actions workflow. Use {repo} at {branch}. "
                                           "Build field/gauge:r70 using sensor as the build context. Keep it local.")
    steps = missed_source["response"]["normalizedIntent"]["workflows"][0]["steps"]
    del steps[0]
    steps[0]["requires"] = []
    candidate = work / "lost-workspace.json"
    candidate.write_bytes(canonical(missed_source))
    export(work / "lost-workspace-output", "--proposal", candidate, "--expect", "BUILD_IMAGE",
           expected=4, message="VIOLATED source requirement: operation-1")
    partial = copy.deepcopy(combined)
    partial_goal = goal.replace("then build", "then wait for daylight, then build")
    partial["request"]["userText"] = partial_goal
    sequence([partial])
    session = work / "partial-clause"
    plan = run(3, "plan", partial_goal, "--config", config, "--out", session)
    require(plan["unconsumedSourceClauses"] == ["wait for daylight"], "Missing clause text in the saved plan")
    export(work / "partial-clause-output", "--run", session, "--target", "jenkins", expected=2, message="wait for daylight")
    direct = work / "partial-native"
    result = subprocess.run([str(author.with_name("flow-core")), "proposal", plan["proposalFile"], "--render",
                             "--target", "jenkins", "--out", str(direct)], cwd=work, capture_output=True, timeout=120)
    require(result.returncode == 2 and b"PROPOSAL_SOURCE_CLAUSE_UNREVIEWED" in result.stdout and
            not (direct / "Jenkinsfile").exists(), "Direct rendering skipped unconsumed source text")

    # The candidate is compilable and both expected capabilities are present. The
    # unfinished approval clause must still block a saved session, a standalone
    # proposal and a direct compiler invocation with reviewer-authored criteria.
    changed = copy.deepcopy(combined)
    changed["request"]["userText"] = goal + " Require a release manager's approval before the build."
    first, second = changed["response"]["normalizedIntent"]["workflows"][0]["steps"]
    first["params"]["branch"] = "main"
    second["params"]["push"] = True
    sequence([changed])
    session = work / "approval-ticket"
    saved = run(3, "plan", changed["request"]["userText"], "--config", config, "--out", session)
    flags = ["--expect", "CHECKOUT", "--expect", "BUILD_IMAGE"]
    for option, value in (("--run", session), ("--proposal", saved["proposalFile"])):
        export(work / ("approval" + option), option, value, "--target", "jenkins", *flags, expected=2,
               message="release manager's approval")
    criteria = {"formatVersion": 2, "request": changed["request"], "origin": "REVIEWER_AUTHORED",
                "reviewerId": "operator", "confirmation": "CONFIRMED", "requirements": [
                    {"id": "checkout", "sourceQuote": branch, "check": {"kind": "capability-count",
                     "selector": {"capability": "CHECKOUT"}, "minimum": 1, "maximum": 1}}]}
    criteria_file = work / "approval-review.json"
    criteria_file.write_bytes(canonical(criteria))
    direct = work / "approval-native"
    result = subprocess.run([str(author.with_name("flow-core")), "proposal", saved["proposalFile"], "--render",
                             "--target", "jenkins", "--requirements", str(criteria_file), "--out", str(direct)],
                            cwd=work, capture_output=True, timeout=120)
    review = loads(read(direct / "proposal-review.json"))
    require(result.returncode == review["exitCode"] == 2 and review["renderAuthorized"] is False
            and review["diagnostics"][0]["code"] == "PROPOSAL_SOURCE_CLAUSE_UNREVIEWED"
            and not (direct / "Jenkinsfile").exists(), "Reviewer criteria erased an unresolved source obligation")

    goal = "Verify resource basin-6, then back up basin-6 to vault-82. Never deploy."
    portable = copy.deepcopy(original)
    portable["request"]["userText"] = goal
    intent = portable["response"]["normalizedIntent"]
    intent.pop("systems")
    steps = [{"id": "health", "capability": "VERIFY", "params": {"resource": "basin-6"}},
             {"id": "copy", "capability": "BACKUP", "params": {"subject": "basin-6", "destination": "vault-82"},
              "requires": ["health"]}]
    intent["workflows"][0].update(kind="CUSTOM", steps=steps)
    sequence([portable])
    accepted = run(0, "plan", goal, "--config", config, "--out", work / "portable-source-sequence")
    require(accepted["sourceGoalReview"]["state"] == "REQUIREMENTS_SATISFIED" and not accepted["renderAuthorized"],
            "Compiler-generated portable action metadata must preserve exact authored scope")
    steps[1]["params"]["retention"] = "365d"
    sequence([portable])
    rejected = run(4, "plan", goal, "--config", config, "--out", work / "portable-extra-argument")
    require("operation-scope" in rejected["sourceGoalReview"]["unmet"], "The authored retention change escaped exact scope")


def verify_binding_draft(run, work, config, author, sequence, counter):
    settings = copy.deepcopy(config)
    settings["provider"]["includeModuleBindings"] = True
    config_file = work / "bound-provider.json"
    config_file.write_bytes(canonical(settings))
    folder = work / "generated-binding"
    url, branch = "https://github.com/example/habitat.git", "survey-9"
    sequence([{"response": {"bindingDraft": {"summary": "Fetch the survey sources.", "questions": [],
                               "steps": [{"capability": "CHECKOUT", "uses": "git.checkout", "systemType": "git",
                                          "after": [], "params": {"branch": branch, "url": url}}]}}}])
    plan = run(0, "plan", f"Check out {url} on branch {branch}.", "--out", folder, "--config", config_file)
    offered = loads(read(folder / "attempt-000/provider-request.json"))["input"]["moduleBindings"]
    require(not any({"executionEnvironment", "workloadEnvironment"} & row["inputs"].keys() for row in offered),
            "An ordinary source request offered placement arguments without a scoped decision")
    require(plan["status"] == "accepted" and not plan["sourceGoalReview"]["unmet"],
            "The compiler must check the provider binding against the original goal")
    destination = work / "generated-binding-target"
    result = subprocess.run([str(author), "export", "--run", str(folder), "--out", str(destination),
                             "--target", "jenkins", "--expect", "CHECKOUT", "branch=" + branch, "url=" + url],
                            cwd=work, text=True, capture_output=True)
    require(result.returncode == 0 and f"git branch: '{branch}', url: '{url}'" in (destination / "Jenkinsfile").read_text()
            and counter.read_text() == "1", "Reviewed module selection did not reach the executable file")

    case = work / "binding-missing-url"
    step = {"capability": "CHECKOUT", "requestedModule": "Git", "uses": "git.checkout", "systemType": "git",
            "after": [], "params": {"branch": branch, "url": {"missing": True}}}
    def draft(*steps):
        return {"response": {"semanticBindingDraft": {"summary": "Prepare the requested work.", "steps": list(steps)}}}

    answered = copy.deepcopy(step)
    answered["params"]["url"] = {"fromInput": ["userAnswers", 0, "answer"]}
    sequence([draft(step), draft(answered)])
    pending = run(3, "plan", f"Use Git to fetch branch {branch}.", "--out", case, "--config", config_file)
    require(pending["status"] == "awaiting-user" and "git.checkout" in pending["questions"][0]["question"] and
            "url" in pending["questions"][0]["question"], "The question did not identify the missing checkout field")
    ready = run(3, "answer", "--run", case, "--reviewer", "operator", "--answer", pending["questions"][0]["id"], url)
    require(ready["status"] == "plan-ready-for-review" and counter.read_text() == "2" and
            ready["candidateIntent"]["workflows"][0]["steps"][0]["params"]["url"] == url,
            "The answer did not reach the compiled candidate")
    blocked_dir = work / "missing-module"
    sequence([draft(step, {"capability": "PROVISION", "requestedModule": "Terraform", "uses": None})])
    blocked = run(4, "plan", "Use Git and then provision a cluster with Terraform.", "--out", blocked_dir, "--config", config_file)
    require(blocked["status"] == "provider-cannot-plan" and "Terraform" in blocked["reason"] and counter.read_text() == "1"
            and not (blocked_dir / "attempt-000/proposal.json").exists(),
            "A question or partial candidate escaped a missing implementation")


def verify_export(run, work, config, root, author, sequence, counter):
    def export(session, target, output, flags, expected, message):
        result = subprocess.run([str(author), "export", "--run", str(session), "--target", target, "--out", str(output),
                                 *flags], capture_output=True, text=True, cwd=work, timeout=180)
        require(result.returncode == expected and message in result.stdout + result.stderr,
                f"Expected export {expected} with {message!r}. Got {result.returncode}: {result.stdout} {result.stderr}")

    # The same saved session can violate scope or pass scope but lack target support.
    output = work / "withheld-output"
    deploy = work / "deploy"
    export(deploy, "jenkins", output, ["--expect", "DEPLOY"], 4, "VIOLATED excluded operation: APPROVE")
    export(deploy, "jenkins", output, ["--expect", "APPROVE", "--expect", "DEPLOY", "--expect", "VERIFY",
                                       "--in-order"], 3, "Target file withheld: review_only")
    require(not output.exists(), "An incomplete operation list or a review document reached the destination")

    bound = loads(read(root / "examples/proposals/accepted.json"))
    sequence([bound])
    folder = work / "bound-session"
    run(3, "plan", bound["request"]["userText"], "--out", folder, "--config", config)
    original_state = read(folder / "state.json")
    flags = ["--expect", "CHECKOUT", "branch=main", "--expect", "BUILD_IMAGE", "--in-order"]
    output = work / "pipeline"
    export(folder, "jenkins", output, ["--expect", "CHECKOUT", "branch=release", "--expect", "BUILD_IMAGE"],
           4, "branch=main")
    export(folder, "unknown-target", output, flags, 2, "PROPOSAL_TARGET_UNKNOWN")
    require(not output.exists(), "A rejected target export created files")
    export(folder, "jenkins", output, flags, 0, "Target file:")
    artifact = output / "Jenkinsfile"
    require(list(output.iterdir()) == [artifact] and "git branch: 'main'" in artifact.read_text() and
            'docker.build(' in artifact.read_text(), "Expected the executable adapter output")
    standalone = work / "standalone-output"
    direct = subprocess.run([str(author), "export", "--proposal", str(root / "examples/proposals/accepted.json"),
                             "--target", "jenkins", "--out", str(standalone), *flags], cwd=work, capture_output=True)
    require(direct.returncode == 0 and (standalone / "Jenkinsfile").read_bytes() == artifact.read_bytes(),
            "Standalone proposal export differed from the same saved plan")
    checkout = copy.deepcopy(bound)
    checkout["request"]["userText"] = "Check out the public Hello-World repository on main."
    workflow = checkout["response"]["normalizedIntent"]["workflows"][0]
    workflow["steps"] = workflow["steps"][:1]
    checkout_file = work / "checkout-only.json"
    checkout_file.write_bytes(canonical(checkout))
    # An executable manifest can still have a review-only renderer.
    for target, code, message in (("github-actions", 0, "Target file:"), ("tekton", 3, "certified only for review evidence")):
        target_dir = work / target
        result = subprocess.run([str(author), "export", "--proposal", str(checkout_file), "--target", target,
                                 "--out", str(target_dir), "--expect", "CHECKOUT"], cwd=work, capture_output=True, text=True)
        require(result.returncode == code and message in result.stdout and target_dir.exists() == (code == 0),
                f"Unexpected {target} export: {result.returncode} {result.stdout} {result.stderr}")
    artifact.write_text("existing user pipeline")
    export(folder, "jenkins", output, flags, 2, "Output already exists")
    require(artifact.read_text() == "existing user pipeline" and read(folder / "state.json") == original_state and
            counter.read_text() == "1", "Export changed existing work, the session or provider quota")

    # A run with richer confirmed requirements keeps its exact, original criteria.
    reviewed = loads(read(root / "examples/proposals/faithful.json"))
    sequence([reviewed])
    retained = work / "reviewed-deployment"
    run(0, "plan", reviewed["request"]["userText"], "--out", retained,
        "--config", config, "--requirements", root / "examples/proposals/reviewed-requirements.json")
    export(retained, "jenkins", work / "unused", [], 3, "SATISFIED requirement: approval-first")
    export(retained, "jenkins", work / "unused", ["--expect", "DEPLOY"], 2, "without replacing")
    require(not (work / "unused").exists() and counter.read_text() == "1", "Export replaced the retained review")


def verify_dialogue(run, work, config_file, structured, sequence, counter):
    source = loads(read(structured))
    request = {"mode": "EXPLAIN", "userText": "Within the admitted window perform the known maintenance task. "
               "Otherwise notify the owner using the subject and message I provide.",
               "context": {"knownSystems": {"maintenanceTask": "renew directory credentials"}}}
    spec = work / "directory-request.json"
    spec.write_bytes(canonical(request))
    questions = ["What subject should the notification use?", "What message should it contain?"]
    clarify = [{"response": {"kind": "clarify", "questions": [{"id": "text", "question": q}]}} for q in questions]
    response = source["response"]
    branch = response["normalizedIntent"]["workflows"][0]["body"][0]
    branch["then"][0]["params"]["description"] = {"fromInput": ["request", "context", "knownSystems", "maintenanceTask"]}
    notice = branch["otherwise"][0]["params"]
    for n, field in enumerate(("subject", "body")):
        notice[field] = {"fromInput": ["userAnswers", n, "answer"]}
    response["report"]["mode"] = {"fromInput": ["request", "mode"]}
    sequence([*clarify, source])
    folder = work / "directory-dialogue"
    view = run(3, "plan", "--request", spec, "--config", config_file, "--out", folder)
    replies = ["Rotation postponed", "Wait for the next maintenance window"]
    for index, question in enumerate(questions):
        require(view["status"] == "awaiting-user" and len(view["questions"]) == 1 and
                view["questions"][0]["question"] == question and "planFile" not in view and
                "reviewFile" not in view, "A question published a plan or lost its decision")
        saved = run(3, "status", "--run", folder)
        require(saved == view and int(counter.read_text()) == index + 1, "Reading the session replayed a call")
        question_id = view["questions"][0]["id"]
        if index > 0:
            run(2, "answer", "--run", folder, "--reviewer", "operator", "--answer", first_id, "stale answer")
            require(int(counter.read_text()) == index + 1, "A stale answer consumed a provider call")
        else:
            first_id = question_id
        view = run(3, "answer", "--run", folder, "--reviewer", "operator", "--answer", question_id, replies[index])
    provider_input = loads(read(folder / "attempt-002/provider-request.json"))["input"]
    require(provider_input["request"] == request and
            [(a["question"], a["answer"]) for a in provider_input["userAnswers"]] == list(zip(questions, replies)),
            "The provider lost the original context or question/answer associations")
    require(view["status"] == "plan-ready-for-review" and view["requestFidelity"] == "unassessed" and
            view["candidateIntent"]["workflows"][0]["body"][0]["otherwise"][0]["params"] ==
            dict(zip(("subject", "body"), replies)), "User answers did not reach the selected branch")
    compiled = loads(read(view["planFile"]))["workflows"][0]["executionPlan"]
    condition, = compiled["nodes"]
    operation, = condition["then"]
    notification, = condition["otherwise"]
    require(condition["condition"] == "window" and operation["semanticCapability"] == "RUNBOOK" and
            json.loads(operation["params"]["description"]) == request["context"]["knownSystems"]["maintenanceTask"] and
            notification["semanticCapability"] == "NOTIFY" and
            [json.loads(notification["params"][key]) for key in ("subject", "body")] == replies and
            counter.read_text() == "3", "Compiled branches lost context or answered parameters")


def verify_conversation(author, work, config_file, structured, sequence, counter):
    proposal = loads(read(structured))
    body = proposal["response"]["normalizedIntent"]["workflows"][0]["body"][0]
    body["then"][0]["params"]["description"] = {"fromInput": ["userAnswers", 0, "answer"]}
    body["otherwise"][0]["params"]["body"] = {"fromInput": ["userAnswers", 1, "answer"]}
    questions = [{"id": "task", "question": "What maintenance task?"},
                 {"id": "notice", "question": "What should the owner be told?"}]
    sequence([{"response": {"kind": "clarify", "questions": questions}}, proposal])
    env = {**os.environ, "FLOW_AUTHOR_CONFIG": str(config_file), "XDG_STATE_HOME": str(work / "state")}

    def chat(args, lines):
        return subprocess.run([str(author), "chat", *map(str, args)], input=lines, cwd=work, env=env,
                              capture_output=True, text=True, timeout=180)

    suspended = chat([], "Perform maintenance during the allowed window. Otherwise notify the owner.\npartial reply\n")
    folder, = (work / "state/horistum/sessions").iterdir()
    saved = loads(read(folder / "state.json"))
    require(suspended.returncode == 3 and "What should the owner be told?" in suspended.stdout and
            str(folder) in suspended.stdout and saved["answers"] == [] and counter.read_text() == "1",
            "An interrupted question round spent a call or submitted a partial answer")
    resumed = chat(["--run", folder, "--reviewer", "operator"], "rotate the archive credential\nwindow closed\n")
    text = resumed.stdout
    require(resumed.returncode == 3 and "plan-ready-for-review" in text and
            text.index("then:") < text.index("rotate the archive credential") < text.index("otherwise:") <
            text.index("window closed") and "Fidelity has not been assessed" in text and counter.read_text() == "2",
            "Terminal conversation lost branch placement, review status or caller answers")
    checked = chat(["--run", folder], "")
    require(checked.returncode == 3 and "Portable plan:" in checked.stdout and counter.read_text() == "2",
            "Reopening a completed conversation replayed the provider")


def verify_independent_scenarios(root, cli, work, config, sequence):
    """Regression-test scoring independently of the live author benchmark."""
    from authoring_host.transport import read_capability_catalog
    from evaluate_goal_scenarios import scenario_trials, trial
    from probe_scenario_plan import probe
    from authoring_host.contracts import HostError

    catalog = {row["capability"] for row in read_capability_catalog([str(cli)], 120)}
    portfolio = loads(read(root / "conformance/goal-scenarios/portfolio.json"))
    registered = {case.name: case for case in scenario_trials(portfolio, catalog)}
    author = cli.with_name("flow-author")

    def assess(label, scenario, candidate, expected, unmet=(), target=None):
        criteria = scenario.criteria
        candidate["request"] = criteria["request"]
        sequence([candidate])
        location = work / label
        result = trial(author, location, config, criteria, target, declared=scenario.declared, aliases=portfolio["parameterAliases"],
                       plan_probe=scenario.plan_probe, allowed_parameters=scenario.allowed_parameters)
        statuses = (expected,) if isinstance(expected, str) else expected
        require(result["status"] in statuses and set(unmet) <= set(result.get("unmet", [])),
                f"Unexpected independent assessment of {label}: {result}")
        payload = loads(read(location / "session/attempt-000/provider-request.json"))
        require(payload["input"]["request"] == criteria["request"] and
                "scenario-reviewer" not in str(payload), "The scenario scorecard reached the author")

    checkout = loads(read(root / "conformance/goal-scenarios/checkout.capture.json"))
    # An explicit manual entry point must survive actual target export.
    manual = copy.deepcopy(checkout)
    intent = manual["response"]["normalizedIntent"]
    intent["intentVersion"] = "3.1"
    workflow, = intent["workflows"]
    workflow["body"] = [{"kind": "operation", **step} for step in workflow.pop("steps")]
    workflow["name"] = "main"
    trigger = {"id": "start", "type": "MANUAL", "workflows": ["main"]}
    intent["triggers"] = [trigger]
    manual_case = registered["checkout-2"]
    assess("manual-checkout-entrypoint", manual_case, manual, "exported", target=manual_case.target)
    workflow["name"] = "other"
    trigger["workflows"] = ["other"]
    assess("manual-checkout-unsupported-entrypoint", manual_case, manual, "export-withheld", target=manual_case.target)

    checkout["response"]["normalizedIntent"]["workflows"][0]["steps"][0]["params"]["branch"] = "main"
    case = registered["checkout-1"]
    # The independent reviewer forgot to check the branch. The original goal still requires it.
    partial = {**case.criteria, "requirements": [r for r in case.criteria["requirements"] if r["id"] != "revision"]}
    assess("checkout-source-revision", case._replace(criteria=partial), checkout, "properties-failed",
           ["source:checkout-branch"])

    archive = loads(read(root / "conformance/authoring/backup-specified.proposal.json"))
    steps = archive["response"]["normalizedIntent"]["workflows"][0]["steps"]
    steps[0]["id"] = "arbitrary-capture-label"
    steps[1]["requires"] = [steps[0]["id"]]
    verification = steps[1]["params"]
    verification["subject"] = verification.pop("resource")
    assess("archive-paraphrase", registered["archive-2"], archive, "plan-verified")
    verification["environment"] = "Potom"
    assess("archive-invented-environment", registered["archive-3"], archive, "properties-failed",
           ["unexpected-parameter:VERIFY.environment"])
    del verification["environment"]
    verification.update(resource="ledger-backup", subject="shared-ledger")
    assess("archive-ambiguous", registered["archive-2"], archive, "properties-failed", ["ambiguous-operand:VERIFY.resource"])
    del verification["resource"]
    verification["subject"] = "ledger-backup"
    steps[0]["params"]["destination"] = "ledger-backup"
    assess("archive-swapped", registered["archive-2"], archive, "properties-failed", ["destination"])

    produced = loads(read(root / "conformance/authoring/backup-specified.proposal.json"))
    capture, verify = produced["response"]["normalizedIntent"]["workflows"][0]["steps"]
    capture["produces"] = ["fresh_copy"]
    verify["params"]["resource"] = "ref:fresh_copy"
    assess("archive-produced", registered["backup-handle-1"], produced, "plan-simulated")
    verify["params"]["resource"] = "ledger-backup"
    assess("archive-stale-literal", registered["backup-handle-1"], produced, "properties-failed", ["produced-copy"])

    candidate = loads(read(root / "conformance/failure-regions/infrastructure-readiness.proposal.json"))
    workflow = candidate["response"]["normalizedIntent"]["workflows"][0]
    region = workflow["body"].pop()
    workflow["body"] = [region]
    retry = region["body"].pop()
    region["body"] = [retry]
    retry["body"][0]["params"]["resource"] = "worker-b"
    region["onFailure"][0]["params"]["subject"] = "worker-b-failure"
    recipient = region["onFailure"][0]["params"]
    assess("readiness-subject-only", registered["readiness-2"], candidate, "properties-failed", ["failure"])
    recipient["to"] = "wrong-worker-mailbox"
    assess("readiness-wrong-recipient", registered["readiness-2"], candidate, "properties-failed", ["failure"])
    recipient.update(to="worker-b-failure", subject="Readiness alert")
    assess("readiness-paraphrase", registered["readiness-2"], candidate, "plan-simulated")
    verification = retry["body"][0]["params"]
    verification["environment"] = "worker-a"
    assess("readiness-invented-environment", registered["readiness-2"], candidate, "properties-failed",
           ["unexpected-parameter:VERIFY.environment"])
    del verification["environment"]
    verification["subject"] = verification.pop("resource")
    assess("readiness-resource-alias", registered["readiness-2"], candidate, "plan-simulated")
    verification["resource"] = verification.pop("subject")
    retry["maxAttempts"] = 2
    region["disposition"] = "recover"
    assess("readiness-swallowed", registered["readiness-2"], candidate, "properties-failed", ["failure", "retry"])
    recovery = loads(read(root / "examples/system-automation/data-recovery-rehearsal.proposal.json"))
    restore_ticket = copy.deepcopy(recovery)
    restore_workflow = restore_ticket["response"]["normalizedIntent"]["workflows"][0]
    restore_workflow["steps"] = [
        {"id": "gate", "capability": "APPROVE", "params": {}},
        {"id": "restore", "capability": "RESTORE", "requires": ["gate"],
         "params": {"subject": "isolated-lab", "recoveryPoint": "vault-17"}},
        {"id": "check", "capability": "VERIFY", "requires": ["restore"], "params": {"target": "isolated-lab"}},
    ]
    assess("restore-bare-approval", registered["restore-1"], restore_ticket, "plan-verified")
    generalization = loads(read(root / "conformance/goal-scenarios/authoring-generalization.json"))
    guarded = next(case for case in scenario_trials(generalization, catalog) if case.name == "guarded-cleanup-inspection-1")
    cleanup = copy.deepcopy(restore_ticket)
    cleanup_steps = [{"id": "inspect", "capability": "VERIFY", "params": {"resource": "stale-queue"}},
                     {"id": "approve", "capability": "APPROVE", "requires": ["inspect"], "params": {}},
                     {"id": "cleanup", "capability": "CLEANUP", "requires": ["approve"],
                      "params": {"resource": "stale-queue", "retention": "P30D"}}]
    cleanup["response"]["normalizedIntent"]["workflows"][0]["steps"] = cleanup_steps
    assess("guarded-cleanup", guarded, cleanup, "plan-verified")
    cleanup_steps[-1]["params"]["retention"] = "P1D"
    assess("wrong-cleanup-retention", guarded, cleanup, "properties-failed", ["retention"])

    restore_workflow["steps"][0]["params"]["message"] = "After"
    assess("restore-invented-approval-text", registered["restore-1"], restore_ticket, "properties-failed",
           ["unexpected-parameter:APPROVE.message"])

    steps = recovery["response"]["normalizedIntent"]["workflows"][0]["steps"]
    del steps[4:]  # Rehearsal through verification, without a migration.
    assess("recovery-rehearsal", registered["recovery-rehearsal-1"], recovery, "plan-simulated")
    original_point = steps[2]["params"]["recoveryPoint"]
    steps[2]["params"]["recoveryPoint"] = "last-night"
    assess("recovery-stale", registered["recovery-rehearsal-1"], recovery, "properties-failed", ["current-recovery-point"])
    steps[2]["params"].update(recoveryPoint=original_point, subject="orders-production")
    assess("recovery-production", registered["recovery-rehearsal-1"], recovery, "properties-failed", ["restore-subject"])
    # Exercise the original Czech ticket on a compiled candidate, including the render's text field.
    helm = loads(read(root / "conformance/failure-regions/infrastructure-readiness.proposal.json"))
    helm_intent = helm["response"]["normalizedIntent"]
    helm_intent["systems"] = [{"name": "sources", "type": "git", "config": {}},
                              {"name": "charts", "type": "helm", "config": {}}]
    helm_intent["triggers"] = [{"id": "manual", "type": "MANUAL", "workflows": ["main"]}]
    protected = [
        {"kind": "operation", "id": "source", "capability": "CHECKOUT", "uses": "git.checkout",
         "params": {"system": "sources", "url": "https://github.com/horistum-example/infra-charts.git", "branch": "release/harbor"}},
        {"kind": "operation", "id": "render", "capability": "TRANSFORM", "uses": "helm.template", "requires": ["source"],
         "params": {"system": "charts", "chart": "charts/gateway", "values": "env/pilot.yaml"}},
        {"kind": "operation", "id": "regress", "capability": "TEST", "requires": ["render"],
         "params": {"suite": "gateway-smoke", "target": "ref:render.text"}},
    ]
    helm_intent["workflows"][0]["body"] = [{"kind": "attempt", "id": "regression", "body": protected,
        "onFailure": [{"kind": "operation", "id": "alarm", "capability": "NOTIFY",
                       "params": {"channel": "helm-maintainers", "subject": "Helm regression failed"}}], "disposition": "propagate"}]
    assess("helm-regression", registered["helm-regression-1"], helm, "plan-simulated")
    assess("helm-jenkins", registered["helm-regression-1"], helm,
           ("export-withheld", "runtime-unverified"), target="jenkins")
    protected[2]["params"]["target"] = "ref:render.ok"
    assess("helm-wrong-output", registered["helm-regression-1"], helm, "properties-failed", ["test-consumes-render"])
    protected[2]["params"]["target"] = "manifests.yaml"
    assess("helm-stale-output", registered["helm-regression-1"], helm, "properties-failed", ["test-consumes-render"])
    protected[2]["params"]["target"] = "ref:render.text"
    protected.append({"kind": "operation", "id": "deploy", "capability": "DEPLOY", "uses": "helm.upgrade",
                      "params": {"system": "charts", "chart": "charts/gateway", "release": "gateway"}})
    assess("helm-extra-deploy", registered["helm-regression-1"], helm, "properties-failed", ["scope-deploy"])

    # Keep inventory and handler membership unchanged in both controlled mutations.
    dual = loads(read(root / "conformance/failure-regions/infrastructure-readiness.proposal.json"))
    dual_body = dual["response"]["normalizedIntent"]["workflows"][0]["body"]
    dual_body.clear()
    for side, maximum, delay in (("east", 2, 2), ("west", 3, 7)):
        verify = {"kind": "operation", "id": side + "-verify", "capability": "VERIFY",
                  "params": {"resource": "relay-" + side, "criteria": "ready"}}
        retry = {"kind": "retry", "id": side + "-retry", "body": [verify],
                 "maxAttempts": maximum, "delaySeconds": delay}
        alert = {"kind": "operation", "id": side + "-notify", "capability": "NOTIFY",
                 "params": {"to": side + "-duty"}}
        dual_body.append({"kind": "attempt", "id": side + "-watch", "disposition": "recover",
                          "body": [retry], "onFailure": [alert]})
    case = registered["independent-readiness-1"]
    assess("independent-readiness", case, dual, "plan-simulated")

    for label, fields in (("swapped-bounds", ["maxAttempts", "delaySeconds"]), ("swapped-handlers", ["onFailure"])):
        changed = copy.deepcopy(dual)
        east, west = changed["response"]["normalizedIntent"]["workflows"][0]["body"]
        if label == "swapped-bounds":
            east, west = east["body"][0], west["body"][0]
        for field in fields:
            east[field], west[field] = west[field], east[field]
        expected = ["east-handler", "west-handler"] if label == "swapped-handlers" else ["east-retry", "west-retry"]
        assess("independent-readiness-" + label, case, changed, "properties-failed", expected)
    # Check that the outcome oracle also catches the independently compilable mutations.
    reviewed = next((work / "independent-readiness/session").glob("attempt-*/review/workflow-execution-plan-set.json"))
    for arm, field in (("body", "max"), ("body", "delay"), (None, "errorHandler")):
        plans = loads(read(reviewed))
        east, west = plans["workflows"][0]["canonicalPlan"]["nodes"]
        if arm is not None:
            east, west = east[arm][0], west[arm][0]
        east[field], west[field] = west[field], east[field]
        try:
            probe(plans, "independent-readiness")
        except HostError as error:
            require("Wrong per-resource retry" in str(error), f"Unexpected independent readiness failure: {error}")
        else:
            raise AssertionError("Independent readiness outcome probe accepted exchanged " + field)

    # Commission the plan probe against real compiler output from two independently handled PRs.
    # The service API is supplied in the original ticket. Neither plans nor scorecards reach the service.
    batch = loads(read(root / "conformance/failure-regions/infrastructure-readiness.proposal.json"))
    intent = batch["response"]["normalizedIntent"]
    intent["systems"] = [{"name": "repositories", "type": "rest", "config": {"baseUrl": "https://maintenance.example.test"}}]
    body = intent["workflows"][0]["body"] = []
    for repo, pr in (("atlas-config", "17"), ("boreal-config", "24")):
        def request(action, method, path):
            return {"kind": "operation", "id": repo + "-" + action, "capability": "CALL_API", "uses": "rest.call",
                    "params": {"system": "repositories", "method": method, "path": f"/repos/{repo}/{path}"}}

        def report(status):
            return {"kind": "operation", "id": repo + "-" + status, "capability": "NOTIFY",
                    "params": {"to": "config-ops", "subject": repo + " " + status}}

        body.append({"kind": "attempt", "id": repo, "disposition": "recover",
                     "body": [request("wait", "GET", f"pulls/{pr}/validation?timeout=600"),
                              request("merge", "PUT", f"pulls/{pr}/merge"),
                              request("delete", "DELETE", "branches/values-update"), report("success")],
                     "onFailure": [report("failure")]})
    assess("repo-validation", registered["repository-validation-1"], batch, "plan-simulated")
    # Mutate the emitted graph itself. All operations are still declared, so inventory-only
    # assertions cannot detect deletion before a failing merge or an incorrect service address.
    reviewed = next((work / "repo-validation/session").glob("attempt-*/review/workflow-execution-plan-set.json"))
    mutations = {"early-delete": "Incorrect call sequence", "cancel-second-repo": "Incorrect merge or branch deletion effects",
                 "wrong-host": "requested repository service", "wrong-deadline": "Incorrect method, deadline, PR or branch"}
    for change, diagnostic in mutations.items():
        output = loads(read(reviewed))
        block = output["workflows"][0]["canonicalPlan"]["nodes"][0]
        operations = block["body"]
        if change == "early-delete":
            operations[1], operations[2] = operations[2], operations[1]
        elif change == "cancel-second-repo":
            block["errorHandler"].append({"id": "abort", "kind": "rethrow-caught-failure", "dependencies": []})
        elif change == "wrong-host":
            operations[1]["inputs"]["baseUrl"] = '"https://other.example.test"'
        else:
            operations[0]["inputs"]["path"] = operations[0]["inputs"]["path"].replace("600", "60")
        try:
            probe(output, "repository-validation")
        except HostError as error:
            require(diagnostic in str(error), f"{change} stopped before its outcome was checked: {error}")
        else:
            raise AssertionError("Repository outcome probe accepted " + change)

    body.reverse()  # Repository order is immaterial; both failure directions must stay isolated.
    assess("repo-reordered", registered["repository-validation-1"], batch, "plan-simulated")
    body[0]["body"][1]["params"]["path"] = "/repos/atlas-config/pulls/17/merge"
    assess("repo-misdirected-merge", registered["repository-validation-1"], batch, "plan-outcomes-failed")

    wrong = work / "wrong-goal.json"
    wrong.write_bytes(canonical(registered["readiness-1"].criteria))
    invalid = subprocess.run([author, "check", "--run", work / "readiness-paraphrase/session",
                              "--requirements", wrong, "--json"], capture_output=True)
    require(invalid.returncode == 2 and b"Requirements must retain the complete original request" in invalid.stderr,
            "A valid scorecard for another goal must fail on the request mismatch")

    verify_runtime_pull_request(root, cli, work)


def verify_runtime_pull_request(root, cli, work):
    """Use pipeline3's Bitbucket create-response fields in the actual compiled successor requests."""
    from probe_scenario_plan import UnsupportedPlan, run_plan

    fixture = loads(read(root / "conformance/failure-regions/infrastructure-readiness.proposal.json"))
    intent = fixture["response"]["normalizedIntent"]
    intent["systems"] = [{"name": "bitbucket", "type": "rest", "config": {"baseUrl": "https://bitbucket.invalid"}}]
    pulls = "/rest/api/1.0/projects/DEMO/repos/atlas/pull-requests"
    commits = "/rest/build-status/1.0/commits/"

    def call(name, method, path):
        return {"kind": "operation", "id": name, "capability": "CALL_API", "uses": "rest.call",
                "params": {"system": "bitbucket", "method": method, "path": path}}

    opened = call("open", "POST", pulls)
    opened["params"]["body"] = json.dumps({"title": "Update", "fromRef": {"id": "refs/heads/values-update"},
                                           "toRef": {"id": "refs/heads/main"}})
    opened["produces"] = ["pr"]
    validation = call("validation", "GET", commits + "${pr.json.fromRef.latestCommit}")
    details = call("details", "GET", pulls + "/${pr.json.id}")
    workflow = intent["workflows"][0]
    workflow["body"] = [opened, validation, details]

    def compile_intent(label):
        source, output = work / (label + ".json"), work / label
        source.write_bytes(canonical(intent))
        subprocess.run([str(cli), "intent", source, "--out", output], cwd=work, check=True,
                       stdout=subprocess.DEVNULL, timeout=180)
        return loads(read(output / "canonical-execution-plan.json"))

    def observe(plan, pr_id, sha):
        calls = []
        def dispatch(node, inputs):
            calls.append((inputs["method"], inputs["path"]))
            if node["sourceId"] == "open":
                return {"ok": True, "code": 201, "json": {"id": pr_id, "fromRef": {"latestCommit": sha}}}
            return {"ok": True, "code": 200, "json": {}}
        status, _ = run_plan(plan, dispatch, source_workflow=workflow)
        require(status == "success", "Unexpected simulated Bitbucket call failure")
        return calls

    worlds = [(814, "2a" * 20), (962, "b3" * 20)]
    plan = compile_intent("dynamic-pr")
    producer, *consumers = plan["nodes"]
    require(all(producer["id"] in node["dependencies"] for node in consumers), "Lost runtime PR dependency")
    for pr_id, sha in worlds:
        require(observe(plan, pr_id, sha) == [("POST", pulls), ("GET", commits + sha), ("GET", f"{pulls}/{pr_id}")],
                "Bitbucket request did not use this run's PR identity")

    validation["params"]["path"] = commits + worlds[0][1]
    stale = compile_intent("dynamic-pr-stale")
    require([observe(stale, pr_id, sha)[1][1] == commits + sha for pr_id, sha in worlds] == [True, False],
            "A fixed validation SHA satisfied a different Bitbucket response")

    details["params"]["path"] = 'expr:"' + pulls + r'/\${pr.json.id}"'
    literal = compile_intent("dynamic-pr-escaped")
    def unexpected(*_):
        raise AssertionError("Escaped source text was dispatched as a runtime template")
    try:
        run_plan(literal, unexpected, source_workflow=workflow)
    except UnsupportedPlan as error:
        require("template" in str(error), "Expected an ambiguous template diagnostic")
    else:
        raise AssertionError("The escaped literal was treated as a runtime PR identity")
