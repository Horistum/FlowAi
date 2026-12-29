# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Commission scoped infrastructure authoring through the installed host and native compiler."""
import json
from pathlib import Path
import subprocess

from authoring_host.contracts import canonical, loads, read, require


def verify(root, cli, work, config, sequence, counter):
    author = cli.with_name("flow-author")
    cfg = work / "scope-provider.json"
    cfg.write_bytes(canonical(config))

    def command(expected, *args):
        process = subprocess.run([author, *map(str, args)], cwd=work, text=True, capture_output=True, timeout=120)
        require(process.returncode == expected, f"Unexpected exit {process.returncode} for {args[0]}: {process.stdout} {process.stderr}")
        return json.loads(process.stdout) if expected in (0, 3, 4) and process.stdout.startswith("{") else None

    original = "create pipeline for aks with terraform"
    folder = work / "ambiguous"
    pending = command(3, "plan", original, "--config", cfg, "--out", folder)
    require([q["id"] for q in pending["questions"]] == ["scope-cluster-role"] and
            not list(folder.glob("attempt-*")), "An ambiguous resource reached the provider")
    command(2, "answer", "--run", folder, "--reviewer", "operator", "--answer", "scope-cluster-role", "both")
    require(command(3, "status", "--run", folder) == pending, "Invalid answer changed the saved question")
    blocked = command(4, "answer", "--run", folder, "--reviewer", "operator", "--answer", "scope-cluster-role", "provision")
    scope = blocked["infrastructureScope"]
    require(blocked["status"] == "implementation-unavailable" and scope["managedResource"] == "aks"
            and scope["executionEnvironment"] is None and scope["orchestrationTarget"] is None
            and not list(folder.glob("attempt-*")), "Missing implementation was replaced or billed to the provider")

    runner = "Create a GitHub Actions workflow to run OpenTofu on the existing EKS cluster named Build-West to provision database Ledger."
    blocked = command(4, "plan", runner, "--out", work / "runner")
    scope = blocked["infrastructureScope"]
    require(scope["executionEnvironment"] == "EKS cluster named Build-West" and scope["managedResource"] == "database Ledger"
            and scope["workloadEnvironment"] is None and scope["orchestrationTarget"] == "github-actions"
            and scope["implementation"] == "OpenTofu", "Tool runner was treated as the managed database")
    conflict = work / "conflict"
    command(2, "plan", runner, "--target", "jenkins", "--out", conflict)
    require(not conflict.exists(), "A conflicting target created a session")

    folder = work / "reuse"
    configured = "Create a Helm pipeline for our existing AKS cluster named Alpine-9."
    pending = command(3, "plan", configured, "--out", folder)
    command(2, "answer", "--run", folder, "--reviewer", "operator", "--answer", "scope-cluster-role", "provision")
    require(command(3, "status", "--run", folder) == pending, "An existing cluster was reclassified as new")
    target = command(3, "answer", "--run", folder, "--reviewer", "operator", "--answer", "scope-cluster-role",
                     "reuse to deploy release Glacier")
    require(target["questions"][0]["id"] == "scope-target", "Available action did not retain the target decision")
    chart = command(3, "answer", "--run", folder, "--reviewer", "operator", "--answer", "scope-target", "GitHub Actions")
    require(chart["questions"][0]["id"] == "scope-input-chart", "The release name was mistaken for a chart")
    ready = command(3, "answer", "--run", folder, "--reviewer", "operator", "--answer", "scope-input-chart", "charts/payments")
    scope = ready["infrastructureScope"]
    require(ready["status"] == "scope-ready" and scope["candidateBindings"] == ["helm.upgrade"]
            and scope["managedResource"] == "release Glacier" and scope["executionEnvironment"] is None
            and scope["workloadEnvironment"] == "AKS cluster named Alpine-9", "Incorrect Helm scope")
    # Resume in a fresh configured process and compile the field-specific literals.
    proposal = loads(read(root / "conformance/authoring/deployment-specified.proposal.json"))
    intent = proposal["response"]["normalizedIntent"]
    intent["systems"] = [{"name": "release-tools", "type": "helm", "config": {}}]
    step = {"id": "delivery", "capability": "DEPLOY", "uses": "helm.upgrade",
            "params": {"system": "release-tools", "release": "Glacier", "chart": "charts/payments",
                       "workloadEnvironment": "AKS cluster named Alpine-9"}, "requires": []}
    intent["workflows"] = [{"name": "delivery", "kind": "CUSTOM", "steps": [step]}]
    sequence([proposal])
    draft = work / "draft"
    final = command(3, "plan", "--from-scope", folder, "--config", cfg, "--out", draft)
    request = loads(read(draft / "attempt-000/provider-request.json"))["input"]
    require(request["request"]["userText"] == configured and request["infrastructureScope"] == scope and
            len(request["userAnswers"]) == 3, "The provider did not receive the original goal and recorded decisions")
    require([row["uses"] for row in request["moduleBindings"]] == ["helm.upgrade"] and
            "chart" in request["moduleBindings"][0]["requiredInputs"] and
            "workloadEnvironment" in request["moduleBindings"][0]["inputs"] and
            "executionEnvironment" not in request["moduleBindings"][0]["inputs"],
            "The provider lost the selected implementation or received an unrequested placement role")
    require(final["status"] == "plan-ready-for-review" and not final["renderAuthorized"], "The Helm draft was not reviewed")
    receipt = final["placementReview"]
    row, = receipt["roles"]
    require(receipt["state"] == "incomplete" and row["role"] == "workloadEnvironment" and row["graph"] == "matched"
            and row["projection"] == "unavailable" and receipt["target"] == "github-actions"
            and "target-manifest.json" in receipt["evidenceSha256"], "A review manifest invented workload delivery evidence")
    checked = command(3, "check", "--run", draft, "--placement", "--json")
    require(checked["roles"] == receipt["roles"] and checked["graphDigest"] == final["graphDigest"],
            "A placement replay changed the workload or graph")
    plans = loads(read(Path(final["planFile"])))
    task, = plans["workflows"][0]["canonicalPlan"]["nodes"]
    require(task["module"] == "helm" and task["action"] == "upgrade" and
            json.loads(task["inputs"]["release"]) == "Glacier" and json.loads(task["inputs"]["chart"]) == "charts/payments",
            "Observed compiler graph differs from the clarified Helm operation")
    out = work / "forbidden-export"
    command(2, "export", "--run", draft, "--target", "github-actions", "--expect", "DEPLOY", "--out", out)
    require(not out.exists(), "Operation counts authorized an infrastructure export")
    review_dir = work / "detached"
    native = subprocess.run([cli, "proposal", final["proposalFile"], "--render", "--target", "github-actions",
                             "--out", review_dir], text=True, capture_output=True, timeout=120)
    review = loads(read(review_dir / "proposal-review.json"))
    require(native.returncode != 0 and not review["renderAuthorized"] and
            any(d["code"] == "PROPOSAL_SOURCE_CLAUSE_UNREVIEWED" for d in review["diagnostics"]),
            "Detached native rendering bypassed the infrastructure decision")

    # A target supplied through structured request context may yield a native target preview.
    # Preserve the request exactly and validate the same operation as on the command-line route.
    ctx = work / "context.json"
    ctx.write_bytes(canonical({"userText": "Create a pipeline to deploy release Glacier to the existing AKS cluster named Alpine-9 using Helm.",
                               "context": {"target": "jenkins"}, "mode": "DRAFT"}))
    sequence([proposal])
    captured = work / "target-preview"
    question = command(3, "plan", "--request", ctx, "--config", cfg, "--out", captured)
    require(question["questions"][0]["id"] == "scope-input-chart", "Structured target was lost")
    preview = command(3, "answer", "--run", captured, "--reviewer", "operator", "--answer", "scope-input-chart", "charts/payments")
    require(preview["status"] == "plan-ready-for-review" and not preview["renderAuthorized"]
            and preview["targetDisposition"] == "review_only", "Native review-only target preview was misclassified")

    for role, value in (("executionEnvironment", "AKS cluster named Alpine-9"), ("workloadEnvironment", "Alpine-9")):
        step["params"].pop("workloadEnvironment", None)
        step["params"].pop("executionEnvironment", None)
        step["params"][role] = value
        sequence([proposal])
        wrong = command(4, "plan", "--from-scope", folder, "--config", cfg, "--out", work / ("wrong-" + role))
        require(wrong["status"] == "scope-mismatch" and "planFile" not in wrong, "An altered role was accepted")
    step["params"]["workloadEnvironment"] = "AKS cluster named Alpine-9"
    # A compiler-valid replacement on the wrong release must not reappear as a successful draft.
    step["params"]["release"] = "Alpine-9"
    sequence([proposal])
    different = command(4, "plan", "--from-scope", folder, "--config", cfg, "--out", work / "substituted")
    require(different["status"] == "scope-mismatch" and "planFile" not in different,
            "Cluster name silently replaced the Helm release")
    step["params"].update(release="Glacier", namespace="Alpine-9")
    sequence([proposal])
    extra = command(4, "plan", "--from-scope", folder, "--config", cfg, "--out", work / "extra")
    codes = {item["code"] for item in extra["diagnostics"]}
    require(extra["status"] == "unchanged-proposal" and not extra["renderAuthorized"] and "planFile" not in extra
            and {"decision.environment.delivery.delivery", "gate.environment.delivery.delivery"} <= codes,
            "An unclassified cluster name used as a namespace must fail compiler review before a plan exists")

    # A classified namespace can reach the planner. The scope comparison must still reject the extra input.
    step["params"]["namespace"] = "qa"
    sequence([proposal])
    extra_known = command(4, "plan", "--from-scope", folder, "--config", cfg, "--out", work / "extra-known")
    require(extra_known["status"] == "scope-mismatch" and not extra_known["renderAuthorized"]
            and "planFile" not in extra_known, "A classified namespace was added outside the approved scope")
    del step["params"]["namespace"]
    verify_source_export(work, cfg, sequence, command, proposal, cli, counter)
    verify_scoped_sequence(cli, work, cfg, sequence, command, proposal)
    verify_scoped_branches(root, cli, work, cfg, sequence, command)
    verify_joined_outputs(work, cfg, sequence, command)
    verify_external_scope(cli, work, config, sequence, command, proposal)
    counter.unlink(missing_ok=True)


