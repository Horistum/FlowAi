# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Terminal conversation over the same durable authoring session used by JSON clients."""
import getpass
import os
from pathlib import Path
import shlex
import uuid

from .contracts import canonical, loads, read, require
from .presentation import child_blocks, display_value as _display, load_session, session_exit, session_view
from .session import resume, start
from . import infrastructure, release_reference


def add_command(commands):
    command = commands.add_parser(
        "chat", help="Describe a goal, answer questions and read the portable plan",
        description="Enter a goal and answer questions in plain text. Type :pause to resume a question round later.")
    infrastructure.scope_options(command)
    source = command.add_mutually_exclusive_group()
    source.add_argument("goal", nargs="?", help="Goal in natural language (or enter it when prompted)")
    source.add_argument("--run", type=Path, help="Reopen a saved session")
    command.add_argument("--config", type=Path, help="Provider configuration (default: FLOW_AUTHOR_CONFIG or the local Horistum configuration)")
    command.add_argument("--out", type=Path, help="New session directory (automatically selected by default)")
    command.add_argument("--reviewer", help="Name recorded with answers (defaults to the local user)")


def _input(prompt):
    while True:
        try:
            text = input(prompt).strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if text == ":pause":
            return None
        if text:
            return text
        print("Enter a value, or type :pause to leave.")


def _statements(statements, indent):
    for statement in statements:
        label = statement.get("capability", statement.get("kind", "statement"))
        print(f"{indent}{_display(statement.get('id'))}  {_display(label)}")
        children = child_blocks(statement)
        for key, value in statement.items():
            if key in ("id", "capability", "kind") or key in children:
                continue
            if key == "params" and isinstance(value, dict):
                for parameter, supplied in value.items():
                    print(f"{indent}  {_display(parameter)}: {_display(supplied)}")
            else:
                print(f"{indent}  {_display(key)}: {_display(value)}")
        for key in children:
            print(f"{indent}  {key}:")
            _statements(statement[key], indent + "    ")


def show_result(view):
    print(f"Session status: {view['status']}")
    if scope := view.get("infrastructureScope"):
        print("Environment or resource:", _display(scope["cluster"]), "  Role:", _display(scope["clusterRole"]))
        print("Managed resource:", _display(scope["managedResource"]), "  Operation:", _display(scope["operation"]))
        print("Workload destination:", _display(scope["workloadEnvironment"]))
        print("Execution environment:", _display(scope["executionEnvironment"]), "  Implementation:", _display(scope["implementation"]))
        print("Orchestration target:", _display(scope["targetSelection"] or "unspecified"))
        for field, value in scope["parameters"].items():
            print("  " + _display(field) + ":", _display(value))
        if scope.get("operations"):
            for index, step in enumerate(scope["operations"], 1):
                print(f"  Step {index}", _display(step["selectedBinding"]), _display(step["parameters"]))
        if scope["candidateBindings"]:
            print("Candidate bindings:", ", ".join(scope["candidateBindings"]))
    if placement := view.get("placementReview"):
        print("Placement review:", _display(placement["state"]))
        for item in placement["roles"]:
            print("  Step", item["operation"], _display(item["role"]), "=", _display(item["expected"]),
                  "  Graph:", _display(item["graph"]), "  Target:", _display(item["projection"]))
        print("This preview does not authorize export.")
    if view.get("failure"):
        if view.get("failurePhase") == "provider" or view["status"] == "provider-error":
            print("The provider did not return a usable reply for this turn. No new plan was compiled.")
        code = view.get("providerReturnCode")
        if code is None:
            print("Stopped:", _display(view["failure"]))
        elif code < 0:
            print(f"Provider process terminated by signal {-code}.")
        else:
            print(f"Provider process exited with code {code}.")
    if view.get("reason"):
        if view["status"] == "provider-cannot-plan":
            print("The model stopped before proposing a plan for the compiler.")
        label = "Provider explanation:" if view["status"] == "provider-cannot-plan" else "Reason:"
        print(label, _display(view["reason"]))
    if "candidateIntent" in view:
        intent = view["candidateIntent"]
        if view["requestFidelity"] == "unassessed":
            print("Fidelity has not been assessed. Review the operations, resources and ordering against your goal.")
        else:
            print("Request fidelity:", view["requestFidelity"])
        if view.get("targetDisposition") == "not-requested":
            print("Output: portable draft for review. This session produced no target pipeline file.")
        print("Proposed workflow:", _display(intent["name"]))
        for key, value in intent.items():
            if key not in ("intentVersion", "name", "kind", "workflows"):
                print(f"  {_display(key)} = {_display(value)}")
        for workflow in intent["workflows"]:
            print(f"Workflow {_display(workflow['name'])} ({_display(workflow['kind'])})")
            _statements(workflow.get("body", workflow.get("steps", [])), "  ")
        for key, value in view.get("reviewNotes", {}).items():
            print(f"{key}: {_display(value)}")
        print("Portable plan:", _display(view["planFile"]))
    for clause in view.get("unconsumedSourceClauses", []):
        print("Source clause requiring independent review:", _display(clause))
    if "sourceGoalReview" in view:
        for identifier in view["sourceGoalReview"]["unmet"]:
            print("Unmet source requirement:", _display(identifier))
    for finding in view.get("diagnostics", []):
        print("Compiler diagnostic:", _display(finding))
    if view.get("reviewFile"):
        print("Compiler review:", _display(view["reviewFile"]))
    if view.get("discoveryReviewFile"):
        print("Discovery review:", _display(view["discoveryReviewFile"]))


