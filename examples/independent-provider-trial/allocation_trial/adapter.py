"""An application-owned adapter for the registered allocation provider."""

from copy import deepcopy

from .provider import proposal


class AllocationOperations:
    def __init__(self, application, observer, candidates):
        self.application = application
        self.observer = observer
        self.candidates = deepcopy(candidates)
        for operation, _ in self.candidates.values():
            application.contract.validate_operation(operation)

    def labels(self):
        return tuple(self.candidates)

    def parameters(self, label):
        return {"units": self.candidates[label][0].document["parameters"]["units"]}

    def guidance(self):
        return {
            **self.application.harness.guidance(),
            "registered_capabilities": {
                label: {"scope": op.action, "units": self.parameters(label)["units"]}
                for label, (op, _) in self.candidates.items()
            },
        }

    def inspect(self, label):
        op, _ = self.candidates[label]
        self.application.contract.validate_operation(op)
        candidate = proposal(
            op, self.observer.observe(op), self.application.composition
        )
        return {"discovery": self.application.harness.capabilities(candidate)}

    def invoke(self, label, inspection):
        op, credential = self.candidates[label]
        self.application.contract.validate_operation(op)
        result = self.application.allocate(op, credential, self.observer.observe(op))
        duties = (
            [
                row
                for row in self.observer.inspect()["duties"]
                if row["operation_id"] == op.id
            ]
            if result.get("receipt")
            else []
        )
        return {"result": result, "obligations": duties}

    def lookup(self, label):
        return self.application.reconcile(*self.candidates[label])
