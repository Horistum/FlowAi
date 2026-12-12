"""Fresh evaluation inputs. This module has no provider or training dependencies."""
import json
import random
import secrets


def portfolio(seed):
    rng = random.Random(seed)
    tasks = []
    for index, order in enumerate((("VERIFY", "APPROVE"), ("APPROVE", "VERIFY"))):
        resource = rng.choice(("kiln", "silo", "gantry", "mill", "relay", "turbine")) + "-" + str(rng.randrange(10000, 100000))
        instructions = {
            "VERIFY": (f"Verify {resource}.", f"Ověř {resource}."),
            "APPROVE": ("Request approval from a human operator.", "Vyžádej si schválení operátora."),
        }
        goals = [" ".join(instructions[cap][lang] for cap in order) for lang in range(2)]
        tasks.append({
            "id": f"heldout-order-{index}",
            "goals": goals,
            "counts": {cap: 1 for cap in order},
            "allowedParameters": {"VERIFY": ["resource"], "APPROVE": []},
            "checks": {
                "ordering": {"kind": "before", "before": {"capability": order[0]}, "after": {"capability": order[1]}},
                "operand": {"kind": "literal-parameter", "selector": {"capability": "VERIFY", "parameters": {}},
                            "parameter": "resource", "expected": resource},
                "launch": {"kind": "trigger-kinds", "kinds": []},
            },
        })
    return {"formatVersion": 1, "parameterAliases": {"VERIFY": {"resource": ["subject", "target"]}}, "scenarios": tasks}


if __name__ == "__main__":
    print(json.dumps(portfolio(secrets.randbits(128)), ensure_ascii=False, indent=2))
