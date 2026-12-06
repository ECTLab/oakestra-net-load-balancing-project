from algorithms.halo import Halo
from algorithms.types import Algorithm

# Explicit class selection, without algorithm discovery or a registry.
default: Algorithm = Halo()
