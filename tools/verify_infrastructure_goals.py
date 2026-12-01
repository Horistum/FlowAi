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
            "params": {"system": "release-tools", "release": "Glacier", "chart": "charts/payments"}, "requires": []}
    intent["workflows"] = [{"name": "delivery", "kind": "CUSTOM", "steps": [step]}]
    sequence([proposal])
    draft = work / "draft"
    final = command(3, "plan", "--from-scope", folder, "--config", cfg, "--out", draft)
    request = loads(read(draft / "attempt-000/provider-request.json"))["input"]
    require(request["request"]["userText"] == configured and request["infrastructureScope"] == scope and
            len(request["userAnswers"]) == 3, "The provider did not receive the original goal and recorded decisions")
    require(final["status"] == "plan-ready-for-review" and not final["renderAuthorized"], "The Helm draft was not reviewed")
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

    # A compiler-valid replacement on the wrong release must not reappear as a successful draft.
    step["params"]["release"] = "Alpine-9"
    sequence([proposal])
    different = command(4, "plan", "--from-scope", folder, "--config", cfg, "--out", work / "substituted")
    require(different["status"] == "scope-mismatch" and "planFile" not in different,
            "Cluster name silently replaced the Helm release")
    step["params"].update(release="Glacier", namespace="Alpine-9")
    sequence([proposal])
    extra = command(4, "plan", "--from-scope", folder, "--config", cfg, "--out", work / "extra")
    require(extra["status"] == "scope-mismatch" and "planFile" not in extra, "The cluster name became an implicit namespace")
    counter.unlink(missing_ok=True)