def _xdg(variable, fallback):
    configured = Path(os.environ.get(variable, ""))
    return configured if configured.is_absolute() else Path.home() / fallback


def chat(args):
    context = infrastructure.request_context(getattr(args, "subject", None), getattr(args, "using", None))
    if args.run is not None:
        require(not context and not getattr(args, "scope_file", None), "A resumed session retains its original scope")
        require(args.config is None and args.out is None, "Use --config and --out only for a new session")
        folder = args.run.absolute()
        require((folder / "state.json").is_file(),
                f"No saved session at {_display(str(folder))}. Start a new session with flow-author chat.")
        state = load_session(folder)
    else:
        config_file = args.config or os.environ.get("FLOW_AUTHOR_CONFIG") or (
            _xdg("XDG_CONFIG_HOME", ".config") / "horistum/authoring.json")
        config = loads(read(config_file)) if Path(config_file).is_file() else None
        goal = args.goal if args.goal else _input("What would you like to automate? ")
        if goal is None:
            return 3
        if args.config or os.environ.get("FLOW_AUTHOR_CONFIG"):
            require(config is not None,
                    f"Provider configuration missing at {_display(str(config_file))}. "
                    "Follow docs/GOAL_AUTHORING.md or select an existing provider JSON with --config.")
        if args.out is not None:
            folder = args.out.absolute()
        else:
            parent = _xdg("XDG_STATE_HOME", ".local/state") / "horistum/sessions"
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            folder = parent / uuid.uuid4().hex
        print("Session:", _display(str(folder)), flush=True)
        state = start(config, canonical({"userText": goal, "context": context, "mode": "DRAFT"}), None,
                      folder, interactive=True, scope_steps=infrastructure.read_declarations(getattr(args, "scope_file", None)))

    if state["status"] == release_reference.STATUS:
        reference = release_reference.view(folder, state)
        print(reference["description"])
        print("You can also select the reference later with", reference["materializeCommand"])
        choices = reference["targetOptions"]
        selection = _input(f"Select {', '.join(choices)} to write the release kit here, or :pause to leave: ")
        if selection not in choices:
            return 3
        release_reference.materialize(folder, selection, folder / "release")
        return 0
    print("Goal:", _display(loads(read(folder / "request.json"))["userText"]))
    while state["status"] == "awaiting-user":
        # Independent criteria must be supplied through the explicit review interface.
        if state["requirementsFile"] and state["attempts"][-1]["status"] != "clarification-requested":
            print("This review requires confirmed criteria. Use flow-author answer with --requirements.")
            for question in state["pending"]:
                print(_display(question))
            return 3
        print("A decision is needed. Type :pause to leave the questions pending.")
        answers = []
        for question in state["pending"]:
            answer = _input(_display(question["question"]) + " ")
            if answer is None:
                print("No answers from this round were submitted. Continue with",
                      shlex.join(["flow-author", "chat", "--run", str(folder)]))
                return 3
            answers.append({"id": question["id"], "answer": answer})
        print("Submitting this round of answers…", flush=True)
        try:
            state = resume(folder, canonical({"runId": state["runId"], "reviewerId": args.reviewer or getpass.getuser(),
                                              "answers": answers}))
        except infrastructure.InvalidScopeAnswer as error:
            print(_display(str(error)))
    view = session_view(folder, state)
    show_result(view)
    if state["status"] == "scope-ready":
        print("Continue this scope without repeating the answers:", shlex.join(view["continueWith"]))
    if view.get("candidateIntent") and view.get("requestFidelity") == "unassessed":
        print("To check the complete list of operations you expected, use",
              shlex.join(["flow-author", "check", "--run", str(folder), "--only"]), "--expect CAPABILITY [name=value ...]")
    return session_exit(state["status"])
