"""
Klaus workers — functional and planned worker modules.

STATUS: functional

Each worker module exposes a Worker subclass and a module-level ``worker``
instance. ``WorkerRegistry.auto_register()`` imports those modules and
registers the instances. Importing a worker module does not register it
by itself.
"""
