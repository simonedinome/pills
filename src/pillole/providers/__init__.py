"""Built-in providers; importing this package registers them."""

from pillole.blur import classify
from pillole.providers import azure, elevenlabs, fake, gemini

__all__ = ["azure", "classify", "elevenlabs", "fake", "gemini"]
