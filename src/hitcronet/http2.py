"""HTTP/2 wire fingerprint configuration and capture parsing."""

from dataclasses import dataclass, replace
import hashlib


@dataclass(frozen=True)
class HTTP2Config:
    settings: tuple = ((1, 65536), (2, 0), (4, 6291456), (6, 262144))
    window_update: int = 15663105
    pseudo_header_order: tuple = ("m", "a", "s", "p")
    header_priority: bool = True

    def __post_init__(self):
        pairs = tuple(tuple(pair) for pair in self.settings)
        if not pairs or len(pairs) > 32 or any(len(pair) != 2 for pair in pairs):
            raise ValueError("settings must contain 1 to 32 (ID, value) pairs")
        ids = set()
        for key, value in pairs:
            if (type(key) is not int or not 1 <= key <= 65535 or key in ids or
                    type(value) is not int or not 0 <= value <= 0xffffffff):
                raise ValueError("Invalid or duplicate HTTP/2 setting")
            if key == 2 and value != 0:
                raise ValueError("HTTP/2 server push is unsupported; setting 2 must be 0")
            if key == 4 and value > 0x7fffffff:
                raise ValueError("INITIAL_WINDOW_SIZE must fit 31 bits")
            if key == 5 and not 16384 <= value <= 16777215:
                raise ValueError("MAX_FRAME_SIZE must be between 16384 and 16777215")
            ids.add(key)
        if type(self.window_update) is not int or not 0 <= self.window_update <= 2147418112:
            raise ValueError("window_update must keep the connection window within 31 bits")
        order = tuple(self.pseudo_header_order)
        if len(order) != 4 or set(order) != set("masp"):
            raise ValueError("pseudo_header_order must be a permutation of m,a,s,p")
        if type(self.header_priority) is not bool:
            raise TypeError("header_priority must be bool")
        object.__setattr__(self, "settings", pairs)
        object.__setattr__(self, "pseudo_header_order", order)

    @classmethod
    def from_akamai(cls, text):
        try:
            settings, window, priorities, order = text.split("|")
            if priorities != "0":
                raise ValueError("Standalone PRIORITY frames are not supported")
            return cls(tuple(tuple(int(x) for x in pair.split(":"))
                             for pair in settings.split(";")), int(window), tuple(order.split(",")))
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid or unsupported Akamai fingerprint: {exc}") from exc

    @classmethod
    def from_fingerprint(cls, value):
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            return cls.from_akamai(value)
        if "akamai_text" in value:
            config = cls.from_akamai(value["akamai_text"])
            if "http2_header_priority" in value:
                config = replace(config, header_priority=value["http2_header_priority"])
            if value.get("akamai_hash") and value["akamai_hash"] != config.hash:
                raise ValueError("akamai_hash conflicts with akamai_text")
            return config
        return cls(**value)

    @property
    def text(self):
        return (";".join(f"{key}:{value}" for key, value in self.settings) +
                f"|{self.window_update}|0|" + ",".join(self.pseudo_header_order))

    @property
    def hash(self):
        return hashlib.md5(self.text.encode("ascii")).hexdigest()

    def options(self):
        return {"hitcronet_http2_profile": {
            "settings": [list(pair) for pair in self.settings],
            "window_update": self.window_update,
            "pseudo_header_order": "".join(self.pseudo_header_order),
            "header_priority": self.header_priority,
        }}
