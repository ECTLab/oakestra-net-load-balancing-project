from . import Algorithm, register


@register
class Passthrough(Algorithm):
    """Retain the current response without computing or persisting weights."""

    name = "passthrough"

    def run(self, payload: dict) -> dict:
        return payload
