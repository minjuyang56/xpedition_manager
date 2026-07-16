# Enables: python -m xpedition_manager  (runs the skill generator CLI)
from .skill_generator import main

if __name__ == "__main__":
    raise SystemExit(main())