def extract_contracts(cli, contracts):
    import zipfile

    contracts.mkdir()
    prefix = "flow/reference-contracts/"
    for jar in (cli.parent.parent / "lib").glob("*.jar"):
        with zipfile.ZipFile(jar) as archive:
            if prefix + "index.tsv" not in archive.namelist():
                continue
            for line in archive.read(prefix + "index.tsv").decode().splitlines():
                _, path = line.split("\t")
                dest = contracts / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(archive.read(prefix + path))
            break


def verify_external_scope(cli, work, config, sequence, command, template):
    """Load a fresh module declaration through the native external contract root, then remove its capability."""
    import copy
    import uuid
    contracts = work / "external"
    extract_contracts(cli, contracts)
    # The distribution allows replacing the contents of the indexed module slots in an external root.
    descriptor = contracts / "modules/notify.yaml"
    require(descriptor.is_file(), "Missing installed reference contract index")
    module = "relay" + uuid.uuid4().hex[:8]
    action = {"kind": "action", "implements": ["NOTIFY"], "targetTypes": ["notify"],
              "input": {"channel": {"type": "text", "required": True}, "receipt": {"type": "boolean", "required": True},
                        "executionEnvironment": {"type": "text", "required": True}},
              "output": {"ok": {"type": "boolean", "required": True}, "delivered": {"type": "boolean", "required": True}},
              "effects": {"writes": ["notification.record"]}, "safety": {"destructive": False}}
    declaration = {"kind": "FlowModule", "name": module, "version": "1.0", "description": "Receipt service",
                   "systemTypes": {"notify": {"input": {}}}, "actions": {"deliver": action}}
    declaration["actions"]["inspect"] = dict(kind="action", implements=["VERIFY"], targetTypes=["notify"],
        input={"resource": {"type": "text", "required": True}, "executionEnvironment": {"type": "text", "required": True}},
        output={"ok": {"type": "boolean"}}, effects={"reads": ["archive.state"]}, safety={"destructive": False})
    descriptor.write_text(json.dumps(declaration))
    # Discovery, the public provider inventory and proposal review must all
    # use this root through the ordinary compiler configuration.
    cfg = copy.deepcopy(config)
    cfg["compiler"]["contracts"] = str(contracts)
    cfg_path = work / "external-provider.json"
    cfg_path.write_bytes(canonical(cfg))
    proposal = copy.deepcopy(template)
    intent = proposal["response"]["normalizedIntent"]
    intent["systems"] = [{"name": "team", "type": "notify", "config": {}}]
    intent["workflows"] = [{"name": "dispatch", "kind": "CUSTOM", "steps": [
        {"id": "delivery", "capability": "NOTIFY", "uses": module + ".deliver",
         "params": {"system": "team", "channel": "Night", "receipt": False, "executionEnvironment": "Ledger room"}, "requires": []}]}]
    sequence([proposal])
    goal = "The night shift needs a message when the books close."
    folder = work / "free-prose"
    options = ["--using", module, "--subject", "Ledger room", "--target", "local", "--config", cfg_path]
    opened = command(3, "plan", goal, *options, "--out", folder)
    require(loads(read(folder / "contracts.json"))["modules"]["notify.yaml"] == descriptor.read_text(),
            "The public provider inventory did not use the configured contract root")
    require(opened["questions"][0]["id"] == "scope-cluster-role", "Free prose skipped the independent scope decision")
    question = command(3, "answer", "--run", folder, "--reviewer", "operator", "--answer", "scope-cluster-role",
                       "runner to notify channel Night")
    require(question["questions"][0]["id"] == "scope-input-receipt" and not list(folder.glob("attempt-*")),
            "An unseen module did not supply its own required input")
    command(2, "answer", "--run", folder, "--reviewer", "operator", "--answer", "scope-input-receipt", "0")
    final = command(4, "answer", "--run", folder, "--reviewer", "operator", "--answer", "scope-input-receipt", "false")
    require(final["status"] == "target-blocked" and not final["renderAuthorized"] and
            final["placementReview"]["roles"][0]["graph"] == "matched" and
            final["placementReview"]["roles"][0]["projection"] == "unavailable",
            "A target with no projection provider was treated as executable")
    graph = loads(read(Path(final["planFile"])))["workflows"][0]["canonicalPlan"]["nodes"]
    require(len(graph) == 1 and graph[0]["module"] == module and graph[0]["action"] == "deliver" and
            {k: json.loads(v) for k, v in graph[0]["inputs"].items()} == {"channel": "Night", "receipt": False,
                                                                       "executionEnvironment": "Ledger room"},
            "Compiler did not observe the selected external action and its typed inputs")
    # The operator can supply the exact same scope independently of the prose
    # language. Neither the declaration nor a valid portable graph grants export.
    declaration_path = work / "night-delivery.json"
    declaration_path.write_bytes(canonical([dict(uses=module + ".deliver", capability="NOTIFY",
                                                 inputs=dict(channel="Night", receipt=False))]))
    translated = work / "explicit-scope"
    sequence([proposal])
    command(3, "plan", "帳簿を締めたら夜勤の担当者に連絡してください。", *options,
            "--scope-file", declaration_path, "--out", translated)
    declared = command(4, "answer", "--run", translated, "--reviewer", "operator", "--answer", "scope-cluster-role", "runner")
    operation, = declared["infrastructureScope"]["operations"]
    require(declared["status"] == "target-blocked" and not declared["renderAuthorized"] and
            declared["placementReview"]["roles"][0]["graph"] == "matched" and
            declared["placementReview"]["roles"][0]["projection"] == "unavailable" and
            all(operation[field] == final["infrastructureScope"][field] for field in
                ("selectedBinding", "requiredCapability", "parameters", "orchestrationTarget", "executionEnvironment")),
            "Changing the prose language changed the reviewed operation or projection authority")
    native_out = work / "free-prose-export"
    native = subprocess.run([cli, "proposal", final["proposalFile"], "--contracts", contracts, "--target", "local",
                             "--render", "--out", native_out], capture_output=True, timeout=120)
    report = loads(read(native_out / "proposal-review.json"))
    require(native.returncode != 0 and not report["renderAuthorized"] and
            any(d["code"] == "PROPOSAL_SOURCE_CLAUSE_UNREVIEWED" for d in report["diagnostics"]),
            "Detaching the free-prose proposal bypassed its native review obligation")
    verify_occurrences(cli, work, cfg_path, sequence, command, contracts, module, proposal)
    verify_structured_occurrences(cli, work, cfg_path, sequence, command, contracts, module)
    stale = work / "stale-scope"
    command(3, "plan", goal, *options, "--out", stale)
    command(3, "answer", "--run", stale, "--reviewer", "operator", "--answer", "scope-cluster-role", "runner to notify channel Night")
    action["implements"] = ["VERIFY"]
    descriptor.write_text(json.dumps(declaration))
    stale_result = command(4, "answer", "--run", stale, "--reviewer", "operator", "--answer", "scope-input-receipt", "true")
    require(stale_result["status"] == "scope-inventory-changed" and not list(stale.glob("attempt-*")),
            "A stale captured binding reached the provider after the installed contract changed")
    changed = work / "changed-inventory"
    command(3, "plan", goal, *options, "--out", changed)
    blocked = command(4, "answer", "--run", changed, "--reviewer", "operator", "--answer", "scope-cluster-role",
                      "runner to notify channel Night")
    require(blocked["status"] == "implementation-unavailable" and not list(changed.glob("attempt-*")),
            "Removing a capability did not change ordinary authoring behavior")

    # Unscoped authors cannot choose an execution environment. Give the public profile an
    # independently installed module with no placement requirement, keeping the scoped tests intact.
    public = copy.deepcopy(declaration)
    public["name"] = "station" + uuid.uuid4().hex[:8]
    public["actions"]["deliver"]["implements"] = ["NOTIFY"]
    for operation in public["actions"].values():
        del operation["input"]["executionEnvironment"]
    descriptor.write_text(json.dumps(public))
    verify_named_sequence(work, cfg_path, sequence, command, public["name"])
    verify_unscoped_occurrences(work, cfg_path, sequence, command, public["name"])
    verify_module_operations(work, cfg_path, sequence, command, contracts, uuid.uuid4().hex[:8])


