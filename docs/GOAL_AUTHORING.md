# Plan from plain text

## First conversation

Run the following from the FlowAi checkout on Linux (including WSL) or macOS, with Java 25 and Python 3.10 or later. Build the CLI and make it available in this terminal:

```sh
./gradlew :flow-cli:installDist && export PATH="$PWD/flow-cli/build/install/flow-core/bin:$PATH"
```

For a local model, install the Python inference backend once:

```sh
python3 -m venv .venv-author && \
  .venv-author/bin/python -m pip install --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu llama-cpp-python==0.3.38
```

**If the build and pip installation already succeeded, start here.** This command downloads the Qwen3.5-4B Q4_K_M GGUF from Unsloth (2.74 GB), verifies its SHA-256, saves a provider configuration, then opens the chat. The model runs on your machine. The first prompt is `What would you like to automate?`.

```sh
.venv-author/bin/python examples/goal-authoring/local_gguf.py configure --download-example && \
  ./flow-cli/build/install/flow-core/bin/flow-author chat
```

The file stays in `${XDG_CACHE_HOME:-$HOME/.cache}/horistum/models`. Subsequent chats need only `flow-author chat`. The sample model is suitable for trying the conversation. Use the operation checks below to compare a proposed plan with your goal. [Measured Qwen3.5 and Qwen2.5 results](GOAL_AUTHORING_GROUNDING.md)

If you already have a GGUF model, you can configure it offline. Enter the actual filename when prompted. For a split model, keep all shards together and enter the path to the first one.

```sh
printf 'Path to your existing GGUF model: '
IFS= read -r model && .venv-author/bin/python examples/goal-authoring/local_gguf.py configure "$model"
```

