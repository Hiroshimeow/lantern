"""Multi-machine support: registry, health, outbound pairing, proxy, permissions.

Every Lantern can hold a registry of other Lantern machines.  Opening one is
either a direct browser navigation to that machine's own origin, or a proxied
session through this machine.  Each concern lives in its own module.
"""