def verify_scoped_sequence(cli, work, config, sequence, command, template):
    import copy

    url = "https://github.com/field-ops/report-pack.git"
    branch = "release/audit-27"
    checkout = dict(id="source", uses="git.checkout", capability="CHECKOUT",
                    params=dict(system="repo", url=url, branch=branch, executionEnvironment="Praha"), requires=[])
    deploy = dict(id="deploy", uses="helm.upgrade", capability="DEPLOY",
                  params=dict(system="installer", release="ledger", namespace="qa", chart="ref:source.path",
                              executionEnvironment="Praha"), requires=["source"])
    proposal = copy.deepcopy(template)
    intent = proposal["response"]["normalizedIntent"]
    intent["systems"] = [{"name": "repo", "type": "git", "config": {}}]
    intent["workflows"] = [dict(name="delivery", kind="CUSTOM", steps=[checkout])]
    folder = work / "branch-scope"
    goal = f"Připrav ruční checkout repozitáře {url} z větve {branch} pro audit."
    command(3, "plan", goal, "--subject", "Praha", "--using", "git", "--target", "jenkins", "--out", folder)
    def answer(path, key, text, code=3):
        return command(code, "answer", "--run", path, "--reviewer", "operator", "--answer", key, text)
    pending = answer(folder, "scope-cluster-role", "runner to checkout url " + url)
    require(pending["questions"][0]["id"] == "scope-named-inputs" and branch in pending["questions"][0]["question"],
            "Free-prose checkout lost its requested branch before dispatch")
    answer(folder, "scope-named-inputs", "{}", 2)
    answer(folder, "scope-named-inputs", '{"branch":"main"}', 2)
    ready = answer(folder, "scope-named-inputs", json.dumps({"branch": branch}))
    require(ready["infrastructureScope"]["parameters"] == {"url": url, "branch": branch, "executionEnvironment": "Praha"},
            "Named branch or runner was not captured")
    sequence([proposal])
    complete = command(3, "plan", "--from-scope", folder, "--config", config, "--out", work / "branch-present")
    require(complete["status"] == "plan-ready-for-review" and not complete["renderAuthorized"], "Complete scoped checkout was rejected")
    checkout["params"].pop("branch")
    sequence([proposal])
    omitted = command(4, "plan", "--from-scope", folder, "--config", config, "--out", work / "branch-omitted")
    require(omitted["status"] == "scope-mismatch", "Missing branch was accepted")
    checkout["params"]["branch"] = branch

    for runner, code in (("ubuntu-latest", 3), ("Praha", 4)):
        checkout["params"]["executionEnvironment"] = runner
        sequence([proposal])
        path = work / ("runner-" + runner)
        command(3, "plan", goal, "--subject", runner, "--using", "git", "--target", "github-actions",
                "--config", config, "--out", path)
        answer(path, "scope-cluster-role", "runner to checkout url " + url)
        view = answer(path, "scope-named-inputs", json.dumps({"branch": branch}), code)
        receipt = view["placementReview"]
        row, = receipt["roles"]
        require(row["graph"] == "matched" and row["expected"] == runner and row["jobId"] and
                row["projection"] == ("matched" if code == 3 else "conflict") and not view["renderAuthorized"],
                "The provider supplied its own runner evidence")
        replay = command(0 if code == 3 else 4, "check", "--run", path, "--placement", "--json")
        require(replay["roles"] == receipt["roles"], "Runner replay changed the evidence")
        if code == 3:
            forbidden = work / "runner-export"
            command(2, "export", "--run", path, "--expect", "CHECKOUT", "--target", "github-actions", "--out", forbidden)
            require(not forbidden.exists(), "A matching placement bypassed full source review")
            Path(view["placementReviewFile"]).write_bytes(b"{}")
            command(2, "check", "--run", path, "--placement", "--json")

    goal = "Fetch the chart repository and install its root chart into the qa namespace."
    folder = work / "ordered-scope"
    command(3, "plan", goal, "--subject", "Praha", "--using", "git", "--target", "jenkins", "--out", folder)
    answer(folder, "scope-cluster-role", "runner sequence")
    first = dict(uses="git.checkout", capability="CHECKOUT", inputs=dict(url=url, branch=branch))
    second = dict(uses="helm.upgrade", capability="DEPLOY", inputs=dict(release="ledger", namespace="qa"),
                  valueFrom={"chart": {"step": 1, "output": "path"}})
    answer(folder, "scope-step-1", json.dumps(first))
    # The installed checkout action exposes a path but does not guarantee
    # one. Do not spend a provider call on that path as a required chart.
    answer(folder, "scope-step-2", json.dumps(second), 2)
    answer(folder, "scope-step-2", json.dumps(dict(uses=second["uses"], capability=second["capability"],
                                                   inputs=dict(second["inputs"], chart="chart"))))
    ready = answer(folder, "scope-step-3", "done")
    require(ready["status"] == "scope-ready" and len(ready["infrastructureScope"]["operations"]) == 2, "Lost a declared operation")
    declared = work / "ordered-steps.json"
    declared.write_text(json.dumps([first, second]))
    args = ["plan", "Run git on the existing Praha to checkout url " + url, "--target", "jenkins", "--scope-file", declared]
    command(2, *args, "--out", work / "unguaranteed-path")

    # Supply a different installation explicitly guaranteeing that output.
    # Preserve the built-in descriptor and the literal and wrong-field mutants.
    root = work / "guaranteed-output"
    extract_contracts(cli, root)
    producer = root / "modules/git.yaml"
    contents = producer.read_text()
    field = "      path:\n        type: text\n"
    require(contents.count(field) == 1, "The installed checkout output contract changed")
    producer.write_text(contents.replace(field, field + "        required: true\n"))
    cfg = loads(read(config))
    cfg["compiler"]["contracts"] = str(root)
    configured = work / "transfer-provider.json"
    configured.write_bytes(canonical(cfg))
    args.extend(["--config", configured])
    intent["systems"].append({"name": "installer", "type": "helm", "config": {}})
    intent["workflows"][0]["steps"].append(deploy)
    sequence([proposal])
    good = command(3, *args, "--out", work / "resolved-transfer")
    require(good["status"] == "plan-ready-for-review" and not good["renderAuthorized"], "Native producer output did not reach the consumer")
    require([step["parameters"] for step in good["infrastructureScope"]["operations"]] ==
            [dict(step["inputs"], executionEnvironment="Praha") for step in (first, second)] and
            good["infrastructureScope"]["operations"][1]["valueFrom"] == second["valueFrom"],
            "Structured scope lost an optional operand or producer output")
    for name, substitute in (("literal", "source.path"), ("wrong-field", "ref:source.ok")):
        deploy["params"]["chart"] = substitute
        sequence([proposal])
        bad = command(4, *args, "--out", work / ("transfer-" + name))
        require(bad["status"] != "plan-ready-for-review" and not bad.get("renderAuthorized"), "An incorrect value source was accepted")


