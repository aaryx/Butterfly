"""A tiny routing shim so the lab needs no third-party runtime."""


class Router:
    def __init__(self, prefix=""):
        self.prefix = prefix
        self.routes = {}

    def _register(self, method, path):
        def decorator(handler):
            self.routes[(method, path)] = handler
            return handler

        return decorator

    def get(self, path):
        return self._register("GET", path)

    def post(self, path):
        return self._register("POST", path)

    def put(self, path):
        return self._register("PUT", path)

    def delete(self, path):
        return self._register("DELETE", path)


router = Router()