The local setup writes `${XDG_CONFIG_HOME:-$HOME/.config}/horistum/authoring.json`. An existing configuration is preserved. To use a different provider configuration, pass its JSON file with `flow-author chat --config` or set `FLOW_AUTHOR_CONFIG`. [External provider configuration](BOUNDED_AUTHORING_HOST.md#configuration-and-one-run)

### Compose a workflow across operations

Use the composed profile for requests involving multiple resources, results from
earlier operations, or separately handled failures. From the repository checkout:

```sh
.venv-author/bin/python examples/goal-authoring/local_gguf.py configure \
  --download-example qwen3.5-9b --profile composed --out composed.json
flow-author chat --config composed.json --out my-workflow
```

The composed configuration allows up to 1,500 seconds per provider call for CPU inference and source review. Set `budget.timeoutSeconds` in the generated configuration to match the host. A timeout terminates the provider and withholds its incomplete proposal.

The example downloads a SHA-256-pinned 5.68 GB model. A local GGUF filename can
also be supplied. The provider interprets the original text against the installed
capability and module contracts. The model writes a declarative sketch using the installed operation signatures.
The reader checks source literals and visible results, then expands finite lists
of records into separate operations and failure regions. A separate model call
checks the resulting Intent against the original request before submission to the
compiler. The review records a verdict for each source clause and submitted answer.
A correction carries the original clause back to the author. A repair can narrow
the available signatures and control syntax using a separate interpretation of the
request. The full catalog still governs the compiled proposal. An operation with
one required input, one input in total, or one canonical input declared through
its catalog aliases accepts a single positional operand for that input.
Optional inputs undergo role review. A reference outside its producer's scope
cannot supply data. If a candidate assigns one to an optional role, the review
can omit an unspecified role or select a visible, type-compatible producer.
A missing required input or an explicitly requested value without a suitable
source requires a correction. A portable call that supplies
a public endpoint can select a single compatible installed binding. Ambiguous
bindings require further input from the author. Template
substitutions require an exact source template and one supplied value for
every named slot. If a clause supplies an HTTP method, path and service address,
the model can call that route through a uniquely matching installed binding.
An explicit total-attempt limit and interval in one clause can be reused as a
retry policy around the operations the model selects. Declaring a route or
retry bound by itself schedules no work. Only declared public system inputs
can receive configuration.

When portable steps compete for the same source value, the provider can bind
each occurrence against its own source clause and the producers visible at
that step. Repeated operations on a straight path require source evidence.
Removing a duplicate preserves ordering and requires an explicit correction
if a retained operation consumes the removed producer. When a registered
service operation applies to every source record, its shared template fields
must identify the same records across the selected routes. A compiler safety
diagnostic can return a missing policy decision to the author using the
installed catalog question.

For a sequence of operations, the author can attach each occurrence to the
clause that requests it. Several operations can share a clause. Each occurrence
receives its installed input fields and the outputs visible on its execution
path. Fixed inputs on this path must be copied from that clause. An omitted
optional input stays absent. A returned value keeps its producer identity.
The same input checks apply inside a protected sequence and a retry. The
whole-request review checks the resulting operations and the selected control
flow before handing the proposal to the compiler.

For bounded retries, the author can assign the repeated operation and the
exhaustion handler to separate original clauses. The source supplies each
region's total attempt limit and interval. A shared procedure over explicit
service records can bind each template column once per row and use the same
row on the ordinary and failure paths. A single protected sequence can use an
installed action's typed output as the input of a later portable operation.
Each form passes through the same operand validation, clause review and compiler.


To evaluate the generated workflows, use a fresh output directory:

```sh
python3 tools/evaluate_goal_scenarios.py --author "$(command -v flow-author)" \
  --config composed.json --portfolio conformance/goal-scenarios/authoring-transfer.json \
  --out composed-transfer
```

For quick feedback, run `python3 -B tools/flow_dev.py check evaluation` with
the CI Python dependencies. This exercises the evaluator and scheduling
offline. It cannot certify model quality.

To measure a candidate, add any replay pins to the PR description and apply
`live-authoring` to a ready PR. While the label remains, each new head replaces
the previous run. Removing the label, returning to draft or closing the PR
cancels the run. Editing the description alone leaves the current selection
unchanged. Remove and reapply the label to start with a new selection.
Manual **Live goal authoring** dispatch compares the selected revision with the
default branch using the registry alone.

Public partitions and [independent comparisons](GOAL_AUTHORING_GROUNDING.md#paired-provider-measurement)
start together. Worker warnings give early feedback. Wait for both **Measurement
coverage** and **Measurement quality** on the intended base and head. Public
sessions and review reports expire after seven days. Independent comparisons
retain only aggregate evidence. See [CI scheduling](CI_COST_POLICY.md#live-authoring)
for the run boundary, parallelism and failure handling.

The reviewer reads expected properties after the authoring session. For an
executable target, inspect the export and its runtime evidence. A portable
operation such as running a named test suite still needs an implementation on
the selected runner.

### Smaller local model

The quickstart selects the `operations` profile for goals about named resources and operations. Its grammar comes from the installed capability catalog. For a smaller 1.28 GB download, select Qwen3.5-2B. Using a new config path lets you try a different model alongside your existing configuration:

```sh
.venv-author/bin/python examples/goal-authoring/local_gguf.py configure --download-example qwen3.5-2b --out local-2b.json && \
  flow-author chat --config local-2b.json
```

An existing model file uses `full` by default. Use `--profile full` for conditions, schedules, failure handlers or configured systems. The optional `bindings` profile can author explicit module actions for simple goals. Local inference speed depends on your hardware, model size and prompt. Each call starts a fresh inference process. [2B GGUF](https://huggingface.co/unsloth/Qwen3.5-2B-GGUF) · [4B GGUF](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF)

### Plan a multi-step request with a local model

Select the optional `staged` profile to try a multi-step goal with the same installed compiler and local GGUF. For example, this starts a fresh session for a backup, a human approval and a restore that consumes the backup created in that run.

```sh
.venv-author/bin/python examples/goal-authoring/local_gguf.py configure \
  --download-example qwen3.5-2b --profile staged --out staged-2b.json
flow-author plan 'Back up ledger-live into cold-vault. After human approval, restore that backup into ledger-lab.' \
  --config staged-2b.json --out rehearsal-draft
flow-author status --run rehearsal-draft
```

For a multi-sentence request, the provider first identifies the requested controls and whether the user supplied approval or notification wording. It then asks for a complete workflow using the installed operation catalog. The decoder can represent ordered operations, named results, retry blocks and failure handlers. The provider reads this notation as data. Each literal must come from the request, its context or the supplied answers. A result must come from a compatible operation visible on that execution path. A concrete module is offered in this pass when the source mentions its module or system name.

For an ordinary sequence, the provider first tries sentence-based planning and checks the result against the selected launch and text-field policy. A structured request starts with the whole workflow. Each path reserves capacity for the other when its first draft is incomplete or inadmissible. Both share one output-token budget and the same Intent construction and argument checks. A source review distinguishes extra error-handling work from a request to stop on ordinary failure. When a whole-workflow draft repeats an identical operation in a protected block and its error handler, the provider checks the distinct source occurrences through the sentence-based pass. A separate extraction checks optional display text and whole-workflow verification criteria without showing the model the proposed text. Sentence-based criteria retain the operand selected for their own occurrence. Compiler acceptance establishes that a plan is representable. Use independent request requirements to check that it implements the intended operations, resources and failure behavior.

In the sentence-based pass, the provider asks the model for ordinary actions, actions to run on failure, and control decisions. A prohibition or background sentence can leave all three lists empty. Multiple actions in the same sentence must point to distinct source words across both execution paths. Each malformed sentence can receive one local correction. The correction maps original word positions to the operations and paths they introduce. The decoder keeps the decisions for the other sentences. A simple retry draft can instead put an unanchored operation on both paths. The provider then checks the execution path against each sentence that proposed work. This review can move a proposed action to the failure handler, resolve competing retry claims, or withdraw an unsupported manual launch. It preserves the selected operation names and policy-only sentences. A sentence that genuinely needs both paths goes through the ordinary anchored correction.

Repeated operations are counted separately for each sentence, action and execution path. In a mixed sentence, a required prerequisite counts even when the user expresses it as a noun. If only one occurrence survives among other actions, the model must select its original indexed word. Other actions keep their order and operands. A matching plural count preserves the separate occurrences. An ambiguous plural subset or a zero that would discard a handler or strand a control stops the plan. All decisions share the original output-token budget.

The layout preserves each selected retry, branch and failure handler, including which operations belong to each handler. For a single retried operation with an exhaustion handler, it records the total attempts, delay, handler timing and whether the workflow must remain failed or continue. Once a simple retry draft has been repaired, the model extracts the numeric bounds from the request, then reads the handler sentence for its timing and final outcome. For an unspecified handler decision it checks the whole request before asking a specific question. For explicit clause-local totals such as “read north twice”, layout cannot move that retry to another operation or change the total. The same guard checks an explicit local interval in phrasing such as “at most three attempts with five seconds between attempts”. An unqualified follow-up “on failure” cannot protect a later operation. An unqualified “only on exhaustion” immediately after a clause with one explicit retry must protect that retry. These guards do not infer ownership for arbitrary phrasing; check protected resources, bounds and recipients on the compiled graph.

The sentence-based pass binds one operation at a time. For a single portable approval gate with no available producer or session data, it asks for the exact display wording. A null value or a copy of the entire request triggers a check for a required custom message. A bare approval has no message. If custom text was requested and is missing, the provider asks for it. A signature with mandatory inputs accepts named arguments and can ask for a missing value by name. For a signature whose inputs are all optional, the model first selects a supplied value or visible operation output and then assigns its role. An empty list leaves all inputs absent. The reader rejects duplicate fields, incompatible output references and ungrounded values. Explicitly declared literal values, context pointers, earlier answers and output types retain their existing meanings. Each pass shares the same output-token budget. Configure a fresh staged profile after updating the checkout to record the current provider version.

To exercise different resources, Czech and English formulations, excluded work and output identity, run the supplemental portfolio with the installed author and a fresh output directory. The reviewer checks compiled properties and rejects unsolicited display text and unrelated parameters in the regression cases.

```sh
python3 tools/evaluate_goal_scenarios.py --author flow-cli/build/install/flow-core/bin/flow-author \
  --config staged-2b.json --portfolio conformance/goal-scenarios/authoring-transfer.json --out transfer-results
```

The staged vocabulary supports a manual trigger, human approval, ordered operations, fixed retries, scoped failure handlers and branches based on a required Boolean output of a preceding bound action. A result from an attempt arm stays in that arm. An action's named outputs come from the installed module catalog. The bundled modules declare `ok` as optional. To branch on a Boolean value, select a module action whose output contract guarantees that value. For a step that should run only after the preceding operation succeeds, use an ordinary sequence. An attempt with a failure handler can report the failure or recover from it. General schedules and configured systems are available in the full profile. Independent review can check data flow, failure disposition and trigger kinds on the compiled graph. For the manual-only case, `{"kind":"trigger-kinds","kinds":["MANUAL"]}` checks each workflow's registered triggers. [Request fidelity checks](REQUEST_FIDELITY_REVIEW.md)

A missing argument can produce a question before a draft. Plain-text argument
values are copied from the goal or answers. Structured values, including
numbers, lists and objects, can be selected from a request's `context` using
a JSON pointer. A graph can still omit requested work or select the wrong
supplied value. Read the operations, arguments and prerequisites before using
the candidate. [Measured results and limits](GOAL_AUTHORING_GROUNDING.md)

Enter your goal at the prompt. When a decision is missing, answer it in plain
text. Type `:pause` or close the input to leave a question round pending. The
terminal prints the command to continue from the saved session. Answers from a
partially filled round are not sent. A completed session can be reopened without
calling the model again.

```sh
flow-author chat --out my-review 'Check the catalog during the maintenance window. Notify the owner otherwise.'
```

After the terminal prints a saved session path, you can reopen it:

```sh
flow-author chat --run my-review
```

If startup reports a missing provider configuration, finish the model setup and start a new chat. The failed start created no session to reopen.

Without `--out` each new conversation uses its own directory under
`${XDG_STATE_HOME:-$HOME/.local/state}/horistum/sessions`. The terminal shows the
compiler's decision and the reviewed operations. Conditional branches and failure
handlers are indented separately. Keep the printed plan and review paths for
machine-readable evidence. Provider limitations and compiler rejection are possible
outcomes. Conversation mode performs no deployment or resource changes.

## Infrastructure scope and installed bindings

Run `flow-author chat 'create pipeline for aks with terraform'`. A pipeline names a deliverable. The first question asks whether AKS should be created, managed as an existing cluster, receive workloads, or host the implementation tool. Answering `provision` on a distribution without a Terraform binding ends the session with `implementation-unavailable` before a provider call. Tool and environment names are open literals. Installed module declarations supply the actions, their semantic capabilities and their typed inputs. The target choices come from `flow-core targets --ids`.

For a request in another language or phrased outside the bounded English reader, give the subject and implementation explicitly. The flags are available on both `chat` and `plan`. For example:

```sh
flow-author chat 'Noční směna si před převzetím ověřuje dostupnost služby.' --subject Praha-Edge --using rest
```

Answer `runner to call api path /healthz`, select an installed orchestrator (or `portable`), then enter `GET` when asked for the required method. The session retains your original prose and the decisions separately. A configured provider can draft the installed `rest.call` with those arguments. For JSON clients, the equivalent input is `context.operationScope` with the string fields `subject` and `implementation`. A conflicting explicit scope or an unconsumed qualification requires independent review. When the installed action also accepts optional inputs, confirm the additional values as a JSON object. For example, a Git checkout can bind both its URL and its branch. The host flags a referenced path or URL that a proposed scope would drop. Review any other instructions in the original prose before export.

To capture several operations interactively, choose `runner sequence` or `reuse sequence` at the role question. Enter one JSON declaration per step and finish with `done`. You can supply the same declarations as a JSON array in `--scope-file`. The first operation uses the requested implementation. Later steps may select other installed modules. For example, save the following array as `scope.json` to check a checkout and render through their native bindings.

```json
[
  {"uses":"git.checkout","capability":"CHECKOUT","inputs":{"url":"https://github.com/example/infra-charts.git","branch":"release/harbor"}},
  {"uses":"helm.template","capability":"TRANSFORM","inputs":{"chart":"charts/gateway","values":"env/pilot.yaml"}}
]
```

```sh
flow-author plan 'Fetch the charts and render the gateway manifests.' \
  --subject Build-West --using git --scope-file scope.json --target jenkins --out charts-scope
flow-author answer --run charts-scope --reviewer operator --answer scope-cluster-role runner
flow-author plan --from-scope charts-scope --config provider.json --out charts-review
```

The default local profile uses the installed bindings selected during scope review. The host compares every declared operation and literal with the canonical plan. Consecutive operations in the same execution region need a compiled dependency.

To consume a typed output from an earlier operation, set an input through `"valueFrom":{"chart":{"step":1,"output":"path"}}` and leave that input out of `inputs`. The output must be public and have a concrete, compatible type. A required input needs a guaranteed output. For example, the bundled checkout declares `path` as optional, so this reference cannot supply a mandatory chart. The host stops before dispatch in that case. Use the explicit chart location shown above or an implementation that guarantees the requested output. The compiled plan must reference the selected output and contain its resolved value edge. An ordering dependency alone cannot establish shared checkout files on the target runner.

For nested actions, add a `regionPath` to each affected declaration. See [declaring control regions](#declaring-control-regions) for the public inputs and [independent path review](REQUEST_FIDELITY_REVIEW.md#operations-in-control-regions) for a separate, private assessment. Workflows with approvals or workflow-wide handlers still need their own independent criteria.

### Declaring control regions

A scope file lists operations in depth-first order. Each path starts at the outermost control. A `node` counts all sibling statements from one, including operations and controls. In contrast, the `step` in a `valueFrom` reference counts operations only. The following scope uses two calls to the same installed action in mutually exclusive arms. Save it as `observations.json`.

```json
[
  {
    "uses": "rest.call", "capability": "CALL_API",
    "inputs": {"method": "GET", "path": "/active"},
    "regionPath": [{"node": 1, "kind": "condition", "condition": "window", "arm": "then"}]
  },
  {
    "uses": "rest.call", "capability": "CALL_API",
    "inputs": {"method": "GET", "path": "/queued"},
    "regionPath": [{"node": 1, "kind": "condition", "condition": "window", "arm": "otherwise"}]
  }
]
```

```sh
flow-author plan 'Read /active during the window and /queued otherwise.' \
  --subject Lab --using rest --scope-file observations.json --target jenkins --out window-scope
flow-author answer --run window-scope --reviewer operator --answer scope-cluster-role runner
flow-author plan --from-scope window-scope --config provider.json --out window-draft
```

| Region | Order and operands |
| --- | --- |
| `condition` | Use a required Boolean input without a default. List the `then` arm first and optionally `otherwise`. |
| `try` | List a nonempty `body` followed by a nonempty `errorHandler`. Repeat the same Boolean `propagate` on both arms. True rethrows the original failure after successful handling. |
| `retry` | Use `body`, `max` from 1 to 100 total attempts, a whole-second `delay` from `0s` to `3600s` and `backoff` set to `fixed`. The compiler enforces read-only effects. Nested attempts and retries inside a retry are unavailable. |

The default local profile receives the public control structure and fills the operation slots using installed system and action choices. It emits Intent 3.1. An explicit `--profile full` retains full decoding. The host checks both against the compiled regions, including each predicate, failure policy, retry setting, direct value edge and input. A valid scoped draft still requires independent authority for export.

A result can flow into a later operation in the same arm or a descendant arm. An unconditional read before a branch can supply either arm. A result from the true arm cannot supply the false arm, a handler cannot assume the protected operation completed, and a value cannot escape a retry or branch without explicit join semantics. Operator declarations that violate these rules stop before model dispatch. Changing the identifiers or field types of the installed module cannot waive this check.

Name related arguments together, for example `method=POST path=/first`, followed by `method=GET path=/second`. The host checks complete groups in source order. Repeated groups must retain their multiplicity. A path swap between the two calls fails even if the two methods and two paths are individually present. The same check applies when resuming an earlier capture. Use separate clauses for different operations and quote values containing spaces.

The host reserves space for the provider envelope, nested controls and argument values before dispatch. With scalar arguments, up to 28 nested Boolean decisions fit the 64-level JSON limit. Indexed arms and nested data consume more space. Input names take precedence over generated identifiers. If an input is named `step_1`, the provider allocates a different result name and uses it consistently for direct references and prerequisites. A scheduled or event-triggered workflow cannot satisfy an ordinary operation scope.

### Joining outputs after a decision

To pass one selected response to a later operation, append this third object to the
`observations.json` array above. Leave `body` out of the literal inputs.

```json
{
  "uses": "rest.call", "capability": "CALL_API",
  "inputs": {"method": "POST", "path": "/audit"},
  "valueFrom": {
    "body": {"join": {
      "then": {"step": 1, "output": "json"},
      "otherwise": {"step": 2, "output": "json"}
    }}
  }
}
```

```sh
flow-author plan 'Read /active during the window and /queued otherwise. Send the selected JSON to /audit.' \
  --subject Lab --using rest --scope-file observations.json --target jenkins --out audit-scope
flow-author answer --run audit-scope --reviewer operator --answer scope-cluster-role runner
flow-author plan --from-scope audit-scope --config provider.json --out audit-draft
```

The same objects work as individual answers in a `runner sequence` or `reuse sequence`.
Each source must be a direct operation in its named arm of the same decision. The
consumer must follow the decision in its parent region or inside a later sibling.
When the decision is nested, the joined value stays inside that parent. A retry or
failure handler cannot export a local value this way.

Both output fields must be public and have the same concrete catalog type, even
when the destination accepts `any`. A required input needs two guaranteed outputs.
Here the body is optional and a response can lack JSON. The plan records the selected
fields without promising a response at runtime. Use literal values for placement.
Literal arguments cannot contain the Intent interpolation opener `${`, even inside
a nested list or map. Use an explicit reference for each read.

Each distinct pair adds two local assignments and one merge to the 2,000-statement
budget. Reuse the same pair on multiple inputs to share a merge. These generated
statements do not affect `step` or `node` numbers in the scope. The host checks both
field selections, the merge and each consuming input against the compiled graph.
This explicit declaration creates a draft for review. It grants no export permission.
Independent `operation-at` criteria in versions 9 and 10 only support direct reads.

### Choosing a target from the installed contracts

List the IDs in the active distribution. Supply the same contract root to
each command when using an external installation.

```sh
flow-core targets --ids --contracts "$CONTRACT_ROOT"
flow-core modules --bindings --contracts "$CONTRACT_ROOT"
flow-core goal-contract request.json --explain --contracts "$CONTRACT_ROOT"
```

To introduce a meaning outside the standard catalog, add a [module-defined operation](MODULE_OPERATIONS.md) to the selected contract root. The same guide covers replay with `flow-author check --contracts`.

The host uses `compiler.contracts` for these commands and for `proposal`.
The contracts supply the target IDs. A registered renderer can also supply
its actual output filename. A descriptor without a provider can appear in
the list, but cannot produce a rendered file. Support for an individual plan
is checked separately.

For a numbered request, use the exact installed ID as the first line,
followed by a colon. For example, on a distribution declaring `edge-lab`,
the following input binds both operations to that target for review.

```text
edge-lab:
1. Verify resource A
2. Backup A to B
```

The ID is case-sensitive in this form. In prose, an ambiguous filename
or a name with several possible owners requires review. The interactive
scope prompt accepts an exact ID or a unique normalized spelling. Use
the no-target choice printed by that prompt. It becomes `:portable`
when a target already owns the ID `portable`. If an old session has
no inventory and still needs a target decision, start a new scope with
the original request. A retained selection cannot move to another adapter.

### How the reader checks instructions

The goal reader separates names and literal values from instructions. The
installed catalog supplies operations, fields and types. A model selection
must agree with the source evidence for the relevant operation. Quoted
messages, assigned values and paths do not grant permission to start a
workflow or continue after a failure. A reference kit requires a separate
[explicit selection](#release-to-an-existing-aks-cluster).

Descriptions in `context.knownSystems` can make an installed module
available for consideration. A map key is a local alias. A URL suffix,
quoted message or parameter value is insufficient to identify a module.
Inventory descriptions do not schedule work. A separate service address
and method with a path can describe an available route. The model still
has to identify which calls the user requested and the review checks
their arguments and data flow.

For retry instructions, keep the attempt limit and delay with the
operation or immediately after it. An ambiguous reference to multiple
attempts requires review. In a repeated procedure, state whether the
items are independent. If continuation depends on another condition,
model that decision explicitly.

With the composed profile, a complete instruction can name the installed
`module.action` and supply its exact `field=value` inputs. Use quotes
around values containing spaces. For a single required input, a quoted
positional value is also supported. Each occurrence keeps its original
position, including repeated calls. These declarations constrain the model
selection and the resulting plan. Normal source review still applies.
For unstructured prose in a different language, combine `--subject`,
`--using` and `--scope-file` as shown in the
[scope example](#infrastructure-scope-and-installed-bindings).

Language support is bounded. The compiler reads a subset of English.
The composed profile also recognizes specific grammatical roles in other
languages. It keeps the original character ranges when interpreting counts,
time units, limits and failure decisions. A delay must describe spacing
between attempts. A timeout alone cannot supply that delay. An instruction
to continue cannot override a prohibition in the same scope.

If a draft needs a decision that cannot be established from the request,
clarify the affected operation or use an explicit scope file. Check the
compiled proposal against independent requirements before export.

In the optional scenario normalizer, keep a cleanup resource and its
complete age limit in one instruction. Extra clauses require review.
An environment assignment can identify a production destination even
when the value is quoted. A conflicting default requires clarification.

### Using an explicit Boolean condition in text

The composed catalog profile also accepts a named Boolean decision in English, Czech or German without a scope file. For example, try a read-only request against a catalog offering a method and a relative path.

```bash
flow-author plan 'If ready is true, read /north up to four times, seven seconds apart. Otherwise read /south. On failure read /log and propagate the failure.' --config provider.json --out readings
```

For other installed actions, use their declared names and public input names, for example `inventory.observe resource=hall`. A single required field also accepts a single simple literal. The catalog determines eligible bindings. The model selects among those bindings and cannot insert an extra operation. Use `then` between actions in an arm. Give each retry its own total attempt count and interval. A failure instruction must specify whether to continue or propagate the failure. An explicit false condition needs both alternatives.

This reader covers one named decision, optional local retries and one enclosing handler. Within a complete catalog declaration, `@N.output` reads an earlier visible output. The same spelling inside quotes is literal text. Count operations in textual order, including for a negative condition whose compiled arms are reversed. Values cannot cross sibling branches, escape a retry or pass from an attempted body into its failure handler. More complex nesting and explicit joins can be declared with a scope file. A successful draft still needs separate review and does not authorize execution.

### Keeping repeated operations separate

For independent retries, give each operation its own object, limit and handler. Two operations can have identical limits and still need different recipients. The composed profile uses separate clause references for each occurrence. A shared handler or interleaved instructions need the full sequence reader.

During a single provider request, a corrected sketch must preserve the objects already bound to the corresponding source occurrences. The check follows the position within the control structure and the catalog role, so changing generated step IDs cannot transfer a recipient between handlers. The same object may be named explicitly in several instructions. For an ambiguous reference across sentences, repeat the name or supply the inputs in the operator declaration.

If a generated sketch repeats identical portable calls around a retry, the provider checks whether the request calls for one retried action or multiple independent actions. It can remove redundant copies only when the surviving retry is unambiguous and no consumer loses its input. Specify separate instructions for independent invocations, even when their arguments are identical.

### Reviewing continuation after failure

The composed profile separates the operation order from the decision to continue after handling a failure. For example, a request to alert someone on failure does not by itself authorize continuing. State whether the original failure should propagate or processing should continue with the next item. When two handlers use the same action, give each handler its own instruction.

An unambiguous terminal instruction can settle the outcome directly. Otherwise a separate model decision must cite a source clause to support recovery. An explicit stop, an unknown clause or a clause assigned exclusively to another handler cannot authorize that decision.

For inferred recovery, the provider checks the cited clause again without showing the previous decision. It masks quoted messages, paths and assignments and requires the exact words supporting continuation or independent processing. A missing or contradictory answer invalidates the candidate. A matching phrase can still be misinterpreted. The independent reviewer must check the actual control flow against the original request.

### Reviewing a workload destination

To review a Helm workload on an existing cluster, start with the actual release and destination:

```sh
flow-author chat 'Create a Jenkins pipeline to deploy release Ledger to the existing AKS cluster named Alpine-9 using Helm' --out scope
```

With no provider configured, the installed compiler supplies the action inventory. Enter the exact chart reference when asked (for example `oci://registry.example.org/charts/ledger`). The session reaches `scope-ready`. Continue with the same request and decisions in a new draft directory:

```sh
flow-author plan --from-scope scope --config provider.json --out ledger-review
flow-author status --run ledger-review
```

With a provider configured at the start, the same decisions lead directly to draft review. The host checks each compiled action and its declared inputs. A substituted release, chart or additional namespace yields `scope-mismatch`. The named destination, tool runner and orchestration target remain in the scope record. Executable export requires independent evidence for those roles. For the separately maintained Jenkins release kit for two existing AKS Deployments, see the existing-cluster release reference below.

### Verify placement on a saved draft

```sh
flow-author check --run ledger-review --placement --json
```

This command reconstructs the decisions from the original request, installed declarations and retained answers. It recompiles the proposal with the adjacent installed compiler, without invoking the provider or rendering. Use the same distribution and module inventory as the draft. A saved scope whose selected module contract has changed needs a new review. Use a separate check for operation counts or independent requirements.

For each operation, `placement-review.json` identifies the requested role, expected literal, original compiler node and projected job. The receipt binds the scope, proposal, graph and compiler evidence files by SHA-256. The session inventory detects file changes within the local trust boundary. It provides no signature or runtime attestation.

| Placement result | Meaning | Check exit |
| --- | --- | --- |
| `matched` | All requested role inputs and native selectors agree on an executable preview. | 0 |
| `incomplete` or `not-applicable` | Evidence is missing, the target requires review, or no placement was requested. | 3 |
| `conflict` | The adapter selects a different environment or a task projection is ambiguous. | 4 |
| Blocked target | The target refused materialization, including an installed target without a projection provider. | 4 |

An invalid or changed receipt exits 2. A mismatched operation or literal stops at `scope-mismatch` before a matching graph can be claimed. A target conflict also returns `scope-mismatch` and keeps the conflicting placement receipt for inspection. The original source-coverage and render gates remain in force even after exit 0.

A module opts in through public text inputs named `workloadEnvironment` and/or `executionEnvironment`. The host supplies the exact subject to the applicable field. With `--scope-file` a second distinct role may also be supplied as an explicit literal. References and conflicting values are rejected. A module without a role input can produce a draft, but its system name, namespace and other parameters cannot prove placement.

The provider's action choices expose placement fields only for independently selected roles. This keeps launch instructions such as manual scheduling separate from machine selection. The full catalog is retained for review.

The installed Helm upgrade action carries either role in the graph. The reference distribution has no native upgrade projection. The example above therefore shows the destination in the graph and an incomplete target review. Git checkout can carry the runner. For example, save this declaration as `checkout.json`:

```json
[{"uses":"git.checkout","capability":"CHECKOUT","inputs":{"url":"https://github.com/example/infra-charts.git","branch":"release/harbor"}}]
```

```sh
flow-author plan 'Run git on the existing ubuntu-latest to checkout url https://github.com/example/infra-charts.git' \
  --scope-file checkout.json --target github-actions --out runner-scope
flow-author plan --from-scope runner-scope --config provider.json --out runner-review
flow-author check --run runner-review --placement
```

The GitHub Actions adapter publishes its fixed hosted runner selector and checks the corresponding resolved task parameter. A different name cannot direct work to a self-hosted runner. An adapter that cannot carry the requested placement withholds executable output. A matching selector proves what the generated job would request, without asserting where a real job ran.

The installed catalog includes the chart render and resource lookup used in `examples/complex-devops-flow.flow`. The `helm.template` binding implements `TRANSFORM` and uses `chart`, `values` and `namespace` to render manifests. The `kubernetes.get` binding implements the module-specific `CUSTOM` operation and returns resource JSON for the selected namespace, name or label selector. Verifying pod health needs a separate assertion on that result. A target adapter still needs its own implementation evidence before export.

### Export a complete scoped sequence

The compiler can review a linear request when every operation names the tool, its role, the existing environment and every argument. This example fetches two revisions in order. Each checkout has its own job and workspace.

```sh
flow-author plan 'Run Git on the existing ubuntu-latest to fetch branch Release/East-92 from https://github.com/river-lab/measurements.git, then run Git on the existing ubuntu-latest to fetch branch Release/West-47 from https://github.com/river-lab/measurements.git. Never deploy.' \
  --target github-actions --out revisions-scope
flow-author plan --from-scope revisions-scope --config provider.json --out revisions
flow-author check --run revisions --json
flow-author check --run revisions --placement --json
flow-author export --run revisions --out revisions-output
```

The example repository and refs are illustrative. Substitute repositories and branches you control before use. The provider-free first command exits 3 at `scope-ready`. The second command accepts a faithful plan with exit 0. No workflow is written until export. To plan in one invocation, pass `--config provider.json` with the original goal.

- Use `Run TOOL on the existing HOST to OPERATION` for a runner or `Using TOOL, OPERATION on the existing PLACE` for a workload destination. The module must expose the corresponding public text field.
- Use an existing [linear operation](#check-the-complete-operation-list) or a capability name with underscores replaced by spaces and up to 16 distinct `field=value` arguments. The reader preserves ordinary text, signed 32-bit integers, lowercase `true` and `false`, and direct references of the form `@N.output`. For example, `Using Helm, deploy release=Lake-4 chart=charts/a on the existing Bay-8` describes a destination. Its native deployment projection remains unavailable. Do not include secrets, system configuration, expressions or inferred parameters.
- Join clauses with `then` or use consecutive numbered lines. A request can contain up to 12 clauses, including terminal prohibitions. Position identifies each occurrence, even when two operations have identical inputs. Mixed scoped and unscoped operations and unresolved qualifiers remain outside automatic coverage.
- Inspect `sourceGoalReview` and `placementReview` separately. A plan with a satisfied source review may still lack an executable projection. Export reuses the saved target, rejects replacement criteria, recompiles the proposal and checks the rendered jobs before publishing the adapter's file. Changing the target requires a new plan.

A free-prose hint or separate scope file may guide a draft. Neither can supply missing source clauses. The native compiler re-derives the source obligations for a detached proposal as well. An unrecognized condition, an unresolved value dependency or an unreviewed step blocks this route. The checks concern the request captured in the session and do not authenticate its author.

### Check which result a later operation consumes

The following declaration uses an installed action twice. The second operation consumes the first response. The optional JSON output can supply this optional body. The compiler checks the producer identity, the field, its type and the resolved value dependency.

```sh
flow-author plan 'Use rest.call CALL_API method=GET path=/healthz, then Use rest.call CALL_API method=POST path=/audit body=@1.json.' \
  --config provider.json --out observation-review
```

Use the exact action identifier and name its declared capability. This form does not ask for a runner or a workload location. Every operation must use the named form, even when it needs no arguments. The provider receives only the selected binding choices and public arguments. A selected action cannot replace an approval gate.

A required input needs a guaranteed output. For example, the bundled checkout's optional `path` cannot be the sole source of a mandatory chart. A literal chart path can be declared directly. Ordering alone cannot establish workspace continuity.

For an independent review of an arbitrary-language request, use [ordered occurrences](REQUEST_FIDELITY_REVIEW.md#ordered-occurrences) with `--requirements`. The provider receives the original request. Keep the independent checks separate from the prompt. The source reader remains bounded to its documented English forms.

## Generate a pipeline from a goal

From the repository checkout, use the installed CLI and the local environment from
the first conversation setup. Create a separate configuration for bound actions.
The download command reuses verified model weights already present in the cache.

```sh
.venv-author/bin/python examples/goal-authoring/local_gguf.py configure \
  --download-example --profile bindings --out local-bindings.json
flow-author chat --config local-bindings.json --out seed-review \
  'Make a Jenkins pipeline for https://github.com/meadow-lab/seed-index.git at branch atlas-52. After fetching those sources, build meadow-lab/seed-index:rc4 locally with Docker using the directory containers/seed as the build context. Do not push.'
```

When the chat returns a candidate, check its scope and export it:

```sh
flow-author export --run seed-review --target jenkins --out seed-pipeline \
  --expect CHECKOUT branch=atlas-52 url=https://github.com/meadow-lab/seed-index.git \
  --expect BUILD_IMAGE image=meadow-lab/seed-index:rc4 path=containers/seed --in-order
```

On the recorded first turn for this goal, the model selected `git.checkout` and
`docker.build`. The exported `seed-pipeline/Jenkinsfile` fetched the requested
branch and built the named image from `containers/seed`. Inspect the file for
requirements outside the literal string checks, including the absence of a
push on the build action. This illustrative repository URL was used as input
to generation. The workflow was not executed.

`flow-core modules --bindings` lists each action's capabilities, system types,
input types, accepted literal kinds and continuity requirements. The example above uses `bindings` (v2). To try the experimental
decision profile, create a separate configuration:

```sh
.venv-author/bin/python examples/goal-authoring/local_gguf.py configure \
  --download-example --profile bindings-v3 --out local-decisions.json
flow-author chat --config local-decisions.json
```

Both binding profiles check argument types against the installed compiler's
literal kinds. Intent retains numbers as doubles and renders whole numbers as
signed integers. An authored value that would change during conversion, such
as `9007199254740993`, raises `INTENT_NUMBER_PRECISION_LOSS` in a native proposal
review. `9007199254740994` is exactly representable and survives export to the
canonical plan.

In v3, for each step the model selects a standard capability, copies any explicitly
requested tool from the goal or an answer, and chooses an installed action.
A capability may exist without an implementation. For example, the standard
defines `PROVISION`, while the shipped inventory has no Terraform action. A
selected but unavailable operation stops the whole proposal, including any
supported steps in the same request. A question identifies a missing field
of an available action. Answer it in the same session so the compiler reviews
the resulting arguments. Configured systems and credentials require a richer
profile. The compiler and target adapter review the actual graph at export.

The earlier `bindings-v2` profile met the predeclared first-turn criteria on two of four inputs.
The fresh named-directory build and a replayed checkout produced Jenkinsfiles.
A different local image build received an unnecessary question about Jenkins
format. On the frozen certificate case the model asked “renew” instead of
identifying the missing binding. Neither produced a target file. The original
AI-A3 corpus render remains open.
[Inputs and acceptance criteria](../.flow-agent/work-packages/goal-module-bindings.yaml) ·
[Model replies, compiler graph digests and rendered statements](../.flow-agent/reports/goal-module-bindings.json)

In the v3 trial, Qwen3.5-4B met four of nine preregistered criteria. Eight
requests were replays. The one fresh request produced an exact checkout of
branch `juniper-44` in a Jenkinsfile. Certificate renewal, mixed checkout and
renewal, and database backup correctly stopped before a partial plan. On a
different checkout the compiler admitted a candidate that omitted the branch,
and the exact-scope export withheld the file. The model also rejected a
supported checkout/build and failed to ask for a missing URL. For AKS it
withheld the candidate and identified missing provisioning, but associated
Terraform with deployment. These results keep v3 experimental.
[Per-request outcomes, model identity and artifact digests](../.flow-agent/reports/goal-module-binding-decisions.json)

## Release to an existing AKS cluster

The installed [kit inventory](../tools/release_kits/catalog.json) declares
the target, review description and exact bundle members for each kit.
These are reviewed files for an operator. Copying one does not install a
renderer or grant support for that target in the compiler. If any reviewed
member, description or target changes, make a fresh selection.

Select the installed reference explicitly, review the session and copy the kit
to a new directory.

```sh
flow-author reference --kit aks-canary --out aks-session
flow-author status --run aks-session
flow-author materialize --run aks-session --target jenkins --out release
```

Both `reference` and `status` return exit code 3 while target selection is pending.
For interactive selection use `flow-author chat --run aks-session` and enter `jenkins`
instead of the final command. This writes a Jenkinsfile, release driver, example
configuration and setup instructions under `aks-session/release`.
The session records the selected kit and file digests. If the kit changes, or if
an older session offered it automatically, select the kit again in a new directory.
Ordinary prose in `chat` and `plan` always follows the planning path.
This reference works without a model configuration or an Azure
connection. It uses an existing stable/canary Deployment pair and an image-bound
build SBOM. Configured reviewer access, an acceptance probe and a trusted release
agent are deployment inputs. The kit is a maintained target-specific reference,
separate from compiler export of a model-authored graph. [Release setup](../tools/release_kits/aks-canary/README.md)

## Export a checkout from its original goal

With the local binding configuration above, supply the repository, branch and deliverable once.

```sh
flow-author plan --config local-bindings.json --out checkout-review \
  'Write a Jenkinsfile to fetch branch moraine-86 from https://github.com/peak-lab/watershed.git.'
flow-author check --run checkout-review
flow-author export --run checkout-review --out checkout-output
```

The installed compiler recognizes a bounded set of complete English checkout requests. It records the exact branch, HTTPS repository URL and sole operation before the provider runs. The binding profile receives those public values and chooses an installed implementation. The compiler then compares the authorized graph against the original request. The target named in the goal is used at export. For an explicit native Git checkout, the Jenkins adapter emits `skipDefaultCheckout()` to suppress the additional workspace checkout in an SCM-backed job. A conflicting target returns 2. A missing or different branch, a changed repository, an extra operation, an unsolicited automatic trigger or an additional mandatory input returns 4 and withholds the executable. Supplemental checks can add obligations. The original obligations also apply to a standalone proposal when its request contains a recognized goal.

Other supported forms include `Check out URL on branch BRANCH.` (supply `--target` at export) and `Give me a Jenkinsfile containing one Git checkout. The source is URL and the branch is BRANCH.` The compiler also recognizes a GitHub Actions workflow as a named deliverable. Structured context such as `knownSystems` requires separate review. `flow-core goal-contract request.json` displays the source facts and requirements, or an empty list when the full request is outside the grammar. A source review records `SOURCE_DECLARED` and carries its own receipt. It makes no claim of human review.

## Export an ordered goal

```bash
flow-author plan --config local-bindings.json --out atlas-review \
  'Write a Jenkinsfile to fetch branch Frost/27 from https://github.com/lichen-lab/alpine.git, then build image lichen/atlas:rc7 from directory packaging. Do not push the image.'
flow-author check --run atlas-review
flow-author export --run atlas-review --out atlas-output
```

The source reader recognizes four bounded English operation forms. Join operations with `then`, or write a numbered list starting at 1. Finish with any applicable prohibitions. The binding profile selects an installed action for each occurrence. The compiler compares the exact literal arguments, task count and prerequisite edges against the saved proposal before export. The target must also support the complete sequence.

| Operation | Source form |
| --- | --- |
| Checkout | `fetch branch BRANCH from HTTPS_URL` or `check out HTTPS_URL on branch BRANCH` |
| Build an image | `build image NAME:TAG`, optionally followed by `from directory PATH` |
| Verify a resource | `verify resource NAME` |
| Back up a resource | `back up NAME to DESTINATION` |

`Do not deploy.` and `Never deploy.` forbid deployment. `Do not push the image.` excludes both a publication step and publication enabled inside the build. Two checkouts can name different repositories or branches. The reader needs distinct literal selectors for repeated operations and accepts up to twelve clauses. Conditional instructions, implicit ordering and ambiguous repetitions require independent review. Use `flow-core goal-contract request.json --explain` to see which clauses need review. A saved plan and automatic export also report the unconsumed text for a partially recognized sequence. A portable graph can pass source review even when the requested target cannot render it. For example, an unbound proposal for `Verify resource basin-6, then back up basin-6 to vault-82. Never deploy.` can pass portable review. The local bindings profile reports that it lacks eligible actions for that pair.

An operator can paste a multiline ticket directly into the quoted goal argument.

```text
GitHub Actions workflow:
1. Check out https://github.com/acme/router.git on branch release/2026.12.
2. Build image registry.internal:5000/ops/router:rc.12 from directory ./services/router.
3. Do not push the image.
```

An explicit source sentence such as `Use https://github.com/acme/router.git at release/2026.12.` can precede `Build ops/router:rc.12 using ./services/router as the build context.` The supplied ref identifies the checkout and the build consumes that workspace. `Keep the image local.` forbids publication. A URL mentioned as an example or in a condition does not establish that relationship.

The example requires that the repository, ref and build context exist when the workflow runs. The checkout and build run on separate GitHub runners. The generated job uploads the checked-out files and the dependent build restores them. The workspace proof covers regular file bytes and dotfiles. Consumers that need Unix executable bits or symbolic-link identity fall outside that proof.

If the ticket adds an instruction such as `4. Obtain release approval.`, the compiler withholds executable output and the author identifies the unresolved instruction. You can still inspect the candidate with `flow-author check --run … --expect …`. A successful operation count cannot discharge an unresolved approval. Keep the original requirement when revising a ticket. Free-form drafts outside source review still need independent checks on their arguments and dependencies.

## Check what the proposed plan would do

Start with the work you actually want. For example:

```sh
flow-author chat --out backup-review 'Back up sensor-feed to mirror-42. Then verify the health of sensor-feed.'
```

When the chat produces a candidate, check it against your own expectations:

```sh
flow-author check --run backup-review \
  --expect BACKUP subject=sensor-feed destination=mirror-42 \
  --expect VERIFY resource=sensor-feed --in-order --forbid CHECKOUT
```

Each `--expect` requires at least one operation matching the named capability and each literal string argument you supply. Use `flow-core catalog` to see operation and parameter names. Leave off parameters to check the operation alone. Field names matter: a check for `resource` requires that specific field. Use `--in-order` for prerequisite relationships and `--forbid` for exclusions. The installed compiler checks the saved graph without a model call and prints a result for each expectation. Exit 0 means the listed expectations passed. Other operations and arguments can still be present. A violated requirement returns 4. The original session remains available for further checks.

### Check the complete operation list

Add `--only` when the plan should contain exactly the operation occurrences you list.

```sh
flow-author check --run backup-review --only \
  --expect BACKUP subject=sensor-feed destination=mirror-42 \
  --expect VERIFY resource=sensor-feed --in-order
```

An extra checkout fails even if the backup and verification match. A second backup to a different destination also fails. On a literal mismatch the terminal shows the arguments from the relevant proposed steps so you can see which resource the provider used. Each occurrence of a capability may have its own parameters. To distinguish two objects, give different values for a shared field. To require two identical operations, repeat the same expectation and omit `--in-order`. The checks count catalog operations and compare the specified string fields. Unlisted parameters, runtime effects and other parts of the original goal still need review. Conditional execution can require a path-specific requirements document.

### Export a target file

To try an executable example immediately after installing the CLI, run this from the checkout. The repository supplies a proposal with a native Git checkout and Docker build. This uses your installed compiler and needs no model setup:

```sh
flow-author export --proposal examples/proposals/accepted.json --target jenkins --out generated \
  --expect CHECKOUT branch=main --expect BUILD_IMAGE --in-order
```

Open `generated/Jenkinsfile` to inspect the checkout URL and Docker build. For your own chat, replace `--proposal examples/proposals/accepted.json` with `--run` and the session directory printed by the chat. Supply your own expected operations.

Export uses the same complete operation check. If the saved candidate contains approved module actions for the target, the compiler can produce a file such as `generated/Jenkinsfile`. Existing files are preserved. A session started with an independent requirements document reuses that document automatically. For that session omit the expectation flags. Export reads the saved proposal without calling the model or running the pipeline.

| Exit | What to do |
| --- | --- |
| 0 | Open the printed target file and review it for your environment. |
| 2 | Correct the input, target name or destination reported by the command. |
| 3 | Read the adapter's explanation or resolve the outstanding review. A portable operation may still need a supported module action. |
| 4 | Inspect the violated expectations or compiler diagnostics. A change to the requested work needs a new review. |

For a checkout with a native Git binding, the GitHub Actions adapter writes `github-actions.yml`. For the same checkout the Tekton renderer reports that its certification covers review evidence. Export returns 3 and prints the renderer finding.

For example, on the saved Qwen draft for `create pipeline for aks with terraform`, a reviewer who specified `--expect PROVISION resource=aks tool=terraform` saw four additional operations: build, test, deploy and verify. The proposed provisioning step put `terraform` in `target` and left `tool` absent. The compiler withheld target output. The words “AKS” and “Terraform” in a draft do not establish an Azure provider binding or a working Terraform configuration.

## Machine-readable commands

Use `flow-author plan`, `answer` and `status` for automation. They retain their JSON
output and existing exit codes.

```sh
flow-author plan 'After approval, deploy the existing payments image pinned to its digest to staging. Verify payments after deployment.' \
  --config "$HOME/flow-provider.json" --out payments-review
```

The example leaves the image digest unspecified. A provider can request it before
drafting the deployment. Supply the ID printed under `questions` and the actual
value. IDs are scoped to the turn. Read pending questions again with
`flow-author status --run payments-review`. Reading a session consumes no provider
call. Multiple pending questions take one `--answer ID TEXT` each.

```sh
flow-author answer --run payments-review --reviewer operator \
  --answer 1:decision-1 'Use registry.example/payments@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
```

An existing caller can pass `--request request.json` in place of the text argument.
The original `userText`, `mode` and `context` (including `knownSystems`) are carried
through subsequent decisions unchanged. Managed investigation configurations use their
existing observation and independent-criteria protocol. When a discovery packet needs
a reviewer, submit the decision with `flow-author review-discovery --run DIR --review FILE`.

`plan-ready-for-review` (exit 3) means the compiler produced a portable plan.
Compare its operations, parameters, dependencies and assumptions with the original
goal. `planFile` identifies the compiler's plan and `proposalFile` identifies the
exact proposal. Request fidelity is `unassessed` until checked independently.
A compilable candidate can still omit the approval or nominate the wrong resource.
`awaiting-user` (exit 3) lists pending decisions. Answers retain the original
request and consume the existing session budget. A provider may also return `provider-cannot-plan` (exit 4) with
its stated limitation. Only an actual proposal enters the compiler. A stopped run returns 4. A bad
command, answer or configuration returns 2.

After inspecting the candidate, select the printed `proposalFile` for a target
review. This reuses the exact candidate without calling the model again. The
compiler evaluates recognized source goals on this route. Other goals report request fidelity as `unassessed`. To check an
independent contract as well, add `--requirements "$REVIEWED_REQUIREMENTS"` with
confirmed criteria bound to the original goal.

```sh
flow-core proposal "$PROPOSAL_FILE" \
  --target jenkins --render --out target-review
```

Alternatively, pass `--requirements` to the initial `flow-author plan` command
with an optional `--target` and `--render`. Only the compiler assesses those
criteria, target support and rendering. Inspect `targetDisposition` and
`renderAuthorized` for the resulting decision. These commands perform no
deployment or resource removal.

For a complete ordered declaration, [normalize without a provider](AI_NORMALIZATION_CONTRACT.md#declared-operations-and-optional-compatibility-templates).
The `--scenario-pack` flag previews legacy drafts. Planning always requires a complete declaration. A user
who needs open-ended interpretation can still use `flow-author plan`.

The catalog author can match an installed action by its short name with
named fields or one quoted operand. A short name needs a single owner.
Use the full `module.action` spelling to disambiguate. A matching portable
signature alone cannot choose a module. Names in paths, assigned values
and quoted data cannot supply a missing implementation. A guarded arm
retains its own operations, ordering, handler and retry bounds. Competing
protocol and action readings require clarification.

## Provider replies

A goal session using a plain proposal provider accepts three response forms within
the existing `command-reasoning/v2` result. The host publishes the complete schema
and records `goal-dialogue/2` with new sessions. Previously captured version 1 sessions retain their original pending decision IDs.

| Result | Host behavior |
| --- | --- |
| `{"kind":"clarify","questions":[{"question":"Which owner?"}]}` | The host assigns the answer ID from the turn and question position. An optional provider label is ignored. The next provider call receives the original question and the caller's answer. |
| `{"kind":"cannot-plan","reason":"..."}` | Preserve the provider's explanation and stop. |
| `{"normalizedIntent":{...},"report":{...}}` | Compile the candidate using the installed proposal contract and the selected target policy. |

Distinct questions remain answerable when a provider repeats its own labels. Identical questions receive one answer. If a later turn asks only previously answered questions, the host supplies feedback within the configured repair and call limits.

The installed-command checks exercise deployment, retirement and a conditional
maintenance workflow. The conditional case obtains a task from the supplied
context and the notification content from two separate user answers. CI uses
a deterministic provider peer and the actual compiler. The [local trial](GOAL_AUTHORING_LIVE_TRIAL.md) records independent live first turns on new goals.

The full local profile constrains generation against the installed Intent version. To run the native decoder regression with a previously downloaded GGUF vocabulary, use the same Python environment that provides `llama-cpp-python`. The test checks version-specific workflow fields and the 1,000-character limit on clarification and limitation text.

```sh
FLOW_TEST_GGUF="$model" .venv-author/bin/python -m unittest discover \
  -s tools/tests -p test_authoring_local_provider.py
```

## Test the output of a new goal

An operator can check a finished session against a separately written requirements document. The document must retain the exact original request and identify confirmed, reviewer-authored criteria. Use the same file at export to apply the checks to the candidate again. The installed compiler also checks original source obligations and target readiness. A saved infrastructure scope still requires independent role evidence.

```sh
flow-author check --run my-session --requirements reviewed.json --json
flow-author export --run my-session --requirements reviewed.json --target github-actions --out my-export
```

### Revise a reviewed draft

For example, the data-recovery rehearsal requires a manual approval before restoration and a recovery point produced by the backup in the same run. A proposal can describe both and still compile with a missing approval or a literal recovery point. Use the independent review to identify failed checks. In text mode, it shows each failed criterion and the available arguments of the corresponding operations.

```sh
criteria=examples/system-automation/data-recovery-rehearsal.requirements.json
flow-author check --run rehearsal --requirements "$criteria"
flow-author revise --run rehearsal --reviewer operator --requirements "$criteria" \
  --feedback "Put the approval before the restore, and use the backup returned by this run as its recovery point."
```

The provider receives the note, the original goal, answers and the preceding proposal. Independent criteria and their verdict remain private. A session that already has criteria reuses them. Without criteria a changed draft still needs review. To bind the correction to the exact graph you inspected, supply the `graphDigest` from `status` with `--graph-digest`. An unchanged compiled graph returns `revision-unchanged`. A missing design decision can still return `awaiting-user`. When a provider presents the entire original request as its only question, the host uses a remaining repair to request the specific missing decision.

Each revision uses the remaining repair, call and cost allowance of the original session. The session retains both proposals and records the reviewer and the selected graph. If preparation was interrupted at `ready-to-revise`, repeat the command with the same note and reviewer. After dispatch, the reservation remains in the ledger and the host prevents replay. The scenario benchmark classifies a saved live session with a manual revision or answered decision as `reviewer-assisted`. Compiler acceptance covers its checked obligations. Runtime outcomes require separate evidence.

The [scenario portfolio](../conformance/goal-scenarios/portfolio.json) contains 15 English and Czech formulations across nine families. Ten formulations cover checkout, backup, readiness and restore. Five additional tickets exercise actual backup identity, isolated recovery, independent PR validation, Helm regression against rendered manifests, or two readiness checks with different retry policies and failure recipients. The Helm ticket requests a Jenkins target. English and Czech backup paraphrases share the same criteria. The restore tickets request a bare approval, a specific recovery point and target, and verification of that target. Their independent checks reject an unsolicited approval message or other unrelated operation parameters. The suite sends the original goal and declared public integration context to the configured author; evaluation criteria remain private. After the session finishes, it evaluates the final compiled proposal. A missing plan, clarification, changed resource, wrong dependency, exhausted retry policy or withheld deliverable is visible in the report.

To test a provider through the installed product, run the following from the checkout. The native checkout probe needs Git, Node.js, PyYAML and a local copy of the pinned upstream action. After setup, the probe uses temporary Git repositories. The GGUF provider also runs locally.

```sh
python3 -m venv .venv-scenarios
.venv-scenarios/bin/pip install PyYAML==6.0.3
git clone https://github.com/actions/checkout.git /tmp/flow-scenario-checkout
git -C /tmp/flow-scenario-checkout checkout --detach 11d5960a326750d5838078e36cf38b85af677262
.venv-scenarios/bin/python tools/evaluate_goal_scenarios.py \
  --author flow-cli/build/install/flow-core/bin/flow-author --config "$FLOW_AUTHOR_CONFIG" \
  --action-dir /tmp/flow-scenario-checkout --out scenario-results
```

To run just the English and Czech backup formulations with the same private criteria, append `--trial archive-2 --trial archive-3`. The report records the two selected trial IDs and the size of the full portfolio. An unknown or duplicate ID stops the run before authoring.

Set `FLOW_AUTHOR_CONFIG` to a configured provider JSON file. The default total cost allowance is zero for local inference. For a priced provider, supply a total allowance in `--max-cost-microusd`. To score the same saved sessions again without contacting a provider, replace `--config "$FLOW_AUTHOR_CONFIG"` with `--sessions scenario-results` and choose a new output directory. Read `report.json` for author outcomes, `review.json` for compiler findings, `plan-outcomes.json` for service simulations, and `outcomes.json` for the checkout action’s observed file digests. An unmet scenario returns exit 4. A failed requirement from the original goal appears in `unmet` as `source:<requirement-id>`, even if the independent criteria all passed.

| Scenario result | Evidence |
| --- | --- |
| `awaiting-user` | The host still needs a decision. A provisional graph cannot pass a positive trial or trigger simulation or export. |
| `clarification-verified` | A negative trial matched its declared compiler block and its required question with no admitted plan. |
| `plan-verified` | The compiled plan satisfies the specified properties. For recovery this includes the protected operations, failure-only handler, retry bounds and terminal disposition. |
| `plan-not-reproduced` | The independent compiler review produced a different plan-set digest, or supplied no digest. The report keeps both values and withholds the simulation verdict. |
| `plan-simulated` | The compiled operations and control flow satisfied the specified requirements and all service simulation worlds. |
| `plan-outcomes-failed` | At least one compiled-plan world violated an expected resource, output, effect, notification or failure outcome. |
| `plan-simulation-unsupported` | The bounded simulator could not interpret a plan representation. This case contributes no passing evidence. |
| `export-withheld` | The requested target did not produce an authorized artifact. A successful plan simulation, when available, is retained separately. |
| `exported` | The target adapter authorized and wrote the artifact. |
| `checkout-verified` | The native checkout action read its arguments from the emitted manual workflow. It produced the expected file bytes from two different states of the local remote, then failed on a missing ref even though the same ref existed in a neighbouring repository. |
| `runtime-unverified` | Export succeeded and the required native probe was unavailable. |

Add scenarios using `--portfolio FILE`. Each scenario lists equivalent goals, permitted capability counts, and named native requirement checks for arguments, order or failure regions. `declaredCounts` checks the number of compiled operation declarations across protected and recovery paths. The retry-region check separately constrains invocation attempts. Reviewer-declared `parameterAliases` can accept equivalent resource operands from the installed catalog. For example, `VERIFY` can address its resource with `resource`, `subject` or `target`. The scorecard fixes the expected resource before authoring. The compiled operation must select it unambiguously. The compiler checks the literal in the occupied field. Ambiguous or mixed spellings require review. `counts` uses the compiler's ordinary count checks on straight-line plans. A scenario can require a target and, for a single manual GitHub checkout, a local worlds file. This probe exercises the upstream action implementation. Hosted scheduling and the runtime of portable backup, restore and notification operations require separate evidence.

For repeated service calls, the author checks shared path values against their source sentences or follow-up answers. When two path fields reuse an identifier in a batch, the author accepts a concrete path or a structured context record that supplies the values. A standalone field assignment such as `sensor = station` can declare that relationship for the entire batch. If the association is missing, the author asks which values to use before returning a plan.

When an operation names a fixed input alongside a previous result, the author checks which operand its instruction requests. For an input accepting different types, the producer's declared output types can distinguish rendered text, a numeric result and a success flag. Changing the input preserves the existing execution order. An instruction that only stops on failure requires no additional handler work.

If a candidate repeats one result or name in several inputs, the provider reviews each direct receiving role against the original instruction. It retains explicitly shared inputs and rejects loss of a required input. Descriptions of a returned identity or state bind to the producing operation; a separately named resource remains a literal. These source decisions are fallible and remain subject to the independent scenario checks.

Per-record inputs distinguish constants, current-record columns and composed text before expanding the procedure. Composed text uses two to eight source operands, preserves their requested order, and resolves text for the actual success or failure path. Quoted phrases stay whole; unquoted words are separate operands. No private acceptance values are available during this binding.

A negative scenario can specify an `expectedClarification` with a capability and a blocking diagnostic. The evaluator records `clarification-verified` only when the compiler withheld the proposal for that diagnostic, no executable plan was exposed, and the host asks the capability's registered design question. An unrelated blocker or an accepted proposal fails this check. The cleanup pair exercises both outcomes. The original goal omits the retention policy. Its companion supplies `P30D` and must produce a plan that preserves the resource, approval order and retention value.

Use `allowedParameters` to close the set of authored inputs for a capability whose operand roles the ticket fully specifies. The archive scenario permits `subject`, `destination` and `retention` on `BACKUP`, and the reviewed resource spellings on `VERIFY`. The evaluator inspects each operation in the independently reproduced proposal, including failure handlers. A correct resource accompanied by an invented environment yields `properties-failed`. The report identifies the workflow, step and parameter in `unexpectedParameters`. The portfolio digest binds this policy. The provider never receives the field policy or the reviewer checks. Omit a capability from the policy when the scenario leaves its other inputs open.

A structured Intent failure region with `disposition: propagate` compiles to a
scoped `rethrow-caught-failure` transfer, not a generic `fail` expression.
For a supported Jenkins workflow, an ordinary failure runs the handler and the
original error remains the outcome even if the handler also fails. Jenkins
interruptions bypass failure-only work or, if they arrive during the handler,
abort it. Other targets require their own projection evidence for this control.

The plan probes run the **compiled** operation arguments and failure regions against local service models. Readiness checks first-attempt success, transient failures and exhausted retries. The backup probe changes the produced identity between runs and injects backup failure. The recovery rehearsal declines an approval or fails each service operation independently. Its success cases verify the isolated restore using the state produced by that restore. The Czech Helm case checks checkout and values selection, the render result consumed by the regression suite, and the failure-only channel. The repository case challenges both repository orders during commissioning, and seven service states for each candidate. Validation failure, timeout and merge failure each preserve the affected branch while permitting the other repository to finish.

A scenario with `allowedCapabilities` and `planProbe` can accept equivalent operation placement and counts. The simulator follows the compiled sequence, retry and error-handler structure. It resolves direct producer outputs and exercises service calls with changing resources. The independent readiness fixture fails each relay separately and both together, checking exact retry scope, delays, alert routing and continuation. The repository fixture models one bounded validation request per PR. The Helm fixture models a shared checkout and a render that returns manifest text. These simulations run in memory. A requested target still goes through the separate export check. The Helm case supplies public CI integration context for the installed Jenkins test and notification jobs. Its `nativeProbe` runs the unchanged export through five actual Jenkins worlds with Git and Helm, independently checking rendered bytes, selected revisions, downstream results, and failure-only notifications. It records `native-verified` only after these observations pass. See the [native regression example](../conformance/jenkins-regression/README.md) for prerequisites and the bounded text-transfer contract. Other target cases still record `runtime-unverified` when an exported file lacks a native probe. Commissioning uses controlled candidates and mutations. Live authoring results require the independent provider run above.

A Jenkins export trial with three independently checked control plans exercised the target adapter. The original Helm and two-PR scorecards checked 27 and 29 excluded capabilities respectively. The recovery scorecard also checked required operations, parameters, ordering and data flow (43 checks in total). Local service simulations exercised the behavior of all three plans. In the original commissioning all three exports returned `review_only`. The Helm projection and its concrete test/notification integrations are now supplied by the native regression example above. Semantic backup and restore actions in the rehearsal and `rest.call` in the maintenance API still require their own native implementations; plan simulation does not certify them as Jenkins executables. The maintenance fixture supplies the PR identifiers. Looking up an open PR and its latest commit from branch names remains an additional requirement of the original pipeline.

The maintenance scenario derives its ordering and isolation requirements from [pipeline3’s multi-repository validation and merge](https://github.com/milank78git/pipeline3/blob/71319c8c496a5b12b384b2636637ee93b00a5eda/vars/globalValuesUpdatePipeline.groovy#L198-L309). The recovery case uses the [data-recovery rehearsal](../examples/system-automation/data-recovery-rehearsal.proposal.json). The relative chart paths, test inputs and failure notification in the Helm case follow [pipeline3’s Helm regression pipeline](https://github.com/milank78git/pipeline3/blob/71319c8c496a5b12b384b2636637ee93b00a5eda/vars/helmRegressionTesting.groovy#L15-L85).