def verify_scoped_branches(root, cli, work, cfg, sequence, command):
    """Exercise retained branch and retry scopes against actual compiler projections."""
    from authoring_host.scope_regions import match_tasks
    source = loads(read(root / "conformance/structured-authoring/maintenance-window.proposal.json"))
    intent = source["response"]["normalizedIntent"]
    intent["systems"] = [{"name": "endpoint", "type": "rest", "config": {}}]
    conditional = intent["workflows"][0]["body"][0]
    scope = []
    for arm, path in (("then", "/active"), ("otherwise", "/deferred")):
        inputs = {"method": "GET", "path": path}
        conditional[arm] = [{"kind": "operation", "id": arm + "Call", "uses": "rest.call",
                             "capability": "CALL_API", "params": dict(system="endpoint", **inputs)}]
        scope.append({"uses": "rest.call", "capability": "CALL_API", "inputs": inputs,
                      "regionPath": [{"node": 1, "kind": "condition", "condition": "window", "arm": arm}]})
    declaration = work / "conditional-scope.json"
    deep = work / "too-deep"
    deep_path = [dict(scope[0]["regionPath"][0], condition=f"flag{i}") for i in range(29)]
    declaration.write_bytes(canonical([dict(scope[0], regionPath=deep_path)]))
    command(2, "plan", "Read the active record.", "--subject", "Night", "--using", "rest",
            "--scope-file", declaration, "--config", cfg, "--out", deep)
    require(not deep.exists(), "A workflow outside the host depth budget opened a session")
    crossed = work / "crossed-records"
    declaration.write_bytes(canonical([dict(scope[0], inputs=dict(method="POST", path="/deferred")),
                                       dict(scope[1], inputs=dict(method="GET", path="/active"))]))
    command(3, "plan", "Use method=POST path=/active. Otherwise use method=GET path=/deferred.",
            "--subject", "Night", "--using", "rest", "--scope-file", declaration,
            "--target", "jenkins", "--config", cfg, "--out", crossed)
    refused = command(4, "answer", "--run", crossed, "--reviewer", "ops", "--answer", "scope-cluster-role", "runner")
    require(refused["status"] == "implementation-unavailable" and not list(crossed.glob("attempt-*")),
            "A candidate with fields crossed between records reached the provider")
    declaration.write_bytes(canonical(scope))
    folder = work / "scoped-window"
    command(3, "plan", "Read /active during the maintenance window and /deferred otherwise.",
            "--subject", "Night", "--using", "rest", "--scope-file", declaration,
            "--target", "jenkins", "--out", folder)
    captured = command(3, "answer", "--run", folder, "--reviewer", "ops", "--answer", "scope-cluster-role", "runner")
    require(captured["status"] == "scope-ready", "Conditional operation scope was lost")
    for name, code in (("matched", 3), ("wrong-condition", 4), ("scheduled", 4), ("swapped", 4)):
        predicate = "extra" if name == "wrong-condition" else "window"
        intent["inputs"] = [dict(name=predicate, type="boolean", required=True)]
        conditional["when"] = "ref:" + predicate
        intent.pop("triggers", None)
        if name == "scheduled":
            intent["triggers"] = [dict(id="launch", type="SCHEDULE", workflows=["main"],
                                       schedule=dict(kind="CRON", expression="0 5 * * *"))]
        if name == "swapped":
            conditional["then"], conditional["otherwise"] = conditional["otherwise"], conditional["then"]
        sequence([source])
        view = command(code, "plan", "--from-scope", folder, "--config", cfg, "--out", work / ("window-" + name))
        expected = "plan-ready-for-review" if code == 3 else "scope-mismatch"
        require(view["status"] == expected and not view.get("renderAuthorized"), "Incorrect compiled branch review")

    retry_review = work / "native-failure-region"
    subprocess.run([cli, "proposal", root / "conformance/failure-regions/infrastructure-readiness.proposal.json",
                    "--out", retry_review], check=True, stdout=subprocess.DEVNULL, timeout=120)
    plan = loads(read(retry_review / "workflow-execution-plan-set.json"))["workflows"][0]["canonicalPlan"]
    attempt, = [node for node in plan["nodes"] if node["kind"] == "try"]
    protected = {"node": 1, "kind": "try", "arm": "body", "propagate": True}
    retry = {"node": 2, "kind": "retry", "arm": "body", "max": 3, "delay": "5s", "backoff": "fixed"}
    expected = [{"regionPath": [protected]}, {"regionPath": [protected, retry]},
                {"regionPath": [dict(protected, arm="errorHandler")]}]
    matched, problem = match_tasks([attempt], expected)
    require(problem is None and [node["semanticCapability"] for node in matched] == ["PROVISION", "VERIFY", "NOTIFY"],
            "The scoped author could not review the compiler's native retry and failure handler")
    retry["max"] = 2
    require(match_tasks([attempt], expected)[1], "The native retry limit was accepted under a different scope")


