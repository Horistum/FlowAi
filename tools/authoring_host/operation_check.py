# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Check a saved portable candidate against the caller's operation expectations."""
from dataclasses import dataclass
import getpass
import json
from pathlib import Path
import tempfile

from .contracts import HostError, canonical, digest, loads, public_contracts, read, require, requirements
from . import infrastructure, placement, release_reference
from .operation_expectations import expected_checks
from .presentation import describe_selector, display_value, load_session, proposed_arguments, workflow_operations
from .target_output import export_result
from .transport import (compiler_environment, contract_options, invoke, read_capability_catalog, source_goal_coverage,
                        verify_source_target)


def add_command(commands):
    parser = commands.add_parser("check", help="Check operations, literal arguments and order in a saved plan")
    parser.add_argument("--only", action="store_true", help="Require exactly the listed operation occurrences")
    parser.add_argument("--run", type=Path, required=True, help="Existing flow-author session directory")
    parser.add_argument("--json", action="store_true", help="Print the compiler assessment and individual findings as JSON")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--placement", action="store_true", help="Recompile and verify saved destination and runner evidence")
    mode.add_argument("--contracts", type=Path, help="Check with this explicit contract root and the installed compiler")
    _review_arguments(parser)
    export = commands.add_parser("export", help="Review a proposal and write its compiler-authorized target file")
    export.set_defaults(only=True)
    source = export.add_mutually_exclusive_group(required=True)
    source.add_argument("--run", type=Path, help="Existing flow-author session directory")
    source.add_argument("--proposal", type=Path, help="Proposal JSON file, including its original request")
    export.add_argument("--target", help="Compiler target identifier, required if the request does not name one")
    export.add_argument("--out", type=Path, required=True, help="Directory for the target file")
    _review_arguments(export)


def _review_arguments(parser):
    parser.add_argument("--requirements", type=Path, help="Independent confirmed requirements for this exact request")
    parser.add_argument("--expect", action="append", nargs="+", metavar="TERM", default=[],
                        help="Required capability followed by optional name=value arguments. Repeat for more operations")
    parser.add_argument("--forbid", action="append", default=[], metavar="CAPABILITY",
                        help="Reject a plan containing this operation. Repeat for additional exclusions")
    parser.add_argument("--in-order", action="store_true", help="Require each listed operation to precede the next")


def _checked_capabilities(value):
    if isinstance(value, list):
        for item in value:
            yield from _checked_capabilities(item)
    elif isinstance(value, dict):
        if "capability" in value:
            yield value["capability"]
        for key, item in value.items():
            if key != "parameters":
                yield from _checked_capabilities(item)


def _show_findings(rules, results, mode, intent):
    mismatched = set()
    for rule, result in zip(rules, results):
        check, state = rule["check"], result["state"]
        if mode == "source":
            if check["kind"] == "literal-parameter":
                print(state, "source requirement:", display_value(check["parameter"]), "=", display_value(check["expected"]))
            else:
                print(state, "source requirement:", display_value(rule["id"]), display_value(rule["sourceQuote"]))
        elif mode in ("retained", "independent"):
            print(state, "requirement:", display_value(rule["id"]), display_value(check["kind"]))
            if state not in ("SATISFIED", "NOT_EVALUATED"):
                print("  Expected:", display_value(check))
                if result.get("code"):
                    print("  Compiler finding:", display_value(result["code"]))
                mismatched.update(_checked_capabilities(check))
        elif check["kind"] == "before":
            print(state, "order:", describe_selector(check["before"]), "before", describe_selector(check["after"]))
        elif check["kind"] == "forbid-capability":
            if mode != "complete" or state != "SATISFIED":
                print(state, "excluded operation:", check["capability"])
        else:
            label = f"expected count {check['maximum']}:" if "maximum" in check else "required operation:"
            print(state, label, describe_selector(check["selector"]))
            if state != "SATISFIED" and check["selector"]["parameters"]:
                mismatched.add(check["selector"]["capability"])
    if mismatched and intent:
        for args in proposed_arguments(intent, mismatched):
            print("Proposed arguments:", args)


@dataclass(frozen=True)
class ReviewInputs:
    proposal: bytes
    criteria: bytes
    mode: str
    saved_graph: str | None = None
    session_status: str | None = None
    scoped_export: tuple | None = None


