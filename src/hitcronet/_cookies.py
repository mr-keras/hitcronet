"""CookieJar adapters preserving domain, path, secure and expiry policies."""

import threading
from email.message import Message
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.request import Request


class Cookies:
    def __init__(self, initial=None):
        self.jar = initial if isinstance(initial, CookieJar) else CookieJar(
            policy=DefaultCookiePolicy(strict_ns_domain=DefaultCookiePolicy.DomainStrictNonDomain))
        self.lock = threading.RLock()
        # Plain mappings are supplied per request, scoped to its host by the
        # Set-Cookie path rather than creating domainless supercookies.
        self.initial = dict(initial or {}) if not isinstance(initial, CookieJar) else {}

    def header(self, url, overrides=None):
        request = Request(url)
        with self.lock:
            if self.initial:
                message = Message()
                for key, value in self.initial.items():
                    if any(c in str(key) + str(value) for c in ";\r\n\x00") or "=" in str(key):
                        raise ValueError("Invalid cookie name or value")
                    message["Set-Cookie"] = f"{key}={value}; Path=/"

                class Adapter:
                    def info(self):
                        return message

                self.jar.extract_cookies(Adapter(), request)
                self.initial.clear()
            self.jar.add_cookie_header(request)
            values = dict(overrides or {})
        existing = request.get_header("Cookie", "")
        if values:
            # Do not send two copies when a per-request cookie overrides storage.
            parts = [p.strip() for p in existing.split(";") if p.strip() and p.strip().split("=", 1)[0] not in values]
            for key, value in values.items():
                key, value = str(key), str(value)
                if not key or any(c in key for c in "=;\r\n\x00") or any(c in value for c in ";\r\n\x00"):
                    raise ValueError("Invalid cookie name or value")
                parts.append(f"{key}={value}")
            existing = "; ".join(parts)
        return existing

    def extract(self, response):
        message = Message()
        for key, value in response.headers:
            message[key] = value

        class Adapter:
            def info(self):
                return message

        with self.lock:
            self.jar.extract_cookies(Adapter(), Request(response.url))
