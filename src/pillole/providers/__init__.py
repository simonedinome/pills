"""Built-in providers; importing this package registers them."""

from pillole.providers import azure, elevenlabs, fake, gemini

__all__ = ["azure", "elevenlabs", "fake", "gemini"]