def _expected_criteria(args, compiler, request, folder=None):
    catalog = (read_capability_catalog([str(compiler)], 120) if args.only else
               loads(read(folder / "contracts.json"))["capabilityCatalog"])
    checks = expected_checks(args.expect, args.forbid, args.in_order, catalog, args.only)
    rules = [{"id": f"check-{i}", "sourceQuote": request["userText"], "check": c} for i, c in enumerate(checks, 1)]
    return canonical({"formatVersion": 2, "request": request, "origin": "REVIEWER_AUTHORED",
                      "reviewerId": getpass.getuser(), "confirmation": "CONFIRMED", "requirements": rules})


def _independent(args, request):
    require(not (args.expect or args.forbid or args.in_order or (args.command == "check" and args.only)),
            "Use either a requirements file or inline expectations")
    criteria = read(args.requirements)
    document = requirements(criteria, request)
    require(canonical(document["request"]) == canonical(request) and
            document["origin"] == "REVIEWER_AUTHORED" and document["confirmation"] == "CONFIRMED",
            "Independent requirements must be confirmed by a reviewer for this exact request")
    return criteria, "independent"


def _criteria(args, compiler, request, folder=None, *, contracts=None):
    source, unresolved, _ = source_goal_coverage([str(compiler)], request, 120, contracts=contracts)
    supplied = args.expect or args.forbid or args.in_order
    if unresolved and (args.command == "export" or not (supplied or args.requirements)):
        detail = ", ".join(display_value(text) for text in unresolved)
        raise HostError("Automatic review does not cover this whole goal. Unconsumed: " + detail +
                        ". Revise the goal before exporting. Use check --expect to inspect individual operations.")
    if unresolved and not getattr(args, "json", False):
        print("Source clauses outside this check:", ", ".join(display_value(text) for text in unresolved))
    if args.requirements:
        return _independent(args, request)
    if not supplied:
        require(source is not None, "Automatic review does not cover this whole goal. Supply independent expectations with --expect.")
        return canonical(source["requirements"]), "source"
    return _expected_criteria(args, compiler, request, folder), "complete" if args.only else "listed"


def _saved_candidate(args):
    folder = args.run.absolute()
    require((folder / "state.json").is_file(), "Specify a saved flow-author session with --run")
    state = load_session(folder)
    attempt = state["attempts"][-1] if state["attempts"] else {}
    graph = attempt.get("review", {}).get("graphDigest")
    require(graph and attempt["review"].get("semanticAcceptance") == "accepted",
            "This session has no compiler-admitted candidate to check")
    name = attempt["directory"] + "/proposal.json"
    require(name in state["files"] and Path(attempt["directory"]).name == attempt["directory"],
            "Missing retained proposal")
    proposal = read(folder / name)
    require(digest(proposal) == state["files"][name], "Retained proposal changed")
    request = loads(read(folder / "request.json"))
    candidate = loads(proposal)
    require(candidate["request"] == request, "Retained proposal and session refer to different requests")
    return folder, state, attempt, graph, proposal, request


def _retained_placement(compiler, folder, state, attempt, request):
    from .session import _scope_review, _selected_bindings_match
    from .transport import module_bindings, target_ids
    require(attempt.get("placementReview") == attempt["directory"] + "/placement-review.json"
            and attempt["placementReview"] in state["files"], "This attempt has no independently recorded placement review")
    contracts = loads(read(folder / "contracts.json"))
    captured = contracts["infrastructureGoal"]
    config = {"compiler": {"argv": [str(compiler)]}, "budget": {"timeoutSeconds": 120}}
    contract, _, original = source_goal_coverage([str(compiler)], request, 120)
    require(original, "The installed compiler no longer recognizes this scope")
    context = request.get("context", {})
    installed = module_bindings(config)
    source = infrastructure.capture(original, captured["orchestrationTarget"], context.get("target"), target_ids(config),
                                    captured.get("declarations"), request["userText"] if context.get("operationScope") else None)
    infrastructure.retain_named_fields(source, installed, request["userText"])
    restored = _scope_review(folder, state)
    scope = restored["scope"]
    require(source == captured and restored == state["infrastructureReview"] and restored["status"] == infrastructure.READY
            and _selected_bindings_match(scope, contracts["moduleBindings"], installed),
            "The original source, module contracts or placement decisions changed")
    retained, _ = placement.inspect(folder / attempt["directory"] / "review", scope, attempt["review"])
    require(retained and canonical(retained) == read(folder / attempt["placementReview"]), "Placement receipt changed")
    return scope, retained, contract


