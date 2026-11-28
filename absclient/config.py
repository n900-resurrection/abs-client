"""The settings: the server, the token (the file has mode 600), the default library."""
import json
import os


def config_path():
    return os.environ.get("ABS_CONFIG") or os.path.join(os.path.expanduser("~"), ".config", "abs-client", "config.json")


def load(path=None):
    try:
        with open(path or config_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(cfg, path=None):
    path = path or config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=1)
    os.replace(tmp, path)


def cache_path(name):
    base = os.environ.get("ABS_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "abs-client")
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, name)
