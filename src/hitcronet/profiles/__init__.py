"""Built-in TLS samples. Names describe supplied samples, not browser engines."""

import json
from importlib.resources import files


def available_profiles():
    """Return supported, versioned profile names."""
    return ('chrome158',)


def get_profile(name):
    """Return an independent sample dictionary, including its User-Agent."""
    if not isinstance(name, str):
        raise TypeError('profile must be a string')
    if name not in available_profiles():
        raise ValueError(f'Unknown profile {name!r}; available: ' + ', '.join(available_profiles()))
    return json.loads(files(__package__).joinpath(name + '.json').read_text(encoding='utf-8'))