def _check_placement(args, compiler):
    require(not (args.expect or args.forbid or args.in_order or args.requirements or args.only),
            "Check placement separately from operation expectations")
    folder, state, attempt, graph, proposal, request = _saved_candidate(args)
    scope, retained, _ = _retained_placement(compiler, folder, state, attempt, request)
    with tempfile.TemporaryDirectory(prefix="flow-placement-") as work:
        path, out = Path(work) / "proposal.json", Path(work) / "review"
        path.write_bytes(proposal)
        command = [str(compiler), "proposal", str(path), "--out", str(out)]
        if scope["orchestrationTarget"]:
            command.extend(["--target", scope["orchestrationTarget"]])
        process = invoke(command, b"", 120, compiler_environment())
        require(not process["failure"] and (out / "proposal-review.json").is_file(), "Placement replay failed")
        review = loads(read(out / "proposal-review.json"))
        require(review["exitCode"] == process["returncode"] and review["semanticAcceptance"] == "accepted"
                and review["graphDigest"] == graph and review["inputSource"]["sha256"] == digest(proposal),
                "The installed compiler could not reproduce this proposal and graph")
        current, mismatch = placement.inspect(out, scope, review)
        require(current and all(current[k] == v for k, v in retained.items() if k != "evidenceSha256"),
                "The installed compiler produced different placement evidence")
    if args.json:
        print(json.dumps(current, ensure_ascii=False))
    else:
        print("Placement review:", current["state"])
        for item in current["roles"]:
            print("Step", item["operation"], item["role"], display_value(item["expected"]),
                  "graph", item["graph"], "target", item["projection"])
        print("Placement alone does not authorize export.")
    return 4 if mismatch or current["targetDisposition"] == "blocked" else 0 if current["state"] == "matched" else 3


def _verify_module_operations(compiler, folder, proposal, *, contracts=None):
    """A saved name cannot be replayed against a different installed meaning."""
    from .transport import module_bindings
    intent = loads(proposal)["response"].get("normalizedIntent", {})
    selected = {(step["capability"], step.get("uses")) for flow in intent.get("workflows", [])
                for step in workflow_operations(flow) if ":" in step["capability"]}
    if not selected:
        return False
    captured = loads(read(folder / "contracts.json"))
    installed = module_bindings({"compiler": {"argv": [str(compiler)], "contracts": contracts},
                                 "budget": {"timeoutSeconds": 120}})

    def definitions(bindings):
        infrastructure.installed_catalog([], bindings)
        return {name: row for row in bindings for name in row["capabilities"] if (name, row["uses"]) in selected}

    current = definitions(installed)
    require(len(current) == len(selected), "The original module operation or its binding changed")
    if "moduleBindings" in captured:
        previous = definitions(captured["moduleBindings"])
        require(canonical(previous) == canonical(current), "The original module operation or its binding changed")
    else:
        # Without provider hints, only an explicit, byte-identical installation
        # can reproduce the original declarations. Never follow a saved path.
        require(contracts is not None and public_contracts(contracts)["modules"] == captured.get("modules"),
                "Use --contracts with the original module declarations")
    return True


