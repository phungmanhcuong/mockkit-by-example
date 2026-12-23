"""Runs terraform/workflows/refund.asl.json with the real functions.

mockkit answers the calls of Step Functions but runs no state machine, so this is an imitation of the part we
use: Task (Lambda, with and without a task token), Choice on one text, Succeed, Fail, Retry, Catch, Parameters
and ResultPath. Anything else in the file is an error here. Rules: https://docs.aws.amazon.com/step-functions/latest/dg/
"""

import copy
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

FILE = Path(__file__).resolve().parents[2] / "terraform/workflows/refund.asl.json"
KNOWN = {
    "Task": {"Resource", "Parameters", "ResultPath", "Retry", "Catch", "TimeoutSeconds", "Next"},
    "Choice": {"Choices", "Default"},
    "Succeed": set(),
    "Fail": {"Error", "Cause"},
}
INVOKE = "arn:aws:states:::lambda:invoke"


class StepError(Exception):
    """A step that failed: `args` are the error's name and its cause."""


@dataclass
class Execution:
    name: str
    input: dict[str, Any]
    data: dict[str, Any]
    state: str
    status: str = "RUNNING"
    path: list[str] = field(default_factory=list)  # the states it went through
    waits: list[float] = field(default_factory=list)  # seconds before each new try
    tries: dict[int, int] = field(default_factory=dict)  # of the retriers of the current state
    token: str | None = None  # set while a task may still be answered
    answer: Any = None
    error: str | None = None


class Machine:
    def __init__(self, kit: Any, functions: dict[str, Any]) -> None:
        text = FILE.read_text(encoding="utf-8")
        for name in functions:
            text = text.replace("${" + name + "}", name)
        self.kit, self.functions, self.definition = kit, functions, json.loads(text)
        self.executions: dict[str, Execution] = {}
        self.tokens = 0
        for name, state in self.definition["States"].items():
            unknown = set(state) - KNOWN[state["Type"]] - {"Type"}
            assert not unknown, f"{name}: {unknown} is not supported here"
        kit.answer("stepfunctions.StartExecution", lambda r: self._start(r), lenient=True)
        kit.answer("stepfunctions.SendTaskSuccess", lambda r: self._success(r), lenient=True)

    # --- what the code calls

    def _start(self, request: dict[str, Any]) -> dict[str, Any]:
        name, data = request["name"], json.loads(request["input"])
        old = self.executions.get(name)
        if old and not (old.status == "RUNNING" and old.input == data):
            raise aws_error("stepfunctions", "ExecutionAlreadyExists", "StartExecution")
        if not old:
            assert len(name) <= 80
            self.executions[name] = Execution(name, data, copy.deepcopy(data), self.definition["StartAt"])
        arn = request["stateMachineArn"].replace(":stateMachine:", ":execution:") + f":{name}"
        return {"executionArn": arn, "startDate": datetime.now(UTC)}

    def _success(self, request: dict[str, Any]) -> dict[str, Any]:
        for execution in self.executions.values():
            if execution.token == request["taskToken"]:
                execution.token, execution.answer = None, json.loads(request["output"])
                return {}
        known = request["taskToken"].startswith("token-")
        code = "TaskTimedOut" if known else "InvalidToken"
        raise aws_error("stepfunctions", code, "SendTaskSuccess")

    # --- what the test calls

    def run(self) -> None:
        """Let every execution go on until it waits for an answer or ends."""
        for execution in list(self.executions.values()):
            while execution.status == "RUNNING" and execution.token is None:
                self._step(execution)

    def timeout(self, name: str) -> None:
        """The time of the waiting task is over: nobody answered."""
        execution = self.executions[name]
        assert execution.token, f"{name} does not wait"
        execution.token = None
        self._failed(execution, StepError("States.Timeout", ""))
        self.run()

    # --- one state

    def _step(self, ex: Execution) -> None:
        state = self.definition["States"][ex.state]
        if ex.answer is not None:  # it waited here, and the answer came
            self._done(ex, ex.answer)
            return
        if not ex.tries:
            ex.path.append(ex.state)
        match state["Type"]:
            case "Task":
                self._task(ex, state)
            case "Choice":
                for choice in state["Choices"]:
                    assert set(choice) == {"Variable", "StringEquals", "Next"}
                    if _read(ex.data, choice["Variable"]) == choice["StringEquals"]:
                        self._go(ex, choice["Next"])
                        return
                self._go(ex, state["Default"])
            case "Succeed":
                ex.status = "SUCCEEDED"
            case "Fail":
                ex.status, ex.error = "FAILED", state["Error"]

    def _task(self, ex: Execution, state: dict[str, Any]) -> None:
        waits = state["Resource"] == f"{INVOKE}.waitForTaskToken"
        assert waits or state["Resource"] == INVOKE
        if waits:
            self.tokens += 1
            ex.token = f"token-{self.tokens}"
        given = self._fill(state["Parameters"], ex)
        try:
            result = self.kit.invoke(self.functions[given["FunctionName"]], given["Payload"])
        except AssertionError:
            raise  # a mistake of the test, not of the function
        except Exception as e:
            ex.token = ex.answer = None
            self._failed(ex, StepError(type(e).__name__, str(e)))
            return
        if not waits:
            self._done(ex, {"Payload": result, "StatusCode": 200})

    def _done(self, ex: Execution, result: Any) -> None:
        state = self.definition["States"][ex.state]
        ex.answer = None
        _write(ex.data, state.get("ResultPath", "$"), result)
        self._go(ex, state["Next"])

    def _failed(self, ex: Execution, error: StepError) -> None:
        state, (name, cause) = self.definition["States"][ex.state], error.args
        for n, retry in enumerate(state.get("Retry", [])):
            if _fits(name, retry["ErrorEquals"]):
                tried = ex.tries.get(n, 0)
                if tried < retry["MaxAttempts"]:
                    ex.waits.append(retry["IntervalSeconds"] * retry["BackoffRate"] ** tried)
                    ex.tries[n] = tried + 1
                    return  # the state runs again
                break
        for catch in state.get("Catch", []):
            if _fits(name, catch["ErrorEquals"]):
                _write(ex.data, catch["ResultPath"], {"Error": name, "Cause": cause})
                self._go(ex, catch["Next"])
                return
        ex.status, ex.error = "FAILED", name

    def _go(self, ex: Execution, state: str) -> None:
        ex.state = state
        ex.tries.clear()

    def _fill(self, value: Any, ex: Execution) -> Any:
        if not isinstance(value, dict):
            return value
        out = {}
        for key, v in value.items():
            if key.endswith(".$"):
                out[key[:-2]] = ex.token if v == "$$.Task.Token" else copy.deepcopy(_read(ex.data, v))
            else:
                out[key] = self._fill(v, ex)
        return out


def _fits(name: str, names: list[str]) -> bool:
    return name in names or "States.ALL" in names


def _read(data: Any, path: str) -> Any:
    assert path.startswith("$") and not path.startswith("$$"), path
    for key in path.split(".")[1:]:
        data = data[key]
    return data


def _write(data: dict[str, Any], path: str | None, value: Any) -> None:
    if path is not None:
        root, _, key = path.partition(".")
        assert root == "$" and key and "." not in key, path
        data[key] = value


def aws_error(service: str, code: str, operation: str) -> ClientError:
    """The error as boto3 raises it: of the class that `except client.exceptions.X` catches."""
    kind = boto3.client(service).exceptions.from_code(code)
    return kind({"Error": {"Code": code, "Message": code}}, operation)
