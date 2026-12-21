"""Stage selected local values on a new Fly app. No secret values in command arguments."""

import os
import re
import subprocess
from pathlib import Path

from dotenv import dotenv_values

from garmrr.settings import policy, provider_key_name, read_policy


def collect(values, pem):
    keys = {"APP_ID", "BOT_LOGIN", "WEBHOOK_SECRET"}
    source = values.get("GARMRR_RUN_CONFIG")
    config = read_policy(Path(source)) if source else policy()
    models = {k: values[k] for k in ("REVIEW_MODEL",) if values.get(k)}
    selected = set()
    for stage in ("PLAN", "INVESTIGATE", "VERIFY", "ASK"):
        name = "REVIEW_MODEL_" + stage
        override = config.stages.get(stage.lower())
        default = values.get("REVIEW_MODEL") or config.defaults.model_id
        if override and "model" in override.model_fields_set:
            default = override.model_id
        if values.get(name):
            models[name] = values[name]
        selected.add(models.get(name, default))
    for model in selected:
        provider, sep, name = model.partition(":")
        if not sep or not name or not re.fullmatch("[a-zA-Z0-9_]+", provider):
            raise SystemExit("Use provider:model for each model")
        keys.add(provider_key_name(provider, values))
    missing = sorted(key for key in keys if not values.get(key))
    if missing:
        raise SystemExit("Missing " + ", ".join(missing))
    if len(values["WEBHOOK_SECRET"]) < 20 or "PRIVATE KEY-----" not in pem:
        raise SystemExit("Check WEBHOOK_SECRET and app.pem")
    if values.get("INSTALLATION_ID"):
        keys.add("INSTALLATION_ID")
    return {**{k: values[k] for k in sorted(keys)}, **models, "APP_PRIVATE_KEY": pem, "PUBLISH": "false"}


def main():
    app = os.environ["APP"]
    data = collect(dotenv_values(".env", interpolate=False), Path("app.pem").read_text())
    for name, value in data.items():
        subprocess.run(
            ["fly", "secrets", "set", "--stage", "-a", app, name + "=-"],
            input=value.encode(), check=True,
        )
    print("Staged dry-run settings for", app)


if __name__ == "__main__":
    main()