def _saved_inputs(args, compiler, *, contracts=None):
    folder, state, attempt, graph, proposal, request = _saved_candidate(args)
    if contracts is not None:
        # Binding rows omit private fields and effects. Compare the complete captured
        # descriptor set before asking the current compiler to reproduce the graph.
        original = loads(read(folder / "contracts.json"))
        require(public_contracts(contracts)["modules"] == original.get("modules"),
                "The explicit contract root differs from the saved module declarations")
    qualified = _verify_module_operations(compiler, folder, proposal, contracts=contracts)
    require(not (qualified and args.command == "check" and args.only),
            "A complete module operation check needs retained source criteria or a requirements file")
    require(state["status"] != "scope-mismatch", "The compiled operation differs from the retained infrastructure decisions")
    exporting = args.command == "export"
    supplied = bool(args.expect or args.forbid or args.in_order)
    retained = attempt.get("requirementsFile")
    source = retained in state["files"] and loads(read(folder / retained))["origin"] == "SOURCE_DECLARED"
    if exporting:
        if state.get("infrastructureReview") or attempt.get("placementReview"):
            require(source and state["status"] == "accepted" and not supplied and not args.requirements,
                    "Scoped export requires the complete original source review without replacement criteria")
            scope, placement_receipt, contract = _retained_placement(compiler, folder, state, attempt, request)
            target = scope["orchestrationTarget"]
            require(target and args.target in (None, target) and placement_receipt["state"] == "matched"
                    and placement_receipt["targetDisposition"] == "executable",
                    "Export needs a matching executable preview of the same target")
            require(contract and "sourceInputs" in scope and state["requirementsFile"] == retained
                    and read(folder / retained) == canonical(contract["requirements"]),
                    "The original source obligations changed")
            receipt = loads(read(folder / attempt["directory"] / "review/request-fidelity-review.json"))
            require(receipt["state"] == "REQUIREMENTS_SATISFIED" and receipt["origin"] == "SOURCE_DECLARED"
                    and receipt["graphDigest"] == graph and receipt["requirementsSource"]["sha256"] == state["files"][retained],
                    "Missing satisfied source review for this graph")
            require(not args.out.resolve().is_relative_to(folder.resolve()), "Choose an output directory outside the session")
            return ReviewInputs(proposal, canonical(contract["requirements"]), "source", graph, state["status"],
                                (scope, placement_receipt))
        # Source-derived failures can be replayed to show exactly which clause
        # blocked export. The native gate still runs on the original request.
        statuses = {"accepted", "plan-ready-for-review", "target-blocked"}
        if source:
            statuses.add("fidelity-violation")
        require(state["status"] in statuses, "Resolve the outstanding session review before exporting a target file")
        require(not args.out.resolve().is_relative_to(folder.resolve()), "Choose an output directory outside the session")
        if "contracts.json" in state["files"]:
            captured = loads(read(folder / "contracts.json")).get("sourceTarget")
            if captured is not None:
                verify_source_target([str(compiler)], request, 120, captured)
    if args.requirements:
        criteria, mode = _independent(args, request)
        require(not retained or source or digest(criteria) == state["files"].get(retained),
                "This session already has independent criteria. Use the retained requirements")
        if exporting:
            require(not state["requirementsFile"] or retained, "Missing the criteria for this attempt")
        return ReviewInputs(proposal, criteria, mode, graph, state["status"])
    if retained and (exporting or not supplied):
        receipt_name = attempt["directory"] + "/review/request-fidelity-review.json"
        require(retained in state["files"] and receipt_name in state["files"], "Missing original requirements or receipt")
        criteria = read(folder / retained)
        original = loads(read(folder / receipt_name))
        require(digest(criteria) == state["files"][retained] == original["requirementsSource"]["sha256"]
                and original["graphDigest"] == graph, "Retained requirements changed")
        if not supplied:
            return ReviewInputs(proposal, criteria, "source" if source else "retained", graph, state["status"])
        require(source, "This session already has independent criteria. Export it without replacing the saved requirements")
    require(not exporting or retained or not state["requirementsFile"], "Missing the criteria for this attempt")
    criteria, mode = _criteria(args, compiler, request, folder, contracts=contracts)
    return ReviewInputs(proposal, criteria, mode, graph, state["status"])


