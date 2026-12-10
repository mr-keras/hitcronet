"""Versioned wire samples and validated user-supplied profile registration."""

from collections.abc import Mapping
from copy import deepcopy
from importlib.resources import files
import json
from pathlib import Path
import re
import random as _random
import threading

_registered = {}
_lock = threading.RLock()
_CATALOG = json.loads(files(__package__).joinpath('browsers.json').read_text(encoding='utf-8'))
_BUILTINS = ('chrome158', 'chrome158-headless-macos', 'cronet145') + tuple(_CATALOG)


def resolve_profile(profile=None, *, random=False):
    """Resolve a random selector once, before constructing engines or headers."""
    if type(random) is not bool:
        raise TypeError('random must be bool')
    if random:
        if profile is not None:
            raise ValueError('random=True cannot be combined with profile; use a random selector')
        profile = 'random'
    if isinstance(profile, str) and profile in ('random', 'chrome-random', 'safari-random'):
        prefix = {'random': ('chrome', 'safari'), 'chrome-random': ('chrome',),
                  'safari-random': ('safari',)}[profile]
        candidates = tuple(name for name in _BUILTINS
                           if name.startswith(prefix) and '-headless-' not in name)
        profile = _random.choice(candidates)
    return get_profile(profile) if profile is not None else None


def available_profiles():
    """Return built-in and registered names. Names identify samples, not engines."""
    with _lock:
        return _BUILTINS + tuple(sorted(_registered))


def get_profile(name):
    """Return independent data from a built-in name, JSON Path or mapping."""
    if isinstance(name, Mapping):
        return deepcopy(dict(name))
    if isinstance(name, Path):
        return json.loads(name.read_text(encoding='utf-8'))
    if not isinstance(name, str):
        raise TypeError('profile must be a name, pathlib.Path or mapping')
    if name in ('random', 'chrome-random', 'safari-random'):
        return resolve_profile(name)
    with _lock:
        if name in _registered:
            return deepcopy(_registered[name])
    if name not in _BUILTINS:
        raise ValueError(f'Unknown profile {name!r}; available: ' + ', '.join(available_profiles()))
    if name in _CATALOG:
        return deepcopy(_CATALOG[name])
    return json.loads(files(__package__).joinpath(name + '.json').read_text(encoding='utf-8'))


def register_profile(name, sample):
    """Validate and register a wire sample for this process, without overwriting."""
    if not isinstance(name, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]*', name):
        raise ValueError('Invalid profile name')
    data = get_profile(sample)
    from ..tls import TLSConfig
    TLSConfig.from_fingerprint(data).options()
    if data.get('akamai_text'):
        from ..http2 import HTTP2Config
        HTTP2Config.from_fingerprint(data)
    if 'user_agent' in data and (not isinstance(data['user_agent'], str) or
                                any(c in data['user_agent'] for c in '\r\n\x00')):
        raise ValueError('Invalid profile user_agent')
    with _lock:
        if name in available_profiles() or name in ('random', 'chrome-random', 'safari-random'):
            raise ValueError(f'Profile {name!r} already exists')
        _registered[name] = deepcopy(data)
    return name