def verify_joined_outputs(work, cfg, sequence, command):
    """Capture a branch selection twice, then challenge the compiled field projections on replay."""
    action = dict(uses="rest.call", capability="CALL_API")
    choice = dict(node=1, kind="condition", condition="window", arm="then")
    left, right = dict(step=1, output="json"), dict(step=2, output="json")
    pair = dict(then=left, otherwise=right)
    steps = [
        dict(action, inputs=dict(method="GET", path="/active"), regionPath=[choice]),
        dict(action, inputs=dict(method="GET", path="/deferred"), regionPath=[dict(choice, arm="otherwise")]),
        dict(action, inputs=dict(method="POST", path="/audit"), valueFrom=dict(body=dict(join=pair))),
    ]
    goal = "Read /active during the window and /deferred otherwise. Send the selected JSON to /audit."
    args = [goal, "--subject", "Night", "--using", "rest", "--target", "jenkins"]
    declaration = work / "join-scope.json"
    for label, source in (
        ("direct", left),
        ("missing-arm", dict(join=dict(then=left))),
        ("reversed", dict(join=dict(then=right, otherwise=left))),
        ("different-types", dict(join=dict(then=dict(left, output="ok"), otherwise=dict(right, output="code")))),
    ):
        rejected = work / ("join-invalid-" + label)
        declaration.write_bytes(canonical([*steps[:2], dict(steps[2], valueFrom=dict(body=source))]))
        command(2, "plan", *args, "--scope-file", declaration, "--config", cfg, "--out", rejected)
        require(not rejected.exists(), f"Invalid {label} join opened a session")

    def answer(folder, key, value):
        return command(3, "answer", "--run", folder, "--reviewer", "ops", "--answer", key, value)

    captured, interactive = work / "join-captured", work / "join-interactive"
    declaration.write_bytes(canonical(steps))
    command(3, "plan", *args, "--scope-file", declaration, "--out", captured)
    file_scope = answer(captured, "scope-cluster-role", "runner")
    command(3, "plan", *args, "--out", interactive)
    answer(interactive, "scope-cluster-role", "runner sequence")
    for index, row in enumerate(steps, 1):
        answer(interactive, f"scope-step-{index}", json.dumps(row))
    entered = answer(interactive, "scope-step-4", "done")
    require(file_scope["status"] == entered["status"] == "scope-ready"
            and file_scope["infrastructureScope"]["operations"] == entered["infrastructureScope"]["operations"]
            and entered["infrastructureScope"]["operations"][2]["valueFrom"] == steps[2]["valueFrom"],
            "The interactive and file scopes disagree about the joined field")

    selections = {f"step{i}": dict(uses=row["uses"], systemType="rest") for i, row in enumerate(steps, 1)}
    sequence([{"response": {"sourceSelections": selections}}])
    view = command(3, "plan", "--from-scope", captured, "--config", cfg, "--out", work / "join-draft")
    require(view["status"] == "plan-ready-for-review" and not view["renderAuthorized"],
            "A declared output join did not produce a review-only draft")
    proposal = loads(read(view["proposalFile"]))
    body = proposal["response"]["normalizedIntent"]["workflows"][0]["body"]
    plan = loads(read(view["planFile"]))["workflows"][0]["canonicalPlan"]
    verify_joined_graph(body, plan)

    # Both fields exist and have the same type across arms. The compiler can accept
    # either pair, but only the original JSON pair was selected for the audit body.
    for arm in ("then", "otherwise"):
        alias = body[0][arm][-1]
        alias["value"] = alias["value"].removesuffix(".json") + ".ok"
    sequence([proposal])
    wrong = command(4, "plan", "--from-scope", interactive, "--config", cfg, "--out", work / "join-wrong-field")
    require(wrong["semanticAcceptance"] == "accepted" and wrong["graphDigest"] != view["graphDigest"]
            and wrong["status"] == "scope-mismatch" and not wrong["renderAuthorized"] and "planFile" not in wrong,
            "A compiler-valid change of both joined fields escaped the operator scope check")


def verify_joined_graph(body, plan):
    """Compare authored aliases and native graph edges without using the host scope matcher."""
    branch, merge, post = body
    decision, joined, consumer = plan["nodes"]
    require(branch["when"] == "ref:window" and decision["condition"] == "window",
            "The join is controlled by a different predicate")
    aliases, edges = [], []
    for arm, path in (("then", "/active"), ("otherwise", "/deferred")):
        get, value = branch[arm]
        producer, alias = decision[arm]
        result = producer["resultName"]
        name = value["id"].replace("-", "_")
        aliases.append(name)
        require(result == get["id"].replace("-", "_") and loads(producer["inputs"]["path"]) == path
                and loads(producer["inputs"]["method"]) == "GET"
                and value["kind"] == "value" and value["value"] == f"ref:{result}.json"
                and alias["kind"] == "set" and alias["detail"] == f"{name} = {result}.json",
                f"The {arm} arm lost its selected response field")
        edges.extend([(producer["id"], alias["id"], result), (alias["id"], joined["id"], name)])
    symbol = merge["id"].replace("-", "_")
    require(merge["kind"] == "merge" and merge["sources"] == ["ref:" + name for name in aliases]
            and joined["kind"] == "set" and joined["detail"] == f"{symbol} = merge({', '.join(aliases)})"
            and post["params"]["body"] == "ref:" + symbol and consumer["inputs"]["body"] == symbol
            and loads(consumer["inputs"]["method"]) == "POST" and loads(consumer["inputs"]["path"]) == "/audit",
            "The audit call bypassed the selected output")
    edges.append((joined["id"], consumer["id"], symbol))
    values = [edge for edge in plan["dependencyRelations"] if edge["kind"] == "VALUE"]
    require(all(edge["resolution"] == "RESOLVED" for edge in values)
            and sorted((edge["sourceNodeId"], edge["targetNodeId"], edge["channel"]) for edge in values) == sorted(edges),
            "The compiler did not resolve exactly the five declared data dependencies")


