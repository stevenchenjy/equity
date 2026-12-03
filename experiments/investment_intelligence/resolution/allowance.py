"""Read subscription limits without starting a model turn or requesting credits."""

from datetime import UTC, datetime, timedelta
import subprocess

from experiments.operational_integration.broker.transport import BrokerError, LineRPC


class Deferred(RuntimeError):
    def __init__(self, code, retry_at):
        super().__init__(code)
        self.failure_code = code
        self.retry_at = retry_at


def require_available(reply, now):
    limits = reply["rateLimits"]
    windows = [limits[k] for k in ("primary", "secondary") if limits.get(k)]
    if not windows:
        raise Deferred("allowance_unverified", now + timedelta(minutes=30))
    full = []
    for window in windows:
        used = window["usedPercent"]
        if type(used) not in (int, float) or not 0 <= used <= 100:
            raise Deferred("allowance_unverified", now + timedelta(minutes=30))
        if used >= 100:
            reset = window.get("resetsAt")
            if type(reset) is int and reset > now.timestamp():
                full.append(datetime.fromtimestamp(reset, UTC))
            else:
                full.append(now + timedelta(minutes=30))
    if full or limits.get("rateLimitReachedType"):
        raise Deferred(
            "provider_rate_limit", max(full) if full else now + timedelta(minutes=30)
        )


def check(executable, cwd, env):
    now = datetime.now(UTC)
    try:
        with subprocess.Popen(
            [str(executable), "app-server", "--listen", "stdio://"],
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as proc:
            try:
                rpc = LineRPC(proc, timeout=8)
                rpc.request(
                    "initialize",
                    {
                        "clientInfo": {
                            "name": "equity_research_allowance",
                            "version": "1",
                        }
                    },
                )
                rpc.write({"method": "initialized"})
                reply = rpc.request("account/rateLimits/read", {})
            finally:
                proc.terminate()
                try:
                    proc.wait(3)
                except subprocess.TimeoutExpired:
                    proc.kill()
        require_available(reply, now)
    except (
        BrokerError,
        OSError,
        KeyError,
        ValueError,
        TypeError,
        OverflowError,
    ) as exc:
        raise Deferred("allowance_unverified", now + timedelta(minutes=30)) from exc