def run(args, compiler):
    require(compiler.is_file(), "Use the installed flow-author beside flow-core")
    contracts = getattr(args, "contracts", None)
    if contracts is not None:
        require(args.command == "check" and args.run and not args.placement and contracts.is_dir(),
                "Specify an existing contract root for an operation check")
        # Resolve against the caller's working directory, never against a saved session.
        contracts = str(contracts.absolute())
    if getattr(args, "placement", False):
        return _check_placement(args, compiler)
    exporting = args.command == "export"
    if args.run is not None:
        if loads(read(args.run / "state.json")).get("status") == release_reference.STATUS:
            raise HostError("This session has a release reference. Use the materialize command from flow-author status.")
        inputs = _saved_inputs(args, compiler, contracts=contracts)
    else:
        proposal = read(args.proposal)
        criteria, mode = _criteria(args, compiler, loads(proposal)["request"])
        inputs = ReviewInputs(proposal, criteria, mode)
    rules = loads(inputs.criteria)["requirements"]
    # The current installation supplies the executable. Session data only supplies inputs.
    with tempfile.TemporaryDirectory(prefix="flow-check-") as work:
        root = Path(work)
        source, criteria, out = root / "proposal.json", root / "requirements.json", root / "review"
        source.write_bytes(inputs.proposal)
        criteria.write_bytes(inputs.criteria)
        command = [str(compiler), "proposal", str(source), "--requirements", str(criteria), "--out", str(out),
                   *contract_options(contracts)]
        if exporting:
            command.append("--render")
            target = inputs.scoped_export[0]["orchestrationTarget"] if inputs.scoped_export else args.target
            if target:
                command.extend(["--target", target])
        process = invoke(command, b"", 120, compiler_environment())
        if contracts is not None:
            require(public_contracts(contracts)["modules"] == loads(read(args.run / "contracts.json"))["modules"],
                    "Module declarations changed while checking the saved plan")
        require(not process["failure"] and (out / "proposal-review.json").is_file(),
                "The installed compiler did not complete the review")
        review = loads(read(out / "proposal-review.json"))
        require(review.get("exitCode") == process["returncode"], "Compiler review and process status disagree")
        if review["stage"] == "INPUT" and review["exitCode"] == 2:
            if getattr(args, "json", False):
                print(json.dumps({"stage": "INPUT", "diagnostics": review["diagnostics"]}))
                return 2
            for issue in review["diagnostics"]:
                print("Compiler input error:", display_value(issue["code"]), display_value(issue["field"]))
            return 2
        graph = review.get("graphDigest")
        require(review.get("inputSource", {}).get("sha256") == digest(inputs.proposal),
                "The compiler reviewed a different proposal")
        require(inputs.saved_graph is None or graph == inputs.saved_graph, "The installed compiler could not reproduce the saved graph")
        report = loads(read(out / "request-fidelity-review.json"))
        rejected = review["semanticAcceptance"] == "rejected" and report["state"] == "NOT_EVALUATED"
        require((graph is not None or rejected) and report.get("graphDigest") == graph and
                report["requirementsSource"]["sha256"] == digest(inputs.criteria) and
                [r["id"] for r in report["requirements"]] == [r["id"] for r in rules], "Incomplete operation review")
        if getattr(args, "json", False):
            assessment = {"sessionStatus": inputs.session_status, "criteria": inputs.mode,
                          "graphDigest": graph, "proposalSha256": digest(inputs.proposal),
                          "requirementsSha256": digest(inputs.criteria), "state": report["state"],
                          "requirements": report["requirements"], "diagnostics": review["diagnostics"],
                          "reviewItems": review["reviewItems"], "exitCode": process["returncode"]}
            if graph:
                assessment["planSetSha256"] = digest((out / "workflow-execution-plan-set.json").read_bytes())
            assessment["unmetChecks"] = {rule["id"]: rule["check"] for rule, finding in zip(rules, report["requirements"])
                                         if finding["state"] not in ("SATISFIED", "NOT_EVALUATED")}
            if "source-goal-review.json" in review["artifacts"]:
                floor = loads(read(out / "source-goal-review.json"))
                require(floor["graphDigest"] == graph and floor["origin"] == "SOURCE_DECLARED", "Invalid source-goal review")
                assessment["sourceGoalState"] = floor["state"]
                assessment["unmetSourceRequirements"] = [item["id"] for item in floor["requirements"]
                                                        if item["state"] != "SATISFIED"]
            print(json.dumps(assessment, ensure_ascii=False))
            return process["returncode"]
        if inputs.session_status:
            print("Saved session status:", json.dumps(inputs.session_status))
        intent = loads(inputs.proposal)["response"]["normalizedIntent"] if graph else None
        _show_findings(rules, report["requirements"], inputs.mode, intent)
        if "source-goal-review.json" in review["artifacts"]:
            floor = loads(read(out / "source-goal-review.json"))
            require(floor["graphDigest"] == graph and floor["origin"] == "SOURCE_DECLARED", "Invalid source-goal review")
            print("Original goal review:", display_value(floor["state"]))
            for item in floor["requirements"]:
                if item["state"] != "SATISFIED":
                    print(display_value(item["state"]), "source requirement:", display_value(item["id"]))
        if graph and inputs.mode == "source":
            print("Checked the requirements from the original goal.")
        elif graph and inputs.mode in ("independent", "retained"):
            print("Checked the reviewed requirements on the saved proposal.")
        elif graph:
            print("Checked the caller's operation counts against the catalog." if inputs.mode == "complete"
                  else "Checked the listed expectations on the saved plan.")
        else:
            print("The compiler rejected the proposal before operation review.")
        if exporting:
            if inputs.scoped_export and process["returncode"] == 0:
                scope, preview = inputs.scoped_export
                rendered, mismatch = placement.inspect(out, scope, review, rendered=True)
                require(not mismatch and rendered and rendered["state"] == "matched" and rendered["roles"] == preview["roles"],
                        "Rendered operations or placement differ from the saved preview")
            export_result(target or review["target"], args.out, out, review, report)
        return process["returncode"]
