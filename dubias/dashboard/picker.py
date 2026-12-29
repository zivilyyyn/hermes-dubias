"""Run the native picker in a short-lived, offline interpreter only."""
import json
import sys


def inventory(config):
    from hermes_cli.inventory import load_picker_context
    from hermes_cli.model_switch_providers import list_picker_providers

    ctx = load_picker_context(config=config)
    rows = list_picker_providers(
        current_provider=ctx.current_provider, current_model=ctx.current_model,
        current_base_url=ctx.current_base_url, user_providers=ctx.user_providers,
        custom_providers=ctx.custom_providers, excluded_providers=ctx.excluded_providers,
        max_models=None, non_blocking_catalogs=True, probe_custom_providers=False,
        probe_current_custom_provider=False)
    fields = ("slug", "models", "is_user_defined", "api_url", "authenticated", "reauth_required")
    return [{k: row[k] for k in fields if k in row} for row in rows]


def offline(event, args):
    if event.startswith(("socket.connect", "socket.get", "socket.send", "subprocess.", "os.exec",
                         "os.spawn", "os.posix_spawn", "os.system")):
        raise PermissionError("offline inventory")


if __name__ == "__main__":
    from contextlib import redirect_stdout

    sys.addaudithook(offline)
    sys.path[:0] = sys.argv[1:]
    with redirect_stdout(sys.stderr):
        rows = inventory(json.load(sys.stdin))
    print(json.dumps(rows))
