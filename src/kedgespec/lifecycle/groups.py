"""Versioned deployment groups. A group owns its activation and recovery boundary."""

from typing import Protocol

from . import apply, plan, providers, recovery, runtime
from .workspace import Workspace


class DeploymentGroup(Protocol):
    contract: str

    def observe(self) -> dict: ...
    def propose(self) -> dict: ...
    def prepare(self, proposal: dict) -> dict: ...
    def activate(self, proposal: dict) -> dict: ...
    def verify(self) -> dict: ...
    def recover(self) -> dict: ...


class LocalGroup:
    contract = "kedgespec/deployment-group/1"

    def __init__(self, workspace: Workspace):
        self.workspace = workspace

    def observe(self):
        return providers.inspect(self.workspace)

    def propose(self):
        return plan.create(self.workspace)

    def prepare(self, proposal):
        plan.verify_plan(proposal)
        compiled = plan.reviewed_compilation(self.workspace, proposal)
        return {
            p.target: p.prepare(compiled)
            for p in providers.local_providers(self.workspace)
        }

    def activate(self, proposal):
        return apply.apply(self.workspace, proposal)

    def verify(self):
        return runtime.observe(self.workspace, persist=False)

    def recover(self):
        return recovery.recover(self.workspace)