def verify_source_export(work, config, sequence, command, template, cli, counter):
    """Use only the original request to authorize a real installed target export."""
    import copy

    url = "https://github.com/river-lab/measurements.git"
    branches = ["Release/East-92", "Release/West-47"]
    runner = "ubuntu-latest"
    clauses = [f"Run Git on the existing {runner} to fetch branch {branch} from {url}" for branch in branches]
    goal = ", then ".join(clauses) + ". Never deploy."
    proposal = copy.deepcopy(template)
    intent = proposal["response"]["normalizedIntent"]
    intent["systems"] = [dict(name="source", type="git", config={})]
    steps = [dict(id=name, uses="git.checkout", capability="CHECKOUT",
                  params=dict(system="source", url=url, branch=branch, executionEnvironment=runner),
                  requires=["east"] if i else []) for i, (name, branch) in enumerate(zip(("east", "west"), branches))]
    intent["workflows"] = [dict(name="delivery", kind="CUSTOM", steps=steps)]
    scope, run = work / "covered-scope", work / "covered-run"
    opened = command(3, "plan", goal, "--target", "github-actions", "--out", scope)
    require(opened["status"] == "scope-ready" and
            [s["parameters"]["branch"] for s in opened["infrastructureScope"]["operations"]] == branches,
            "The original clauses did not bind both distinct occurrences before calling the provider")
    sequence([proposal])
    view = command(0, "plan", "--from-scope", scope, "--config", config, "--out", run)
    require(view["sourceGoalReview"] == {"state": "REQUIREMENTS_SATISFIED", "unmet": []}
            and view["placementReview"]["state"] == "matched" and not view["renderAuthorized"],
            "A placement match replaced independent source fidelity or rendered the preview")
    check = command(0, "check", "--run", run, "--json")
    require(check["criteria"] == "source" and check["graphDigest"] == view["graphDigest"]
            and {r["id"] for r in check["requirements"]} >= {"operation-1", "operation-2", "forbid-deploy"},
            "The installed compiler dropped an ordering or prohibition check")
    output = work / "covered-output"
    command(0, "export", "--run", run, "--out", output)
    workflow = (output / "github-actions.yml").read_text()
    require(workflow.count('uses: "actions/checkout@') == 2 and workflow.count("runs-on: ubuntu-latest") == 2
            and workflow.count('repository: "river-lab/measurements"') == 2 and "needs: [" in workflow
            and all(workflow.count(f'ref: "{branch}"') == 1 for branch in branches)
            and workflow.index(branches[0]) < workflow.index(branches[1]),
            "The exported workflow lost the runner, a repository, a branch or its prerequisite")
    for option in (("--expect", "CHECKOUT"), ("--target", "jenkins")):
        blocked = work / ("blocked-" + option[0][2:])
        command(2, "export", "--run", run, *option, "--out", blocked)
        require(not blocked.exists(), "A weaker criterion or changed target published a file")
    original = loads(read(view["proposalFile"]))
    for mutation in ("omit", "swap", "order", "tool", "runner", "qualification"):
        changed = copy.deepcopy(original)
        steps = changed["response"]["normalizedIntent"]["workflows"][0]["steps"]
        if mutation == "omit":
            steps.pop()
        elif mutation == "swap":
            for step, branch in zip(steps, reversed(branches)):
                step["params"]["branch"] = branch
        elif mutation == "order":
            steps[1]["requires"] = []
        elif mutation == "tool":
            changed["request"]["userText"] = goal.replace("Run Git", "Run Other", 1)
        elif mutation == "runner":
            steps[0]["params"]["executionEnvironment"] = "elsewhere"
        else:
            changed["request"]["userText"] = goal + " Only after a second approval."
        path = work / ("mutated-" + mutation + ".json")
        path.write_bytes(canonical(changed))
        out = work / ("detached-" + mutation)
        result = subprocess.run([cli, "proposal", path, "--target", "github-actions", "--render", "--out", out],
                                capture_output=True, timeout=120)
        review = loads(read(out / "proposal-review.json"))
        require(result.returncode in (2, 4) and not review["renderAuthorized"] and not (out / "github-actions.yml").exists()
                and review["targetDisposition"] == "withheld-for-fidelity",
                f"Native export did not enforce the original scoped instructions for {mutation}: {review}")
    Path(view["placementReviewFile"]).write_bytes(b"{}")
    withheld = work / "changed-receipt"
    command(2, "export", "--run", run, "--out", withheld)
    require(not withheld.exists() and counter.read_text() == "1", "Export trusted altered evidence or replayed the provider")


def verify_occurrences(cli, work, cfg, sequence, command, contracts, module, template):
    """Two identical producers and a consumer through a newly installed, randomly named module."""
    import copy

    proposal = copy.deepcopy(template)
    steps = proposal["response"]["normalizedIntent"]["workflows"][0]["steps"]
    steps[0]["id"] = "primary"
    steps.append(dict(copy.deepcopy(steps[0]), id="secondary", requires=["primary"]))
    steps.append(dict(copy.deepcopy(steps[0]), id="sink", requires=["secondary"]))
    steps[-1]["params"].update(channel="Day", receipt="ref:secondary.ok")
    prefix = f"Run {module} on the existing Ledger room to notify"
    first = prefix + " channel=Night receipt=false"
    goal = f"{first}, then {first}, then {prefix} channel=Day receipt=@2.ok"
    folder = work / "generated-occurrences"
    sequence([proposal])
    opened = command(3, "plan", goal, "--config", cfg, "--out", folder)
    require(opened["questions"][0]["id"] == "step-1-scope-target", "A scoped occurrence disappeared before dispatch")
    view = command(0, "answer", "--run", folder, "--reviewer", "ops", "--answer", "step-1-scope-target", "portable")
    require(view["sourceGoalReview"]["state"] == "REQUIREMENTS_SATISFIED"
            and len(view["placementReview"]["roles"]) == 3, "The repeated operations did not reach independent review")
    for label, receipt in (("other-producer", "ref:primary.ok"), ("other-output", "ref:secondary.delivered"),
                           ("substitute", True)):
        mutated = loads(read(view["proposalFile"]))
        mutated["response"]["normalizedIntent"]["workflows"][0]["steps"][-1]["params"]["receipt"] = receipt
        path, out = work / (label + ".json"), work / label
        path.write_bytes(canonical(mutated))
        result = subprocess.run([cli, "proposal", path, "--contracts", contracts, "--out", out],
                                capture_output=True, timeout=120)
        report = loads(read(out / "request-fidelity-review.json"))
        require(result.returncode == 4 and report["state"] == "VIOLATED" and
                report["requirements"][-1]["code"] == "FIDELITY_OPERATION_PRODUCER",
                f"An equally typed replacement was not rejected by the source review for {label}: {report}")

    # Independent language-neutral criteria are private, including on the repair path.
    quotes = ["Odešli noční hlášení bez potvrzení. ", "Postup opakuj. ", "Pro denní hlášení použij výsledek druhého odeslání."]
    request = dict(userText="".join(quotes), context={}, mode="DRAFT")
    criteria = dict(formatVersion=9, request=request, origin="REVIEWER_AUTHORED", confirmation="CONFIRMED",
                    reviewerId="independent-operator", requirements=[])
    for n, quote in enumerate(quotes, 1):
        inputs = dict(channel="Day" if n == 3 else "Night", executionEnvironment="Ledger room")
        check = dict(kind="operation-at", position=n, implementation=module, action="deliver", capability="NOTIFY", inputs=inputs)
        if n == 3:
            check["valueFrom"] = {"receipt": {"step": 2, "output": "ok"}}
        else:
            inputs["receipt"] = False
        criteria["requirements"].append(dict(id=f"private-occurrence-{n}", sourceQuote=quote, check=check))
    path, reviewed = work / "reviewed-sequence.json", work / "independent-sequence"
    path.write_bytes(canonical(criteria))
    sequence([proposal])
    result = command(0, "plan", request["userText"], "--config", cfg, "--requirements", path, "--out", reviewed)
    public = read(reviewed / "attempt-000/provider-request.json")
    require(result["requestFidelity"] == "requirements-satisfied" and "sourceGoalReview" not in result
            and b"private-occurrence" not in public and b"independent-operator" not in public,
            "The host disclosed independent criteria or mislabeled human review as automatic coverage")
    criteria["requirements"].pop()
    path.write_bytes(canonical(criteria))
    rejected = work / "truncated-sequence"
    command(2, "plan", request["userText"], "--config", cfg, "--requirements", path, "--out", rejected)
    require(not rejected.exists(), "A truncated review was sent to the provider")


