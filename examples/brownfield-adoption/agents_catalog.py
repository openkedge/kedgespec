"""Export actual registered OpenAI Agents SDK functions without invoking them."""

import json

from agents import Agent, function_tool

from kedgespec.adapters.openai_agents import observe


@function_tool(needs_approval=True)
def restart() -> str:
    raise RuntimeError("the observation example has no execution path")


@function_tool
def failover() -> str:
    raise RuntimeError("the observation example has no execution path")


def main():
    agent = Agent(name="catalog-example", tools=[restart, failover])
    scope = {
        "principals": ["sre-agent"],
        "resources": ["instance-42"],
        "scopes": ["production"],
    }
    catalog = observe(
        agent,
        {
            "restart": {"action": "restart_instance", **scope},
            "failover": {"action": "failover_zone", **scope},
        },
        source_revision="catalog-fixture-v1",
    )
    print(json.dumps(catalog, indent=2))


if __name__ == "__main__":
    main()