def verify_module_operations(work, cfg, sequence, command, contracts, tag):
    """Add two modules after packaging. Neither the file names nor the operation labels are in the release."""
    owners = ["instrument" + tag, "ledger" + tag]
    local = "OBSERVATION_" + tag.upper()
    field, argument = "reading" + tag, "entry" + tag
    key, zone, decoy = "selector" + tag, "partition" + tag, "other" + tag
    choices, names = [], []
    for index, owner in enumerate(owners):
        system, action = owner + "Port", "action" + tag
        label = "Measure the sample" if index == 0 else "Record the sample"
        slot = {"type": "number", "required": True}
        inputs = {k: {"type": "text", "required": True} for k in (key, zone, decoy)}
        if index:
            inputs[argument] = slot
        resource = dict(resource=owner + ".sample", parameter=key, scopeParameter=zone)
        definition = dict(kind="action", targetTypes=[system], operation=dict(name=local, description=label),
                          input=inputs, output={} if index else {field: slot},
                          effects={"creates" if index else "reads": [resource]}, safety={"destructive": False})
        module = dict(kind="FlowModule", name=owner, version="1.0", description=label,
                      systemTypes={system: dict(input={})}, actions={action: definition})
        (contracts / "modules" / (owner + (".yaml" if index else ".yml"))).write_bytes(canonical(module))
        choices.append(dict(uses=owner + "." + action, systemType=system))
        names.append(owner + ":" + local)
    address = f" {key}=North {zone}=Grid {decoy}=North"
    read_call = "Use " + choices[0]["uses"] + " " + names[0] + address
    write_call = "Use " + choices[1]["uses"] + " " + names[1] + address
    goal = f"{read_call}, then {read_call}, then {write_call} {argument}=@1.{field}."
    sequence([{"response": {"sourceSelections": dict(step1=choices[0], step2=choices[0], step3=choices[1])}}])
    invalid = work / "module-operation-missing"
    command(2, "plan", goal.replace(names[1], names[1] + "_MISSING"), "--config", cfg, "--out", invalid)
    require(not invalid.exists(), "A fabricated module operation reached dispatch")
    folder = work / "module-operations"
    result = command(0, "plan", goal, "--config", cfg, "--out", folder)
    public = loads(read(folder / "attempt-000/provider-request.json"))["input"]
    plan = loads(read(folder / "attempt-000/review/execution-plan.json"))
    require(result["sourceGoalReview"]["state"] == "REQUIREMENTS_SATISFIED"
            and {row["capability"] for row in public["capabilityCatalog"] if ":" in row["capability"]} == set(names)
            and not {"requirements", "reviewerId"}.intersection(public)
            and [task["semanticCapability"] for task in plan["tasks"]] == [names[0], names[0], names[1]]
            and [task["effectModel"][0]["operation"] for task in plan["tasks"]] == ["READ", "READ", "CREATE"]
            and all("operation." + name in plan["requiredCapabilities"] for name in names),
            "An installed operation lost its namespace, effects or target obligations")
    canonical_plan = loads(read(folder / "attempt-000/review/canonical-execution-plan.json"))
    require([node["effectModel"] for node in canonical_plan["nodes"]] == [task["effectModel"] for task in plan["tasks"]],
            "The canonical projection changed a resource role")
    targets = loads(read(folder / "attempt-000/review/proposal-review.json"))["resourceTargets"]
    require(len(targets) == 3 and len({row["nodeId"] for row in targets}) == 3
            and {row["planNodeId"]: (row["capability"], row["parameters"]) for row in targets}
            == {node["id"]: (node["semanticCapability"], [key]) for node in canonical_plan["nodes"]},
            "Repeated actions did not retain separate review targets")
    offered = {row["uses"]: row["resourceEffects"] for row in public["moduleBindings"]}
    for index, task in zip((0, 0, 1), plan["tasks"]):
        effect, = task["effectModel"]
        require(task["effectModel"] == offered[choices[index]["uses"]]
                and effect["resource"] == owners[index] + ".sample"
                and effect["resourceBinding"] == dict(parameter=key, scopeParameter=zone),
                "A role changed between the installed contract, provider and plan")
    steps = loads(read(result["proposalFile"]))["response"]["normalizedIntent"]["workflows"][0]["steps"]
    require(steps[2]["params"][argument] == "ref:step_1." + field,
            "The reference was redirected to the adjacent producer")

    # The caller selects the installation for replay. A path change is harmless,
    # but a change in effects is significant even if all public fields match.
    import shutil
    moved = work / "relocated-module-operations"
    shutil.copytree(contracts, moved)
    check = ("check", "--run", folder, "--contracts", moved, "--json")
    replay = command(0, *check)
    require(replay["criteria"] == "source" and replay["sessionStatus"] == "accepted",
            "The unchanged, relocated installation failed source review")
    descriptor = moved / "modules" / (owners[0] + ".yml")
    edited = loads(read(descriptor))
    action = edited["actions"][choices[0]["uses"].split(".")[1]]
    # Both inputs have the same value. Their distinct roles still affect replay.
    action["effects"]["reads"][0]["parameter"] = decoy
    descriptor.write_bytes(canonical(edited))
    command(2, *check)
    action["effects"] = {"writes": [owners[0] + ".sample"]}
    descriptor.write_bytes(canonical(edited))
    command(2, *check)


def verify_named_sequence(work, cfg, sequence, command, module):
    """Use only the published action and its typed output. No placement or private layout."""
    action = module + ".deliver"
    goal = f"Use {action} NOTIFY channel=North receipt=false, then Use {action} NOTIFY channel=South receipt=@1.ok."
    choice = dict(uses=action, systemType="notify")
    sequence([{"response": {"sourceSelections": dict(step1=choice, step2=choice)}}])
    invalid = work / "named-invalid"
    command(2, "plan", goal.replace("@1.ok", "@1.undeclared"), "--config", cfg, "--out", invalid)
    require(not invalid.exists(), "An unknown projected field reached the provider")
    folder = work / "named-operations"
    result = command(0, "plan", goal, "--config", cfg, "--out", folder)
    public = loads(read(folder / "attempt-000/provider-request.json"))["input"]
    require(result["sourceGoalReview"]["state"] == "REQUIREMENTS_SATISFIED"
            and not {"placementReview", "infrastructureScope"}.intersection(result)
            and not {"infrastructureScope", "requirements", "reviewerId"}.intersection(public)
            and [binding["uses"] for binding in public["moduleBindings"]] == [action]
            and public["sourceSequence"][1]["valueFrom"] == {"receipt": {"step": 1, "output": "ok"}},
            "The named operation lost its field, selected a placement or exposed unrelated contracts")
    steps = loads(read(result["proposalFile"]))["response"]["normalizedIntent"]["workflows"][0]["steps"]
    require(steps[0]["params"]["receipt"] is False and steps[1]["params"]["receipt"] == "ref:step_1.ok"
            and steps[1]["requires"] == [steps[0]["id"]],
            "The named operation lost a typed input, producer or prerequisite")


def verify_unscoped_occurrences(work, cfg, sequence, command, module):
    """Commission a fresh installed contract with neither region paths nor reviewer criteria in the model input."""
    clauses = [
        f"Wenn bereit wahr ist, {module}.inspect resource=West höchstens 4 Mal, 7 Sekunden Abstand. ",
        f"Sonst {module}.deliver channel=East receipt=false. ",
        f"Bei Fehler {module}.deliver channel=Ops receipt=true und fahre fort.",
    ]
    goal = "".join(clauses)
    outer = dict(node=1, kind="try", arm="body", propagate=False)
    choice = dict(node=1, kind="condition", arm="then", condition="bereit")
    retry = dict(node=1, kind="retry", arm="body", max=4, delay="7s", backoff="fixed")
    checks = [
        ("inspect", "VERIFY", dict(resource="West"), [outer, choice, retry]),
        ("deliver", "NOTIFY", dict(channel="East", receipt=False), [outer, dict(choice, arm="otherwise")]),
        ("deliver", "NOTIFY", dict(channel="Ops", receipt=True), [dict(outer, arm="errorHandler")]),
    ]
    rules = []
    for index, (action, capability, params, regions) in enumerate(checks, 1):
        check = dict(kind="operation-at", position=index, implementation=module, action=action, capability=capability,
                     regionPath=regions, inputs=params, valueFrom={})
        rules.append(dict(id=f"unseen-{index}", sourceQuote=clauses[index-1], check=check))
    criteria = work / "separate-criteria.json"
    criteria.write_bytes(canonical(dict(formatVersion=10, request=dict(mode="DRAFT", userText=goal, context={}),
                                        origin="REVIEWER_AUTHORED", confirmation="CONFIRMED",
                                        reviewerId="separate-reviewer", requirements=rules)))
    folder = work / "unscoped-conditions"
    profile = loads(read(cfg))
    profile["provider"]["includeModuleBindings"] = True
    settings = work / "free-text-provider.json"
    settings.write_bytes(canonical(profile))
    selections = dict(then1=module + ".inspect", otherwise1=module + ".deliver", handler1=module + ".deliver")
    sequence([{"response": {"catalogSelections": selections}}])
    view = command(0, "plan", goal, "--config", settings, "--requirements", criteria, "--out", folder)
    public = read(folder / "attempt-000/provider-request.json")
    require(view["requestFidelity"] == "requirements-satisfied" and
            all(marker not in public for marker in (b"unseen-", b"separate-reviewer", b"controlLayout", b"regionPath")),
            "The public request did not independently produce the required control tree")


def verify_structured_occurrences(cli, work, cfg, sequence, command, contracts, module):
    """Use actual profile binding selections, then independently review the compiled result."""
    import copy

    protected = dict(node=1, kind="try", arm="body", propagate=True)
    choice = dict(node=1, kind="condition", condition="step_1", arm="then")
    handler = dict(protected, arm="errorHandler")
    fallback = dict(protected, propagate=False)
    alternative = dict(choice, condition="system_s1")
    retry = dict(node=1, kind="retry", arm="body", max=3, delay="5s", backoff="fixed")
    dispatch = dict(uses=module + ".deliver", capability="NOTIFY", inputs=dict(channel="Night", receipt=False))
    steps = [
        dict(dispatch, regionPath=[protected, choice]),
        dict(dispatch, regionPath=[protected, choice], inputs=dict(channel="Audit"),
             valueFrom={"receipt": dict(step=1, output="ok")}),
        dict(uses=module + ".inspect", capability="VERIFY", inputs=dict(resource="Archive"),
             regionPath=[protected, dict(choice, arm="otherwise"), retry]),
        dict(dispatch, regionPath=[handler, fallback], inputs=dict(channel="Failure", receipt=False)),
        dict(dispatch, regionPath=[handler, dict(fallback, arm="errorHandler"), alternative],
             inputs=dict(channel="Backup", receipt=False)),
        dict(dispatch, regionPath=[handler, dict(fallback, arm="errorHandler"), dict(alternative, arm="otherwise")],
             inputs=dict(channel="Duty", receipt=False)),
    ]
    quotes = ["V okně odešli hlášení. ", "Předej výsledek auditu. ",
              "Jinak třikrát ověř archiv s odstupem pěti sekund. ", "Při chybě upozorni obsluhu. ",
              "Pokud upozornění selže a je dostupná záloha, informuj ji. ",
              "Jinak informuj službu. Po náhradním upozornění předej původní chybu dál."]
    goal = "".join(quotes)
    declaration = work / "nested-scope.json"
    args = [goal, "--config", cfg, "--subject", "Ledger room", "--using", module, "--scope-file", declaration]
    invalid = copy.deepcopy(steps)
    invalid[-1].update(inputs=dict(channel="Failure"), valueFrom=steps[1]["valueFrom"])
    declaration.write_bytes(canonical(invalid))
    rejected = work / "unavailable-in-handler"
    command(2, "plan", *args, "--out", rejected)
    require(not rejected.exists(), "A failure handler with an unavailable input reached the provider")

    declaration.write_bytes(canonical(steps))
    selections = {f"step{i}": dict(uses=row["uses"], systemType="notify") for i, row in enumerate(steps, 1)}
    sequence([{"response": {"sourceSelections": selections}}])
    folder = work / "nested-draft"
    command(3, "plan", *args, "--out", folder)
    command(3, "answer", "--run", folder, "--reviewer", "ops", "--answer", "scope-cluster-role", "runner")
    view = command(3, "answer", "--run", folder, "--reviewer", "ops", "--answer", "step-1-scope-target", "portable")
    require(view["status"] == "plan-ready-for-review" and not view.get("renderAuthorized")
            and len(view["placementReview"]["roles"]) == len(steps), "A complete nested scope was not preserved")
    proposal = loads(read(view["proposalFile"]))
    body = proposal["response"]["normalizedIntent"]["workflows"][0]["body"]
    branch = body[0]["body"][0]
    producer, consumer = branch["then"]
    output = producer["id"].replace("-", "_")
    inner, = body[0]["onFailure"]
    backup, = inner["onFailure"]
    require(branch["when"] == "ref:step_1" and output != "step_1"
            and consumer["params"]["receipt"] == f"ref:{output}.ok" and producer["id"] in consumer["requires"]
            and not branch["otherwise"][0]["body"][0].get("requires")
            and inner["disposition"] == "recover" and body[0]["disposition"] == "propagate"
            and backup["when"] == "ref:system_s1" and producer["params"]["system"] != "system_s1"
            and not any(op.get("requires") for op in [*inner["body"], *backup["then"], *backup["otherwise"]]),
            "The nested handler changed a binding, disposition or dependency")

    # The independent review has neither the operator scope nor its draft approval.
    request = dict(userText=goal, context={}, mode="DRAFT")
    criteria = dict(formatVersion=10, request=request, origin="REVIEWER_AUTHORED", confirmation="CONFIRMED",
                    reviewerId="separate-reviewer", requirements=[])
    for n, (quote, row) in enumerate(zip(quotes, steps), 1):
        check = dict(kind="operation-at", position=n, implementation=module, action=row["uses"].split(".")[1],
                     capability=row["capability"], regionPath=row["regionPath"],
                     inputs=dict(row["inputs"], executionEnvironment="Ledger room"), valueFrom=row.get("valueFrom", {}))
        criteria["requirements"].append(dict(id=f"private-step-{n}", sourceQuote=quote, check=check))
    path, reviewed = work / "nested-requirements.json", work / "nested-reviewed"
    path.write_bytes(canonical(criteria))
    sequence([proposal])
    result = command(0, "plan", goal, "--config", cfg, "--requirements", path, "--out", reviewed)
    public = read(reviewed / "attempt-000/provider-request.json")
    require(result["requestFidelity"] == "requirements-satisfied" and "sourceGoalReview" not in result
            and b"private-step" not in public and b"separate-reviewer" not in public and b"controlLayout" not in public,
            "The reviewed control criteria were exposed to the provider or mistaken for a source reading")

    for label in ("propagation", "predicate", "attempts", "delay", "arms"):
        mutant = loads(read(result["proposalFile"]))
        intent = mutant["response"]["normalizedIntent"]
        attempt = intent["workflows"][0]["body"][0]
        branch = attempt["body"][0]
        if label == "propagation":
            attempt["disposition"] = "recover"
        elif label == "predicate":
            intent["inputs"][0]["name"] = "override"
            branch["when"] = "ref:override"
        elif label == "attempts":
            branch["otherwise"][0]["maxAttempts"] = 2
        elif label == "delay":
            branch["otherwise"][0]["delaySeconds"] = 6
        else:
            branch["then"], branch["otherwise"] = branch["otherwise"], branch["then"]
        candidate, out = work / f"changed-{label}.json", work / f"changed-{label}"
        candidate.write_bytes(canonical(mutant))
        checked = subprocess.run([cli, "proposal", candidate, "--contracts", contracts, "--requirements", path, "--out", out],
                                 capture_output=True, timeout=120)
        report = loads(read(out / "request-fidelity-review.json"))
        require(checked.returncode == 4 and report["state"] == "VIOLATED" and
                any(item["code"] == "FIDELITY_OPERATION_REGION" for item in report["requirements"]),
                f"Expected a compiled region mismatch for {label}, got {report}")
